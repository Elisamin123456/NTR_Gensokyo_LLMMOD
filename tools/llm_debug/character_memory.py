"""Per-character journals, kept alongside native save checkpoints."""
from copy import deepcopy
from pathlib import Path
import re
from threading import RLock

from .api_client import write_json, write_text
from .background_activity import background_events
from .json_protocol import parse_json
from .model_prompt import describe_event
from .persona_store import ACTOR_LABELS
from .prompt_interpreter import log_slots
from .role_context import DOCS, HERO_NAMES, actors_for


EMPTY = {"long_term": "", "entries": [], "summaries": [], "edits": {}}
DAY_HEADER = re.compile(r"^第(\d+)(?:~(\d+))?天[：:]?[ \t]*$", re.M)


class CharacterMemory:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir()
        self._lock = RLock()

    def get(self, actor):
        path = self.directory / f"{actor}.json"
        if not path.is_file():
            return deepcopy(EMPTY)
        return {**deepcopy(EMPTY), **parse_json(path.read_text(encoding="utf-8"))}

    def put(self, actor, data):
        with self._lock:
            data = {**EMPTY, **data}
            write_json(self.directory / f"{actor}.json", data)
            write_text(self.directory / f"{actor}.md", format_journal(data, ACTOR_LABELS.get(actor, actor), archive=True))

    def snapshot(self):
        with self._lock:
            return {path.stem: self.get(path.stem) for path in self.directory.glob("*.json")}

    def restore(self, snapshot):
        with self._lock:
            for path in self.directory.glob("*.json"):
                if path.stem not in snapshot:
                    path.unlink()
                    path.with_suffix(".md").unlink(missing_ok=True)
            for actor, journal in snapshot.items():
                if actor in ACTOR_LABELS:
                    self.put(actor, journal)

    def append(self, staged, sources):
        with self._lock:
            journals = {actor: self.get(actor) for actor in staged}
            for actor in accept(journals, staged, sources):
                self.put(actor, journals[actor])

    def remove_reply(self, event_id, names):
        with self._lock:
            journals = self.snapshot()
            for actor in remove_reply(journals, event_id, names):
                self.put(actor, journals[actor])

    def prompt(self, event):
        day = describe_event(event, event.event, event.state)[3]
        return "\n\n".join(text for actor in actors_for(event)
                           if (text := self.current(actor, event.names.get(actor, actor), day)))

    def current(self, actor, name, day):
        return format_journal(self.get(actor), name, day=day)

    def get_long_term(self, actor) -> str:
        return self.get(actor)["long_term"]

    def set_long_term(self, actor, text) -> None:
        with self._lock:
            self.put(actor, {**self.get(actor), "long_term": text.strip()})

    def get_tiers(self, actor, name, day) -> dict:
        journal = self.get(actor)
        return {"long_term": journal["long_term"], "summaries": "\n\n".join(_summary_sections(journal, before=day)),
                "today": day_text(journal, name, day)}

    def save_tiers(self, actor, name, day, long_term=None, summaries_text=None, today_text=None) -> None:
        parsed_summaries = None
        if summaries_text is not None:
            parsed_summaries = []
            text = summaries_text.strip().removeprefix("【往日摘要】").strip()
            header = DAY_HEADER.search(text)
            if undated := (text[:header.start()] if header else text).strip():
                parsed_summaries.append({"start": 0, "end": 0, "text": undated})
            for start, end, body in _day_blocks(text):
                if not 0 < start <= end < day:
                    raise ValueError("记忆内包含不属于当前存档进度的日期")
                if body:
                    parsed_summaries.append({"start": start, "end": end, "text": body})
        with self._lock:
            journal = self.get(actor)
            updated = dict(journal)
            if long_term is not None:
                updated["long_term"] = long_term.strip()
            if parsed_summaries is not None:
                parsed_summaries.extend(row for row in journal["summaries"] if row["end"] >= day)
                updated["summaries"] = parsed_summaries
            if today_text is not None and today_text.strip() != day_text(journal, name, day):
                updated["edits"] = _day_edit(journal, day, today_text.strip())
            self.put(actor, updated)

    def due(self, closed_through, excluded):
        days = {}
        for actor, journal in self.snapshot().items():
            completed = {entry["day"] for entry in journal["entries"]} | {int(day) for day in journal.get("edits", {})}
            for day in completed:
                if (day <= closed_through and day not in excluded and
                        not any(row["start"] <= day <= row["end"] for row in journal["summaries"])):
                    days.setdefault(day, []).append(actor)
        return {day: sorted(actors) for day, actors in days.items()}

    def summarize_day(self, day, actors, names, summarize, instruction=None, merge_long_term=None, merge_instruction=None):
        journals = {actor: self.get(actor) for actor in actors}
        notes = {}
        for actor, journal in journals.items():
            text = day_text(journal, names.get(actor, actor), day)
            if text and not any(row["start"] <= day <= row["end"] for row in journal["summaries"]):
                notes[actor] = f"{names.get(actor, actor)}：\n{text}"
        if not notes:
            return
        summaries = summarize(day, notes, _summary_instruction() if instruction is None else instruction)
        if (not isinstance(summaries, dict) or set(summaries) != set(notes) or
                any(not isinstance(text, str) or not text.strip() for text in summaries.values())):
            raise ValueError("每日记忆总结缺少角色或内容")
        for actor, text in summaries.items():
            text = text.strip()
            with self._lock:
                journal = self.get(actor)
                if any(row["start"] <= day <= row["end"] for row in journal["summaries"]):
                    continue
                existing = journal["long_term"]
                known = {entry.get("background_enrichment_id") for entry in journals[actor]["entries"]}
                late = [_background_note(entry) for entry in journal["entries"] if entry["day"] == day
                        and (source := entry.get("background_enrichment_id")) and source not in known]
                text = "\n\n".join(part for part in (text, *late) if part)
                self.put(actor, {**journal, "summaries": [*journal["summaries"],
                                                          {"start": day, "end": day, "text": text}]})
            if merge_long_term is not None:
                try:
                    merged = merge_long_term(actor, names.get(actor, actor), day, existing, text, merge_instruction)
                except Exception:
                    continue
                if isinstance(merged, str) and merged.strip():
                    preserved = _preserve_long_term(existing, merged.strip())
                    with self._lock:
                        if self.get_long_term(actor) == existing:
                            self.set_long_term(actor, preserved)

    def edit(self, actor, name, day, text):
        with self._lock:
            journal = self.get(actor)
            text = text.strip().removeprefix(f"{name}：").strip()
            header = DAY_HEADER.search(text)
            summaries = []
            current = text[:header.start()].strip() if header else text
            if any(row["start"] == row["end"] == 0 for row in journal["summaries"]):
                if current:
                    summaries.append({"start": 0, "end": 0, "text": current})
                current = ""
            for start, end, body in _day_blocks(text):
                if start == end == day:
                    current = body
                elif 0 < start <= end < day:
                    summaries.append({"start": start, "end": end, "text": body})
                else:
                    raise ValueError("记忆内包含不属于当前存档进度的日期")
            self.put(actor, {**journal, "edits": _day_edit(journal, day, current), "summaries": summaries})


