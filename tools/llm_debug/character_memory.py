"""Per-character journals, kept alongside native save checkpoints."""
from pathlib import Path
import re

from .api_client import write_json, write_text
from .background_activity import background_activity
from .json_protocol import parse_json
from .model_prompt import describe_event
from .prompt_interpreter import log_slots
from .role_context import DOCS, HERO_NAMES, actors_for


EMPTY = {"entries": [], "summaries": [], "edits": {}}
DAY_HEADER = re.compile(r"^第(\d+)(?:~(\d+))?天[：:]?[ \t]*$", re.M)


class CharacterMemory:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir()

    def get(self, actor):
        path = self.directory / f"{actor}.json"
        return parse_json(path.read_text(encoding="utf-8")) if path.is_file() else EMPTY

    def put(self, actor, data):
        write_json(self.directory / f"{actor}.json", data)
        write_text(self.directory / f"{actor}.md", format_journal(data, HERO_NAMES.get(actor, actor), archive=True))

    def snapshot(self):
        return {path.stem: self.get(path.stem) for path in self.directory.glob("*.json")}

    def restore(self, snapshot):
        snapshot = {actor: journal for actor, journal in snapshot.items() if actor in HERO_NAMES or actor == "rival"}
        for path in self.directory.glob("*.json"):
            if path.stem not in snapshot:
                path.unlink()
                path.with_suffix(".md").unlink(missing_ok=True)
        for actor, journal in snapshot.items():
            self.put(actor, journal)

    def append(self, staged, sources):
        journals = {actor: self.get(actor) for actor in staged}
        for actor in accept(journals, staged, sources):
            self.put(actor, journals[actor])

    def remove_reply(self, event_id, names):
        journals = self.snapshot()
        for actor in remove_reply(journals, event_id, names):
            self.put(actor, journals[actor])

    def prompt(self, event):
        day = describe_event(event, event.event, event.state)[3]
        return "\n\n".join(text for actor in actors_for(event)
                           if (text := self.current(actor, event.names.get(actor, actor), day)))

    def current(self, actor, name, day):
        return format_journal(self.get(actor), name, day=day)

    def due(self, closed_through, excluded):
        days = {}
        for actor, journal in self.snapshot().items():
            completed = {entry["day"] for entry in journal["entries"]} | {int(day) for day in journal.get("edits", {})}
            for day in completed:
                if (day <= closed_through and day not in excluded and
                        not any(row["start"] <= day <= row["end"] for row in journal["summaries"])):
                    days.setdefault(day, []).append(actor)
        return {day: sorted(actors) for day, actors in days.items()}

    def summarize_day(self, day, actors, names, summarize):
        journals = {actor: self.get(actor) for actor in actors}
        notes = {}
        for actor, journal in journals.items():
            text = day_text(journal, names.get(actor, actor), day)
            if text:
                notes[actor] = f"{names.get(actor, actor)}：\n{text}"
        if not notes:
            return
        summaries = summarize(day, notes, _summary_instruction())
        if set(summaries) != set(notes) or any(not isinstance(text, str) or not text.strip()
                                               for text in summaries.values()):
            raise ValueError("每日记忆总结缺少角色或内容")
        for actor, text in summaries.items():
            journal = journals[actor]
            self.put(actor, {**journal, "summaries": [*journal["summaries"],
                                                      {"start": day, "end": day, "text": text.strip()}]})

    def edit(self, actor, name, day, text):
        journal = self.get(actor)
        text = text.strip().removeprefix(f"{name}：").strip()
        matches = list(DAY_HEADER.finditer(text))
        summaries = {(item["start"], item["end"]): "" for item in journal["summaries"] if item["end"] < day}
        current = text if not matches else text[:matches[0].start()].strip()
        for index, match in enumerate(matches):
            start, end = int(match[1]), int(match[2] or match[1])
            body = text[match.end():matches[index + 1].start() if index + 1 < len(matches) else len(text)].strip()
            if start == end == day:
                current = body
            elif 0 < start <= end < day:
                summaries[start, end] = body
            else:
                raise ValueError("记忆内包含不属于当前存档进度的日期")
        count = sum(entry["day"] == day for entry in journal["entries"])
        edits = {**journal.get("edits", {}), str(day): {"text": current, "count": count}}
        self.put(actor, {**journal, "edits": edits,
                         "summaries": [{"start": start, "end": end, "text": body}
                                       for (start, end), body in summaries.items()]})


def accept(journals, staged, sources):
    for actor, entry in staged.items():
        rows = [row for row in entry["replies"] if row["source"] in sources]
        if not rows:
            continue
        journal = journals.get(actor, EMPTY)
        entry = {**entry, "replies": rows}
        journals[actor] = {**journal, "entries": [*journal["entries"], entry]}
        yield actor


def remove_reply(journals, event_id, names):
    for actor, journal in journals.items():
        entries = []
        edits = {day: dict(edit) for day, edit in journal.get("edits", {}).items()}
        positions = {}
        changed = False
        for entry in journal["entries"]:
            day = str(entry["day"])
            if event_id in (entry.get("generated_event_id"), entry.get("fallback_event_id")):
                changed = True
                edit = edits.get(day)
                if edit and positions.get(day, 0) < edit["count"]:
                    name = names.get(actor, actor)
                    paragraphs = edit["text"].split("\n\n")
                    for original in (_event_line(entry, name), _legacy_event_line(entry, name)):
                        if original in paragraphs:
                            paragraphs.remove(original)
                            edit["text"] = "\n\n".join(paragraphs)
                            break
                    edit["count"] -= 1
                continue
            positions[day] = positions.get(day, 0) + 1
            entries.append(entry)
        if changed:
            journals[actor] = {**journal, "entries": entries, "edits": edits}
            yield actor


