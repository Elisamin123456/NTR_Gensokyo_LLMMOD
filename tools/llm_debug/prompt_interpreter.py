"""Read the event and apply its dialogue or action format to the original log."""
from dataclasses import dataclass, replace
import re

from .i18n import has_cjk, normalize_locale, t
from .prompt_debug import game_label
from .json_protocol import ProtocolError, parse_json


EN_DIALOGUE = re.compile(r'^\s*(?P<name>.+?)(?:\s*:\s*|\s+)"(?P<body>(?:[^"\\]|\\.)*)"(?P<action>.*)$')
EN_NARRATION = re.compile(r"^(?:walks?|steps?|looks?|turns?|sits?|stands?|nods?|smiles?|sighs?|says?|asks?|returns?|leaves?|enters?|shakes?|pauses?)\b", re.I)
QUOTED = re.compile(r'「(?P<ja>[^「」\r\n]*)」|"(?P<en>(?:[^"\\]|\\.)*)"')
FORMAT_TAG = re.compile(r"\[/?[a-z_]+(?:=[^\]\r\n]*)?\]")
HEADING = re.compile(r"―― .+ ――")
SENTENCE_END = re.compile(r"(?<=[。！？])\s*")
ACTION_START = re.compile(
    r"^(?:已经|正在?|刚刚?|主动|忽然|突然|马上|随即|连忙|再度|又|便|就|也|还|一屁股|"
    r"随意地|静静地|悄悄地|轻轻地|慢慢地|默默地|慌忙|理所当然地)*"
    r"(?:把|朝|向你|走|坐|站|端|递|拿|抬|低|转|停|拉|伸|推|靠|贴|碰|挡|"
    r"回来|离开|来到|跑|起身|弯|趴|蹲|挥|招|点头|摇头|说|问|喊)"
)
ACTOR_STATS = {
    "pc": ("affection", "mood", "pleasure"),
    "self": ("loneliness", "drunk"),
}
ATTITUDE_STATS = (("pc", "affection"), ("self", "lust"), ("pc", "mood"), ("self", "loneliness"))


@dataclass(frozen=True)
class LogSlot:
    source_log_id: str
    speaker_id: str
    name: str

    def format(self, action, dialogue, locale="zh_CN"):
        if normalize_locale(locale) == "en":
            return f'{self.name} "{dialogue}" {action}'.strip()
        speech = f"{self.name}「'{dialogue}'」"
        return speech + action if action else speech


@dataclass(frozen=True)
class LogMessage:
    source_log_id: str
    original: str
    evidence: tuple[dict, ...]
    slots: tuple[LogSlot, ...]
    refused: bool

    def render(self, replacements):
        formatted = [replacements[slot.source_log_id] for slot in self.slots if slot.source_log_id in replacements]
        return "\n".join(formatted) if formatted else self.original


@dataclass(frozen=True)
class InterpretedEvent:
    event: dict
    state: dict
    entity_ids: tuple[str, ...]
    names: dict
    messages: tuple[LogMessage, ...]
    locale: str = "zh_CN"


def _one_line(value):
    return " ".join(value.split())


def _speaker_pattern(aliases):
    if not aliases:
        return None
    names = "|".join(re.escape(name) for name in sorted(aliases, key=len, reverse=True))
    return re.compile(rf"(?:\[[a-z_]+(?:=[^\]\r\n]*)?\])*(?P<name>{names})(?:\[/[a-z_]+\])*(?:\s*[:：])?\s*$")


