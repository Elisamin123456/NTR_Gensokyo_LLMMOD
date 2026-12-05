"""Per-character journals, kept alongside native save checkpoints."""
from copy import deepcopy
from pathlib import Path
import re
from threading import RLock

from .api_client import write_json, write_text
from .background_activity import background_events
from .i18n import has_cjk, normalize_locale, t
from .json_protocol import parse_json
from .model_prompt import describe_event
from .persona_store import ACTOR_LABELS, DEFAULT_CONFIG_EN
from .prompt_debug import game_label
from .prompt_interpreter import log_slots
from .role_context import DOCS, HERO_NAMES, actors_for


EMPTY = {"long_term": "", "entries": [], "summaries": [], "edits": {}}
DAY_HEADER = re.compile(r"^(?:第(\d+)(?:~(\d+))?天[：:]?|Days? (\d+)(?:[–~-](\d+))?:)[ \t]*$", re.M)


class CharacterMemory:
    def __init__(self, directory, locale="zh_CN"):
        self.locale = normalize_locale(locale)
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
            write_text(self.directory / f"{actor}.md", format_journal(data, t(ACTOR_LABELS.get(actor, actor), self.locale), archive=True, locale=self.locale))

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
        day = describe_event(event, event.event, event.state, self.locale)[3]
        return "\n\n".join(text for actor in actors_for(event)
                           if (text := self.current(actor, event.names.get(actor, actor), day)))

    def current(self, actor, name, day):
        return format_journal(self.get(actor), name, day=day, locale=self.locale)

    def get_long_term(self, actor) -> str:
        return self.get(actor)["long_term"]

    def set_long_term(self, actor, text) -> None:
        with self._lock:
            self.put(actor, {**self.get(actor), "long_term": text.strip()})

    def get_tiers(self, actor, name, day) -> dict:
        journal = self.get(actor)
        return {"long_term": journal["long_term"], "summaries": "\n\n".join(_summary_sections(journal, before=day, locale=self.locale)),
                "today": day_text(journal, name, day, self.locale)}

    def save_tiers(self, actor, name, day, long_term=None, summaries_text=None, today_text=None) -> None:
        parsed_summaries = None
        if summaries_text is not None:
            parsed_summaries = []
            text = summaries_text.strip().removeprefix("【往日摘要】").removeprefix("[Daily Summaries]").strip()
            header = DAY_HEADER.search(text)
            if undated := (text[:header.start()] if header else text).strip():
                parsed_summaries.append({"start": 0, "end": 0, "text": undated})
            for start, end, body in _day_blocks(text):
                if not 0 < start <= end < day:
                    raise ValueError(t("记忆内包含不属于当前存档进度的日期", self.locale))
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
            if today_text is not None and today_text.strip() != day_text(journal, name, day, self.locale):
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
            text = day_text(journal, names.get(actor, actor), day, self.locale)
            if text and not any(row["start"] <= day <= row["end"] for row in journal["summaries"]):
                separator = ":" if self.locale == "en" else "："
                notes[actor] = f"{names.get(actor, actor)}{separator}\n{text}"
        if not notes:
            return
        summaries = summarize(day, notes, _summary_instruction(self.locale) if instruction is None else instruction)
        if (not isinstance(summaries, dict) or set(summaries) != set(notes) or
                any(not isinstance(text, str) or not text.strip() for text in summaries.values())):
            raise ValueError(t("每日记忆总结缺少角色或内容", self.locale))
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
            text = text.strip().removeprefix(f"{name}：").removeprefix(f"{name}:").strip()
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
                    raise ValueError(t("记忆内包含不属于当前存档进度的日期", self.locale))
            self.put(actor, {**journal, "edits": _day_edit(journal, day, current), "summaries": summaries})


def _day_blocks(text):
    matches = list(DAY_HEADER.finditer(text))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        start = match[1] or match[3]
        yield int(start), int(match[2] or match[4] or start), text[match.end():end].strip()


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
                    for original in (_event_line(entry, name), _event_line(entry, name, "en"), _legacy_event_line(entry, name)):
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