def stage(event, player_input="", response=None):
    user, _, action, day, time, place = describe_event(event, event.event, event.state)
    if day is None:
        return {}
    by_actor = {}
    if response:
        rows = [(slot.speaker_id, slot.source_log_id.split("#", 1)[0], row.get("action", ""), row.get("dialogue", ""))
                for slot, row in zip(log_slots(event), response["log_output"])]
    else:
        rows = [(row.get("speaker_id") or row.get("actor_id"), message.source_log_id, row.get("action", ""),
                 row["text"] if row["kind"] == "dialogue" else "")
                for message in event.messages for row in message.evidence
                if row["kind"] == "dialogue" or "actor_id" in row]
        moves = {"touch": "主动靠近" + user, "kiss": "主动亲吻了" + user}
        rows.extend((who, f'{event.event["event_id"]}:known', moves[arg], "")
                    for kind, arg, who in event.event.get("cues", ()) if kind == "approach" and arg in moves)
        if event.event["kind"] not in ("command", "scene_act"):
            action = ""
    for actor, source, movement, dialogue in rows:
        if actor not in HERO_NAMES and actor != "rival":
            continue
        addressed = bool(response) or (event.event["kind"] in ("command", "scene_act") and actor == event.event.get("target"))
        location = event.event.get("actor_locations", {}).get(actor) or place
        entry = by_actor.setdefault(actor, {"day": int(day), "time": time or "", "place": location or "",
                                           "user": user, "event": action if addressed else "",
                                           "input": player_input if addressed else "", "replies": []})
        if response:
            entry["generated_event_id"] = event.event["event_id"]
        entry["replies"].append({"source": source, "action": movement, "dialogue": dialogue})
    return by_actor


def stage_background(event, record, catalog):
    user = event.names.get("pc") or "玩家"
    for index, (actor, day, time, place, action) in enumerate(background_activity(record, event.names, catalog)):
        source = f'{event.event["event_id"]}:background:{index}'
        entry = {"day": int(day), "time": time, "place": place, "user": user, "event": "", "input": "",
                 "replies": [{"source": source, "action": action, "dialogue": ""}]}
        yield {actor: entry}, (source,)


def _summary_instruction():
    text = (DOCS / "prompt_memory.md").read_text(encoding="utf-8-sig")
    section = text.partition("## 每日摘要")[2]
    match = re.search(r'^"([^"\n]+)"\s*$', section, re.M)
    if not match:
        raise ValueError("记忆文档缺少每日摘要正文")
    return match[1]


def _event_line(entry, name):
    where = entry["time"] + entry["place"]
    prefix = f"在{where}，" if where else ""
    user = "玩家" if entry["user"] == "玩家" else f'玩家{entry["user"]}'
    lines = []
    if entry["event"]:
        lines.append(f'{user}对{name}进行了{entry["event"]}')
    if entry["input"]:
        lines.append(f'{user}输入：{entry["input"]}')
    for reply in entry["replies"]:
        if reply["action"]:
            viewpoint = "（原作叙述中的“你”指玩家）" if not entry.get("generated_event_id") and "你" in reply["action"] else ""
            lines.append(f'{name}的动作{viewpoint}：{reply["action"]}')
        if reply["dialogue"]:
            lines.append(f'{name}说：{reply["dialogue"]}')
    return prefix + "\n".join(lines)


def _legacy_event_line(entry, name):
    where = entry["time"] + entry["place"]
    prefix = f"在{where}，" if where else ""
    if not entry["event"]:
        parts = [row["action"] or f'说：{row["dialogue"]}' for row in entry["replies"]]
        return prefix + "你" + "，".join(parts)
    line = f'{prefix}{entry["user"]}对{name}做了{entry["event"]}'
    if entry["input"]:
        line += f'，说了：{entry["input"]}'
    replies = ["你对用户" + "，".join(part for part in (row["action"], row["dialogue"]) if part)
               for row in entry["replies"]]
    return line + "\n" + "\n".join(replies)


def _edited_text(edit, entries, name):
    known = {_legacy_event_line(entry, name): _event_line(entry, name) for entry in entries[:edit["count"]]}
    return "\n\n".join(known.get(paragraph, paragraph) for paragraph in edit["text"].split("\n\n"))


def day_text(journal, name, day):
    entries = [entry for entry in journal["entries"] if entry["day"] == day]
    edit = journal.get("edits", {}).get(str(day), {"text": "", "count": 0})
    return "\n\n".join(part for part in
                       (_edited_text(edit, entries, name), *(_event_line(entry, name) for entry in entries[edit["count"]:])) if part)


def format_journal(journal, name, *, day=None, archive=False):
    periods = [(row["start"], row["end"], row["text"]) for row in journal["summaries"] if row["text"]]
    if archive:
        days = sorted({entry["day"] for entry in journal["entries"]} | {int(key) for key in journal.get("edits", {})})
        archive_rows = [f"第{value}天：\n" + "\n\n".join(_event_line(entry, name)
                        for entry in journal["entries"] if entry["day"] == value) for value in days]
        archive_rows.extend(f"第{value}天（手动编辑）：\n" + _edited_text(
            edit, [entry for entry in journal["entries"] if entry["day"] == int(value)], name)
                            for value, edit in journal.get("edits", {}).items())
    else:
        archive_rows = []
        if day is not None and (text := day_text(journal, name, day)):
            periods.append((day, day, text))
    if not periods:
        return f"{name}：\n" + "\n\n".join(archive_rows) if archive_rows else ""
    sections = [f"第{start}天：\n{text}" if start == end else f"第{start}~{end}天\n{text}"
                for start, end, text in sorted(periods)]
    if archive_rows:
        sections.extend(["## 原始记录", *archive_rows])
    return f"{name}：\n" + "\n\n".join(sections)
