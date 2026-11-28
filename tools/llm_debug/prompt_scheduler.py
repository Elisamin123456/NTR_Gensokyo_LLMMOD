"""Assemble prompt blocks and select the requested display template."""
import json

from .prompt_debug import action_label, reaction_labels
from .prompt_interpreter import log_slots


MODULE_ORDER = ("system", "character", "memory", "event", "state",
                "injected_prompt_mod", "pre_input", "input", "post_input", "output_format")
ATTITUDE_LABELS = {"affection": "好感度", "lust": "性欲", "mood": "心情", "loneliness": "寂寞"}


def compact_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def serialize_prompt(blocks):
    return "{\n" + ",\n\n".join(
        f"  {compact_json(name)}: {compact_json(blocks[name])}" for name in MODULE_ORDER
    ) + "\n}"


def _attitudes(event, slots, user):
    actors = {slot.speaker_id: slot.name for slot in slots if slot.speaker_id and slot.speaker_id != "pc"}
    capture = event.event
    action = action_label(capture)
    labels = reaction_labels()
    lines = []
    for entity, name in actors.items():
        prefix = f"{name}：" if name and len(actors) > 1 else ""
        face = capture.get("reactions", {}).get(entity)
        cues = [(kind, value) for kind, value, who in capture.get("cues", []) if who == entity]
        faces = [face, *(value for kind, value in cues if kind == "reaction")]
        reactions = list(dict.fromkeys(labels[value] for value in faces if value in labels))
        if (any(kind in ("refuse", "refused") for kind, _ in cues)
                or any(message.refused and any(slot.speaker_id == entity for slot in message.slots)
                       for message in event.messages)):
            reactions.append("拒绝")
        if reactions:
            lines.append(f"{prefix}你对这次{action}的反应是{'、'.join(reactions)}。")
        changes = capture.get("attitude_changes", {}).get(entity, {})
        for direction, sign in (("增加", 1), ("减少", -1)):
            values = [f"{label}{abs(changes[key]):g}点" for key, label in ATTITUDE_LABELS.items()
                      if changes.get(key, 0) * sign > 0]
            if values:
                lines.append(f"{prefix}你因为{user}的{action}，对他{direction}了{'、'.join(values)}。")
    return lines


def output_format(event):
    slots = log_slots(event)
    if not slots:
        return "保持原作输出。"
    user = event.names.get("pc") or "玩家"
    template = "\n".join(
        slot.name + (f"「你对{user}的对话」" if slot.has_dialogue else "") + "你的动作"
        for slot in slots
    )
    return "\n".join([*_attitudes(event, slots, user), f"请你以:'{template}'的格式进行输出"])


def hook_blocks(event, raw_input=""):
    return {"event": event.event, "state": event.state, "input": raw_input.strip(),
            "output_format": {"text": output_format(event)}}