def _log_message(line, aliases, speaker_pattern, replace_log, locale="zh_CN", names_by_id=None):
    source_id, original = line["source_log_id"], line["text"]
    edits, evidence = [], []
    names = sorted(aliases, key=len, reverse=True)
    english = normalize_locale(locale) == "en"

    def dialogue(name, ids, body):
        actor = next(iter(ids)) if len(ids) == 1 else ""
        entry = {"kind": "dialogue", "speaker_id": actor, "name": name,
                 "text": _one_line(FORMAT_TAG.sub("", body))}
        evidence.append(entry)
        if replace_log and actor != "pc":
            edits.append({**entry, "name": (names_by_id or {}).get(actor) or name
                          if english and has_cjk(name) else name})

    for raw in original.split("\n"):
        def fixed(kind, text):
            clean = _one_line(FORMAT_TAG.sub("", text))
            last = {}
            for clause in SENTENCE_END.split(clean) if kind == "narration" else (clean,):
                if not clause:
                    continue
                row = {"kind": kind, "text": clause}
                if kind == "narration":
                    for name in names:
                        if not clause.startswith(name):
                            continue
                        action = clause[len(name):].lstrip()
                        if len(aliases[name]) == 1 and (action.startswith(("は", "が")) or ACTION_START.match(action)
                                                        or (english and EN_NARRATION.match(action))):
                            row["actor_id"] = next(iter(aliases[name]))
                            row["name"] = name
                            row["action"] = action.removeprefix("は").removeprefix("が").lstrip(" 、，")
                        break
                evidence.append(row)
                last = row
            return last

        plain = FORMAT_TAG.sub("", raw).strip()
        if HEADING.fullmatch(plain):
            fixed("heading", plain)
        elif plain.startswith("（") and plain.endswith("）") and "：" in plain:
            fixed("feedback", plain)
        else:
            cursor = 0
            quote_depth = 0
            for quoted in QUOTED.finditer(raw):
                gap = raw[cursor:quoted.start()]
                quote_depth = max(0, quote_depth + gap.count("「") - gap.count("」"))
                speaker = speaker_pattern.search(gap) if speaker_pattern else None
                if speaker and speaker["name"].isascii() and speaker.start("name") > 0:
                    previous = gap[speaker.start("name") - 1]
                    if previous.isascii() and (previous.isalnum() or previous == "_"):
                        speaker = None
                if speaker and quoted["en"] is not None:
                    before_name = FORMAT_TAG.sub("", gap[:speaker.start()]).strip()
                    if before_name and before_name[-1] not in '.!?。！？"」':
                        speaker = None
                ids = aliases[speaker["name"]] if speaker else ()
                body = quoted["ja"] if quoted["ja"] is not None else quoted["en"].replace(r'\"', '"')
                if ids and not quote_depth and body.strip():
                    fixed("narration", gap[:speaker.start()])
                    dialogue(speaker["name"], ids, body)
                else:
                    preceding = fixed("narration", gap)
                    if preceding.get("actor_id") and not quote_depth and body.strip():
                        evidence.append({"kind": "dialogue", "speaker_id": preceding["actor_id"],
                                         "name": preceding["name"], "text": _one_line(FORMAT_TAG.sub("", body))})
                    else:
                        fixed("quote", quoted[0])
                cursor = quoted.end()
            fixed("narration", raw[cursor:])
    slots = []
    for number, entry in enumerate(edits, start=1):
        anchor = source_id if len(edits) == 1 else f"{source_id}#{number}"
        slots.append(LogSlot(anchor, entry["speaker_id"], entry["name"]))
    return LogMessage(source_id, original, tuple(evidence), tuple(slots), line.get("refused") is True)


def _observed(before, after):
    return [before, after] if before is not None and before != after else after


def _state_block(event, stats, participants):
    before, after = stats["before"], stats["after"]
    past, now = stats.get("facts_before", {}), stats.get("facts_after", {})
    clock = {key: _observed(event.get("progress_before", {}).get(key, before.get(key)), value)
             for key, value in event["progress"].items()}
    if now.get("room") is not None:
        clock["room"] = _observed(past.get("room"), now["room"])
    actors = {}
    for entity in participants:
        old = before.get("heroines", {}).get(entity, {})
        current = after.get("heroines", {}).get(entity, {})
        values = {}
        relation = now.get("relations", {}).get(entity)
        if relation:
            values["relation"] = _observed(past.get("relations", {}).get(entity), relation)
        for group, keys in ACTOR_STATS.items():
            for key in keys:
                value = current.get(group, {}).get(key)
                if value is not None:
                    values[key] = _observed(old.get(group, {}).get(key), value)
        if values:
            actors[entity] = values
    state = {"at": clock}
    if actors:
        state["actors"] = actors
    return state