def stage(event, player_input="", response=None, state=None, locale="zh_CN"):
    locale = normalize_locale(locale)
    english = locale == "en"
    user, _, action, day, time, place = describe_event(event, event.event, event.state, locale)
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
        moves = ({"touch": f"moved closer to {user}", "kiss": f"kissed {user}"} if english
                 else {"touch": "主动靠近" + user, "kiss": "主动亲吻了" + user})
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
        if english:
            entry["locale"] = locale
        if response:
            entry["generated_event_id"] = event.event["event_id"]
        entry["replies"].append({"source": source, "action": movement, "dialogue": dialogue})

    # Faithful room POV: awake characters in the same room witness the conversation/group event.
    present = _present_actors(event, state)
    if present and (rows or player_input or (event.event["kind"] == "command" and action)):
        target_id = event.event.get("target") or ""
        target_name = event.names.get(target_id) or t(HERO_NAMES.get(target_id, ""), locale)
        if target_id == "rival" and not target_name:
            target_name = event.names.get("rival") or t("对手", locale)
        observed_replies = [
            {
                "source": source,
                "speaker": event.names.get(actor) or t(HERO_NAMES.get(actor, "对手" if actor == "rival" else actor), locale),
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
                        "speaker": event.names.get(actor) or t(HERO_NAMES.get(actor, "对手" if actor == "rival" else actor), locale),
                        "action": movement,
                        "dialogue": dialogue,
                    }
                    for actor, source, movement, dialogue in rows
                    if actor != witness and (actor in HERO_NAMES or actor == "rival")
                ]
                if other_lines:
                    by_actor[witness]["replies"].extend(other_lines)
                continue
            if english:
                if not target_id or target_id == witness:
                    witness_event = f"spent time with {user} and the others in the room"
                else:
                    detail = f" ({action})" if action else ""
                    witness_event = f"witnessed {user} interact with {target_name}{detail}"
            elif not target_id or target_id == witness:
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
            if english:
                entry["locale"] = locale
            if response:
                entry["generated_event_id"] = event.event["event_id"]
            by_actor[witness] = entry
    return by_actor


def stage_background(event, record, catalog, locale="zh_CN"):
    user = event.names.get("pc") or t("玩家", locale)
    for index, activity in enumerate(background_events(record, event.names, catalog, locale)):
        source = f'{event.event["event_id"]}:background:{index}'
        fields = {"day": activity["day"], "time": activity["time"], "place": activity["place"],
                  "user": user, "event": "", "input": ""}
        if normalize_locale(locale) == "en":
            fields["locale"] = "en"
        yield {actor: {**fields, "replies": [{"source": source, "action": action, "dialogue": ""}]}
               for actor, action in activity["per_actor"].items()}, (source,)


def _summary_instruction(locale="zh_CN"):
    if normalize_locale(locale) == "en":
        return DEFAULT_CONFIG_EN["system_prompts"]["daily_summary"]
    text = (DOCS / "prompt_memory.md").read_text(encoding="utf-8-sig")
    section = text.partition("## 每日摘要")[2]
    match = re.search(r'^"([^"\n]+)"\s*$', section, re.M)
    if not match:
        raise ValueError("记忆文档缺少每日摘要正文")
    return match[1]


