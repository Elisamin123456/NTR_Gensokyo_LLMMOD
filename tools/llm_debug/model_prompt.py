"""Describe the current event and state in the model-facing prompt."""
from .i18n import has_cjk, normalize_locale, t
from .prompt_debug import action_label, room_label
from .prompt_scheduler import MODULE_ORDER, serialize_prompt

SLOTS = {"early": "清晨", "morning": "上午", "noon": "中午", "afternoon": "下午",
         "evening": "傍晚", "night": "夜晚", "late": "深夜"}
RELATIONS = {"stranger": "彼此不熟", "friend": "朋友", "lover": "恋人", "ex": "已分手",
             "lover_secret": "秘密恋人", "quarrel": "正在闹矛盾"}
STATS = {"affection": "好感度", "mood": "心情值", "pleasure": "愉悦度",
         "loneliness": "孤独感", "drunk": "醉酒程度"}


RELATIONS_EN = dict(zip(RELATIONS, ("Stranger", "Friend", "Lover", "Ex", "Secret Lover", "Quarreling")))
STATS_EN = dict(zip(STATS, ("Affection", "Mood", "Pleasure", "Loneliness", "Intoxication")))


def _current(value):
    return (value[-1] if value else None) if isinstance(value, list) else value


def describe_event(event, raw, state, locale="zh_CN"):
    english = normalize_locale(locale) == "en"
    action = action_label(raw, locale)
    user = event.names.get("pc") or t("玩家", locale)
    target = event.names.get(raw.get("target"))
    recipient = (f" with {target}" if english else f"对{target}") if target else ""

    at = state.get("at", {})
    day, slot, room = (_current(at.get(key)) for key in ("day", "slot", "room"))
    return user, recipient, action, day, t(SLOTS.get(slot, ""), locale) or None, room_label(room, locale)


def build_model_prompt(event, blocks, locale="zh_CN"):
    english = normalize_locale(locale) == "en"
    user, recipient, action, day, time, place = describe_event(event, blocks["event"], blocks["state"], locale)
    state = blocks["state"]
    labels = ("Day", "Time", "Location") if english else ("天数", "时段", "地点")
    sep = ": " if english else "："
    scene = zip(labels, (day, time, place or None))
    state_text = [f"{label}{sep}{value}" for label, value in scene if value is not None]
    for entity in event.entity_ids:
        name = event.names.get(entity)
        if not name:
            continue
        facts = state.get("actors", {}).get(entity, {})
        relation = (RELATIONS_EN if english else RELATIONS).get(_current(facts.get("relation")))
        if relation:
            state_text.append(f"{name}’s relationship with {user}: {relation}" if english else f"{name}与{user}的关系：{relation}")
        for key, label in (STATS_EN if english else STATS).items():
            value = _current(facts.get(key))
            if value is not None:
                state_text.append(f"{name}’s {label.lower()}: {value}" if english else f"{name}的{label}：{value}")

    prompt = dict.fromkeys(MODULE_ORDER, "")
    for name in ("system", "character", "memory", "pre_input", "post_input"):
        if isinstance(blocks.get(name), str):
            prompt[name] = blocks[name]
    prompt["event"] = (f"Current event: {user} selected {action}{recipient}." if english
                       else f"当前事件：{user}{recipient}进行{action}")
    reference = []
    for message in event.messages:
        for row in message.evidence:
            if english and has_cjk(row["text"]):
                continue
            if row["kind"] == "dialogue":
                name = (event.names.get(row.get("speaker_id")) or row["name"]) if english else row["name"]
                if not english or not has_cjk(name):
                    reference.append(f'{name} "{row["text"]}"' if english else f'{name}「{row["text"]}」')
            elif row["kind"] == "narration" and row.get("actor_id"):
                reference.append(row["text"])
    if reference:
        voice = ("\n" if english else "；").join(reference)
        if len(voice) > 400:
            voice = voice[:399] + "…"
        prompt["event"] += ("\nOriginal dialogue and intent:\n" if english else "\n原作本轮语气/意图参考：") + voice
    prompt["state"] = "\n".join(state_text)
    prompt["input"] = blocks["input"]
    prompt["output_format"] = blocks["output_format"]["text"]
    return serialize_prompt(prompt)
