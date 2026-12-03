"""Describe the current event and state in the model-facing prompt."""
from functools import lru_cache
import json
from pathlib import Path

from .prompt_debug import action_label, load_labels
from .prompt_scheduler import MODULE_ORDER, serialize_prompt

ROOT = Path(__file__).resolve().parents[2] / "data"
SLOTS = {"early": "清晨", "morning": "上午", "noon": "中午", "afternoon": "下午",
         "evening": "傍晚", "night": "夜晚", "late": "深夜"}
RELATIONS = {"stranger": "彼此不熟", "friend": "朋友", "lover": "恋人", "ex": "已分手",
             "lover_secret": "秘密恋人", "quarrel": "正在闹矛盾"}
STATS = {"affection": "好感度", "mood": "心情值", "pleasure": "愉悦度",
         "loneliness": "孤独感", "drunk": "醉酒程度"}


@lru_cache(maxsize=1)
def _room_names():
    path = ROOT / "rooms.json"
    rooms = json.loads(path.read_text(encoding="utf-8-sig"), strict=False).get("rooms", [])
    if isinstance(rooms, dict):
        rooms = [{"id": key, **value} for key, value in rooms.items() if isinstance(value, dict)]
    return {room["id"]: room.get("name", "") for room in rooms if "id" in room}


def _current(value):
    return value[-1] if isinstance(value, list) else value


def room_label(room):
    name = _room_names().get(room, "")
    return load_labels().get(name, name)


def describe_event(event, raw, state):
    action = action_label(raw)
    user = event.names.get("pc") or "玩家"
    target = event.names.get(raw.get("target"))
    recipient = f"对{target}" if target else ""

    at = state.get("at", {})
    day, slot, room = (_current(at.get(key)) for key in ("day", "slot", "room"))
    return user, recipient, action, day, SLOTS.get(slot), room_label(room)


def build_model_prompt(event, blocks):
    user, recipient, action, day, time, place = describe_event(event, blocks["event"], blocks["state"])
    state = blocks["state"]
    scene = (("天数", day), ("时段", time), ("地点", place or None))
    state_text = [f"{label}：{value}" for label, value in scene if value is not None]
    for entity in event.entity_ids:
        name = event.names.get(entity)
        if not name:
            continue
        facts = state.get("actors", {}).get(entity, {})
        relation = RELATIONS.get(_current(facts.get("relation")))
        if relation:
            state_text.append(f"{name}与{user}的关系：{relation}")
        for key, label in STATS.items():
            value = _current(facts.get(key))
            if value is not None:
                state_text.append(f"{name}的{label}：{value}")

    prompt = dict.fromkeys(MODULE_ORDER, "")
    for name in ("system", "character", "memory", "pre_input", "post_input"):
        if isinstance(blocks.get(name), str):
            prompt[name] = blocks[name]
    prompt["event"] = f"当前事件：{user}{recipient}进行{action}"
    reference = []
    for message in event.messages:
        for row in message.evidence:
            if row["kind"] == "dialogue":
                reference.append(f'{row["name"]}「{row["text"]}」')
            elif row["kind"] == "narration" and row.get("actor_id"):
                reference.append(row["text"])
    if reference:
        voice = "；".join(reference)
        if len(voice) > 400:
            voice = voice[:399] + "…"
        prompt["event"] += "\n原作本轮语气/意图参考：" + voice
    prompt["state"] = "\n".join(state_text)
    prompt["input"] = blocks["input"]
    prompt["output_format"] = blocks["output_format"]["text"]
    return serialize_prompt(prompt)
