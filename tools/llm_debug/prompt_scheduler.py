"""Assemble prompt blocks and select the requested display template."""
import json

from .i18n import has_cjk, normalize_locale, t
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


def _attitudes(event, slots, user, locale="zh_CN"):
    english = normalize_locale(locale) == "en"
    actors = {slot.speaker_id: slot.name for slot in slots if slot.speaker_id and slot.speaker_id != "pc"}
    capture = event.event
    action = action_label(capture, locale)
    labels = reaction_labels(locale)
    lines = []
    for entity, name in actors.items():
        prefix = (f"{name}: " if english else f"{name}：") if name and len(actors) > 1 else ""
        face = capture.get("reactions", {}).get(entity)
        cues = [(kind, value) for kind, value, who in capture.get("cues", []) if who == entity]
        faces = [face, *(value for kind, value in cues if kind == "reaction")]
        reactions = list(dict.fromkeys(labels[value] for value in faces if value in labels and (not english or not has_cjk(labels[value]))))
        if (any(kind in ("refuse", "refused") for kind, _ in cues)
                or any(message.refused and any(slot.speaker_id == entity for slot in message.slots)
                       for message in event.messages)):
            reactions.append(t("拒绝", locale))
        if reactions:
            lines.append(f"{prefix}Your reaction to {action} was {', '.join(reactions)}." if english
                         else f"{prefix}你对这次{action}的反应是{'、'.join(reactions)}。")
        changes = capture.get("attitude_changes", {}).get(entity, {})
        for direction, sign in (("增加", 1), ("减少", -1)):
            values = [(f"{t(label, locale).lower()} by {abs(changes[key]):g} points" if english
                       else f"{label}{abs(changes[key]):g}点") for key, label in ATTITUDE_LABELS.items()
                      if changes.get(key, 0) * sign > 0]
            if values:
                verb = "increased" if sign > 0 else "decreased"
                lines.append(f"{prefix}{user}'s action ({action}) {verb} your {', '.join(values)}." if english
                             else f"{prefix}你因为{user}的{action}，对他{direction}了{'、'.join(values)}。")
    return lines


def output_format(event, locale="zh_CN"):
    english = normalize_locale(locale) == "en"
    slots = log_slots(event)
    if not slots:
        return "Keep the original output." if english else "保持原作输出。"
    user = event.names.get("pc") or t("玩家", locale)
    if english:
        template = "\n".join(f'{slot.name} "Your dialogue to {user}" Your action' for slot in slots)
        return "\n".join([*_attitudes(event, slots, user, locale),
                          "Reply in natural English. Follow this format, with one entry per line:", template])
    template = "\n".join(
        f"{slot.name}「你对{user}的对话」你的动作"
        for slot in slots
    )
    return "\n".join([*_attitudes(event, slots, user), f"请你以:'{template}'的格式进行输出"])


def hook_blocks(event, raw_input="", locale="zh_CN"):
    return {"event": event.event, "state": event.state, "input": raw_input.strip(),
            "output_format": {"text": output_format(event, locale)}}