def _day_blocks(text):
    matches = list(DAY_HEADER.finditer(text))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        yield int(match[1]), int(match[2] or match[1]), text[match.end():end].strip()


def _day_edit(journal, day, text):
    count = sum(entry["day"] == day for entry in journal["entries"])
    return {**journal["edits"], str(day): {"text": text, "count": count}}


def accept(journals, staged, sources):
    for actor, entry in staged.items():
        rows = [row for row in entry["replies"] if row["source"] in sources]
        if not rows:
            continue
        journal = journals.get(actor, EMPTY)
        enrichment_id = entry.get("background_enrichment_id")
        if enrichment_id and any(row.get("background_enrichment_id") == enrichment_id for row in journal["entries"]):
            continue
        entry = {**entry, "replies": rows}
        summaries = journal["summaries"]
        if enrichment_id:
            note = _background_note(entry)
            summaries = [{**summary, "text": "\n\n".join(filter(None, (summary["text"], note)))}
                         if summary["start"] <= entry["day"] <= summary["end"] else summary for summary in summaries]
        journals[actor] = {**journal, "entries": [*journal["entries"], entry], "summaries": summaries}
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


def _present_actors(event, state):
    if not isinstance(state, dict):
        return ()
    if event.event.get("kind") == "scene_act":
        scene = state.get("scene")
        if not isinstance(scene, dict):
            return ()
        present = []
        for candidate in (scene.get("id"), *(scene.get("others") or ()), *(scene.get("participants") or ())):
            if candidate in HERO_NAMES or candidate == "rival":
                present.append(candidate)
        return tuple(dict.fromkeys(present))
    pc_room = state.get("pc", {}).get("room")
    if not pc_room:
        return ()
    present = []
    for actor, row in (state.get("heroines") or {}).items():
        if actor not in HERO_NAMES or not isinstance(row, dict):
            continue
        if row.get("room") != pc_room:
            continue
        self_state = row.get("self") or {}
        if self_state.get("asleep") or self_state.get("day_sleep"):
            continue
        present.append(actor)
    rival = state.get("rival")
    if isinstance(rival, dict) and rival.get("room") == pc_room:
        present.append("rival")
    return tuple(present)