def _event_log(messages, event_id, target, name):
    if any(message.slots for message in messages):
        return messages
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if any(part["kind"] in {"narration", "quote"} for part in message.evidence):
            updated = replace(message, slots=(LogSlot(message.source_log_id, target, name),))
            return (*messages[:index], updated, *messages[index + 1:])
    source = f"{event_id}:fallback"
    return (*messages, LogMessage(source, "", (), (LogSlot(source, target, name),), False))


def _attitude_changes(stats, speakers):
    changes = {}
    for entity in speakers:
        if entity == "rival":
            before = {"self": stats["before"].get("rival", {})}
            after = {"self": stats["after"].get("rival", {})}
        else:
            before = stats["before"].get("heroines", {}).get(entity, {})
            after = stats["after"].get("heroines", {}).get(entity, {})
        for group, key in ATTITUDE_STATS:
            old, new = before.get(group, {}), after.get(group, {})
            if key not in old or key not in new:
                continue
            delta = new[key] - old[key]
            if key == "affection" and "affection_carry" in old and "affection_carry" in new:
                delta = (delta * 1000 + new["affection_carry"] - old["affection_carry"]) / 1000
            if delta:
                changes.setdefault(entity, {})[key] = delta
    return changes


def interpret_hook(parts, catalog=None, *, replace_log=False, locale="zh_CN"):
    """Use only captured evidence and a caller-supplied identity catalog."""
    event, stats = parts["event"], parts["stats"]
    locale = normalize_locale(locale)
    header = event["event"]
    kind = header["kind"]
    params = event.get("action_parameters", {})
    target = header.get("entity_id") or params.get("target") or ""
    cue_rows = tuple(dict.fromkeys(
        (cue.get("kind", ""), cue.get("arg", ""), cue.get("who", ""))
        for key in ("cues", "emitted_cues") for cue in event.get(key, [])
    ))
    actor_ids = dict.fromkeys((header.get("entity_id"), params.get("target"),
                               *(who for _, _, who in cue_rows)))
    participants = [entity for entity in actor_ids if entity]
    catalog = catalog or {}
    aliases = {}
    names_by_id = {entity: entry.get("profile", {}).get("name", "") for entity, entry in catalog.items()}
    for entity, names in stats.get("speaker_names", {}).items():
        for name in names:
            if name:
                aliases.setdefault(name, set()).add(entity)
                translated = game_label(name, locale) if locale == "en" else name
                if locale == "en" and not has_cjk(translated):
                    aliases.setdefault(translated, set()).add(entity)
                if not names_by_id.get(entity) and (locale != "en" or not has_cjk(translated)):
                    names_by_id[entity] = translated
    for entity, entry in catalog.items():
        for name in entry.get("aliases", ()):
            if name:
                aliases.setdefault(name, set()).add(entity)
    if locale == "en":
        for entity, label in (("pc", "玩家"), ("rival", "对手"), ("reimu", "灵梦"), ("marisa", "魔理沙"),
                              ("sanae", "早苗"), ("sakuya", "咲夜")):
            name = t(label, locale)
            names_by_id.setdefault(entity, name)
            aliases.setdefault(name, set()).add(entity)
    speaker_pattern = _speaker_pattern(aliases)
    messages = tuple(_log_message(line, aliases, speaker_pattern, replace_log, locale, names_by_id)
                     for line in event["log_segments"])
    if replace_log:
        messages = _event_log(messages, event["event_id"], target, names_by_id.get(target, ""))
    observed_actors = (entry.get("speaker_id") or entry.get("actor_id") for msg in messages for entry in msg.evidence)
    participants = tuple(dict.fromkeys((*participants, *(actor for actor in observed_actors if actor))))
    evidence = {"event_id": event["event_id"], "kind": kind}
    for label, value in (("action", header.get("id")), ("target", target),
                         ("parent_event_id", event.get("parent_event_id"))):
        if value:
            evidence[label] = value
    if event.get("action_id") and event["action_id"] != event["event_id"]:
        evidence["action_id"] = event["action_id"]
    command = params.get("command", {})
    option = command.get("label") or command.get("name")
    if isinstance(option, str):
        evidence["option"] = option
    cues = [list(cue) for cue in cue_rows if cue[0] in ("param", "reaction", "prompt", "refuse", "refused", "stage_reached", "approach")
            and cue != (kind, header.get("id"), header.get("entity_id"))]
    if cues:
        evidence["cues"] = cues
    reactions = event.get("original_reactions", {})
    visible_reactions = {key: reactions[key] for key in participants
                         if type(reactions.get(key)) in (str, bool, int, float)}
    if visible_reactions:
        evidence["reactions"] = visible_reactions
    location_key = t("当前位置", locale)
    locations = {entity: value for entity, row in event.get("character_context", {}).items()
                 if isinstance(raw := row.get(location_key, row.get("当前位置")), str)
                 and (value := game_label(raw, locale) if locale == "en" else raw)
                 and (locale != "en" or not has_cjk(value))}
    if locations:
        evidence["actor_locations"] = locations
    speakers = dict.fromkeys(slot.speaker_id for message in messages for slot in message.slots
                             if slot.speaker_id and slot.speaker_id != "pc")
    if changes := _attitude_changes(stats, speakers):
        evidence["attitude_changes"] = changes
    if messages:
        evidence["logs"] = [entry for message in messages for entry in message.evidence]
    return InterpretedEvent(evidence, _state_block(event, stats, participants), participants, names_by_id, messages, locale)