def _english_event_line(entry, name):
    time = t(entry["time"], "en")
    place = game_label(entry["place"], "en")
    when = f"In the {time.lower()}" if time and not has_cjk(time) else ""
    where = f"at {place}" if place and not has_cjk(place) else ""
    setting = " ".join(filter(None, (when, where)))
    lines = []
    user = game_label(entry["user"], "en")
    if has_cjk(user):
        user = "the player"
    if entry.get("background_enrichment_id"):
        lines.append(f"{name}'s background memory: {_background_note(entry)}")
    if witness := entry.get("witness_event"):
        lines.append(f"you {witness.rstrip('.')}." if not has_cjk(witness) else "you witnessed the interaction.")
    elif action := entry["event"]:
        label = game_label(action, "en")
        lines.append(f"{user} interacted with you" + (f" ({label})." if not has_cjk(label) else "."))
    if entry["input"]:
        lines.append(f'{user} entered: {entry["input"]}')
    for reply in entry["replies"] if not entry.get("background_enrichment_id") else ():
        speaker = game_label(reply.get("speaker") or name, "en")
        if has_cjk(speaker):
            speaker = "Someone in the room"
        action, dialogue = reply["action"], reply["dialogue"]
        if action and action != entry.get("witness_event"):
            if action.startswith("You ") and not dialogue:
                lines.append(action[0].lower() + action[1:])
            elif not has_cjk(action) or entry.get("generated_event_id"):
                lines.append(f"{speaker}'s action: {action}")
        if dialogue and (not has_cjk(dialogue) or entry.get("generated_event_id")):
            lines.append(f'{speaker} said, "{dialogue}"')
    if not lines:
        return ""
    if not setting:
        lines[0] = lines[0][0].upper() + lines[0][1:]
    return (setting[0].upper() + setting[1:] + ", " if setting else "") + "\n".join(lines)


def _event_line(entry, name, locale="zh_CN"):
    if normalize_locale(locale) == "en":
        return _english_event_line(entry, name)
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


def _edited_text(edit, entries, name, locale="zh_CN"):
    known = {}
    for entry in entries[:edit["count"]]:
        rendered = _event_line(entry, name, locale)
        known[_legacy_event_line(entry, name)] = rendered
        if locale == "en":
            known[_event_line(entry, name)] = rendered
    return "\n\n".join(known.get(paragraph, paragraph) for paragraph in edit["text"].split("\n\n"))


def day_text(journal, name, day, locale="zh_CN"):
    entries = [entry for entry in journal["entries"] if entry["day"] == day]
    edit = journal.get("edits", {}).get(str(day), {"text": "", "count": 0})
    return "\n\n".join(part for part in
                       (_edited_text(edit, entries, name, locale), *(_event_line(entry, name, locale) for entry in entries[edit["count"]:])) if part)


def _summary_sections(journal, *, before=None, locale="zh_CN"):
    periods = [(row["start"], row["end"], row["text"]) for row in journal["summaries"]
               if row["text"] and (before is None or row["end"] < before)]
    sections = []
    for start, end, text in sorted(periods):
        if start == end:
            sections.append(t("第{day}天：", locale, day=start) + f"\n{text}" if start else text)
        else:
            sections.append(t("第{start}~{end}天", locale, start=start, end=end) + f"\n{text}")
    return sections


def format_journal(journal, name, *, day=None, archive=False, locale="zh_CN"):
    locale = normalize_locale(locale)
    sections = []
    long_term = journal.get("long_term", "")
    if long_term or archive:
        sections.append((t("【长期记忆】", locale) + f"\n{long_term}").rstrip())
    summaries = _summary_sections(journal, before=None if archive else day, locale=locale)
    if archive or (locale == "en" and summaries):
        sections.append(t("【往日摘要】", locale))
    sections.extend(summaries)
    if archive:
        sections.append(t("## 原始记录", locale))
        days = sorted({entry["day"] for entry in journal["entries"]} | {int(key) for key in journal.get("edits", {})})
        sections.extend(t("第{day}天：", locale, day=value) + "\n" + "\n\n".join(_event_line(entry, name, locale)
                        for entry in journal["entries"] if entry["day"] == value) for value in days)
        sections.extend(t("第{day}天（手动编辑）：", locale, day=value) + "\n" + _edited_text(
            edit, [entry for entry in journal["entries"] if entry["day"] == int(value)], name, locale)
                        for value, edit in journal.get("edits", {}).items())
    elif day is not None and (text := day_text(journal, name, day, locale)):
        sections.append(t("第{day}天：", locale, day=day) + "\n" + text)
    separator = ":" if locale == "en" else "："
    return f"{name}{separator}\n" + "\n\n".join(sections) if sections else ""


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