def stage(event, player_input="", response=None, state=None):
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

    # Faithful room POV: awake characters in the same room witness the conversation/group event.
    present = _present_actors(event, state)
    if present and (rows or player_input or (event.event["kind"] == "command" and action)):
        target_id = event.event.get("target") or ""
        target_name = event.names.get(target_id) or HERO_NAMES.get(target_id, "")
        if target_id == "rival" and not target_name:
            target_name = event.names.get("rival") or "对手"
        observed_replies = [
            {
                "source": source,
                "speaker": event.names.get(actor) or HERO_NAMES.get(actor, "对手" if actor == "rival" else actor),
                "action": movement,
                "dialogue": dialogue,
            }
            for actor, source, movement, dialogue in rows
            if actor in HERO_NAMES or actor == "rival"
        ]
        user_label = "玩家" if user == "玩家" else f"玩家{user}"
        for witness in present:
            if witness in by_actor:
                # For multi-speaker room conversations, also let participants hear what others in the room said.
                other_lines = [
                    {
                        "source": source,
                        "speaker": event.names.get(actor) or HERO_NAMES.get(actor, "对手" if actor == "rival" else actor),
                        "action": movement,
                        "dialogue": dialogue,
                    }
                    for actor, source, movement, dialogue in rows
                    if actor != witness and (actor in HERO_NAMES or actor == "rival")
                ]
                if other_lines:
                    by_actor[witness]["replies"].extend(other_lines)
                continue
            if not target_id or target_id == witness:
                witness_event = f"与{user_label}及在场众人一起进行了{action}" if action else f"与{user_label}在场共处"
            else:
                witness_event = f"在场目睹{user_label}对{target_name}进行了{action}" if action else f"在场目睹{user_label}与{target_name}的互动"
            replies = list(observed_replies)
            if not replies:
                fallback_src = f'{event.event["event_id"]}:witness:{witness}'
                replies = [{"source": fallback_src, "speaker": "", "action": witness_event, "dialogue": ""}]
            entry = {
                "day": int(day), "time": time or "", "place": place or "",
                "user": user, "event": "", "input": player_input,
                "witness": True, "witness_event": witness_event,
                "replies": replies,
            }
            if response:
                entry["generated_event_id"] = event.event["event_id"]
            by_actor[witness] = entry
    return by_actor


def stage_background(event, record, catalog):
    user = event.names.get("pc") or "玩家"
    for index, activity in enumerate(background_events(record, event.names, catalog)):
        source = f'{event.event["event_id"]}:background:{index}'
        fields = {"day": activity["day"], "time": activity["time"], "place": activity["place"],
                  "user": user, "event": "", "input": ""}
        yield {actor: {**fields, "replies": [{"source": source, "action": action, "dialogue": ""}]}
               for actor, action in activity["per_actor"].items()}, (source,)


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
    if entry.get("background_enrichment_id"):
        return f"{prefix}{name}的幕后记忆：{_background_note(entry)}"
    user = "玩家" if entry["user"] == "玩家" else f'玩家{entry["user"]}'
    lines = []
    if entry.get("witness") and entry.get("witness_event"):
        lines.append(f'你{entry["witness_event"]}')
    elif entry["event"]:
        lines.append(f'{user}对{name}进行了{entry["event"]}')
    if entry["input"]:
        lines.append(f'{user}输入：{entry["input"]}')
    for reply in entry["replies"]:
        speaker = reply.get("speaker") or name
        if reply["action"] and reply["action"] != entry.get("witness_event"):
            viewpoint = "（原作叙述中的“你”指玩家）" if not entry.get("generated_event_id") and "你" in reply["action"] else ""
            lines.append(f'{speaker}的动作{viewpoint}：{reply["action"]}')
        if reply["dialogue"]:
            lines.append(f'{speaker}说：{reply["dialogue"]}')
    return prefix + "\n".join(lines)


def _background_note(entry):
    return "\n".join(reply["action"] for reply in entry["replies"] if reply["action"])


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


def _summary_sections(journal, *, before=None):
    periods = [(row["start"], row["end"], row["text"]) for row in journal["summaries"]
               if row["text"] and (before is None or row["end"] < before)]
    sections = []
    for start, end, text in sorted(periods):
        if start == end:
            sections.append(f"第{start}天：\n{text}" if start else text)
        else:
            sections.append(f"第{start}~{end}天\n{text}")
    return sections


def format_journal(journal, name, *, day=None, archive=False):
    sections = []
    long_term = journal.get("long_term", "")
    if long_term or archive:
        sections.append(f"【长期记忆】\n{long_term}".rstrip())
    if archive:
        sections.extend(["【往日摘要】", *_summary_sections(journal), "## 原始记录"])
        days = sorted({entry["day"] for entry in journal["entries"]} | {int(key) for key in journal.get("edits", {})})
        sections.extend(f"第{value}天：\n" + "\n\n".join(_event_line(entry, name)
                        for entry in journal["entries"] if entry["day"] == value) for value in days)
        sections.extend(f"第{value}天（手动编辑）：\n" + _edited_text(
            edit, [entry for entry in journal["entries"] if entry["day"] == int(value)], name)
                            for value, edit in journal.get("edits", {}).items())
    else:
        sections.extend(_summary_sections(journal, before=day))
        if day is not None and (text := day_text(journal, name, day)):
            sections.append(f"第{day}天：\n{text}")
    return f"{name}：\n" + "\n\n".join(sections) if sections else ""


def _preserve_long_term(existing, merged):
    base = existing.strip()
    incoming = merged.strip()
    if not base:
        return incoming
    if not incoming:
        return base
    norm = lambda line: re.sub(r"^(?:[\s\-*•·]+|\d+[.、]\s*)", "", line).strip()
    incoming_norm = norm(incoming)
    kept = []
    for line in base.splitlines():
        key = norm(line)
        if key and key not in incoming_norm and key not in incoming:
            kept.append(line.strip())
    return "\n".join([*kept, incoming]) if kept else incoming