def log_slots(event):
    return [slot for message in event.messages for slot in message.slots]


def sample_response(event):
    english = getattr(event, "locale", "zh_CN") == "en"
    return {"log_output": [
        {"dialogue": "Sample dialogue", "action": "Sample action"} if english else
        {"dialogue": "对话内容", "action": "角色动作"} for _ in log_slots(event)
    ], "system_dispatch": {}}


def interpret_response(event, raw_response, locale="zh_CN"):
    response = parse_json(raw_response, locale=locale)
    if (not isinstance(response, dict) or set(response) != {"log_output", "system_dispatch"}
            or not isinstance(response["system_dispatch"], dict)):
        raise ProtocolError(t("回复须包含 log_output 数组和 system_dispatch 对象", locale))
    slots = log_slots(event)
    rows = response["log_output"]
    if not isinstance(rows, list) or len(rows) != len(slots):
        raise ProtocolError(t("回复条数与本次事件的输出格式不匹配", locale))
    segments = []
    for slot, row in zip(slots, rows):
        if (not isinstance(row, dict) or set(row) != {"dialogue", "action"} or
                any(not isinstance(text, str) or FORMAT_TAG.search(text) for text in row.values()) or
                not any(text.strip() for text in row.values())):
            raise ProtocolError(t("回复字段或正文与输出格式不匹配", locale))
        segments.append({"source_log_id": slot.source_log_id, "speaker_id": slot.speaker_id,
                         "text": slot.format(**row, locale=locale)})
    replacements = {row["source_log_id"]: row["text"] for row in segments}
    rendered = [
        {"source_log_id": message.source_log_id, "text": message.render(replacements),
         **({"refused": True} if message.refused else {})}
        for message in event.messages
    ]
    return {"log_output": {"segments": segments}, "system_dispatch": response["system_dispatch"],
            "rendered_log": rendered}
