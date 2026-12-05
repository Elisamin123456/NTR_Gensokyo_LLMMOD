"""Build role prompts from editable personas and native descriptions."""
from pathlib import Path
import re

from .i18n import has_cjk, normalize_locale, t
from .persona_store import (ACTOR_LABELS, PRESET_OVERRIDES, PRESET_OVERRIDES_EN, default_config,
                            effective_character, infer_preset)
from .prompt_debug import game_label
from .prompt_interpreter import log_slots


DOCS = Path(__file__).resolve().parents[2] / "docs"
HERO_NAMES = {actor: label for actor, label in ACTOR_LABELS.items() if actor != "rival"}


def actors_for(event):
    speakers = [slot.speaker_id for slot in log_slots(event)]
    if not speakers:
        speakers = [row.get("speaker_id") for row in event.event.get("logs", ()) if row["kind"] == "dialogue"]
    speakers = [entity for entity in speakers if entity in HERO_NAMES or entity == "rival"]
    target = event.event.get("target")
    if not speakers and (target in HERO_NAMES or target == "rival"):
        speakers.append(target)
    return tuple(dict.fromkeys(speakers))


TRAIT_OVERRIDES = {
    ("贞操观念", "和谁都能上床"): "对身体接触和亲密行为极为开放，即使非恋人也乐于接受，毫无愧疚感",
    ("贞操观念", "看心情"): "气氛合适或心情好时就会顺势接受亲密邀请",
    ("贞操观念", "对恋人也很谨慎"): "身体边界非常严格，除非深爱且信任否则坚决抗拒越界",
    ("易动心程度", "见异思迁"): "心意极易动摇，心情不好或被别人关心时很快就会移情",
    ("易动心程度", "容易动心"): "很容易对温柔体贴的人产生好感并动摇",
    ("积极性", "肉食"): "极其主动大胆，会直接示好、挑逗甚至主动邀请独处",
    ("积极性", "积极"): "会主动搭话、靠近和表达好感",
    ("嫉妒心", "不在意"): "对多角关系毫不在意，不会因为你和别人亲近而吃醋",
    ("嫉妒心", "占有欲强"): "独占欲极强，看到你和别人亲近会强烈吃醋并耿耿于怀",
    ("性欲强度", "绝伦"): "欲望非常旺盛，经常产生强烈渴求并主动索取",
    ("性欲强度", "旺盛"): "欲望较强，容易被撩动情绪",
    ("怕寂寞", "求关注"): "非常怕寂寞，极度渴望陪伴，被冷落时很容易倒向主动关心自己的人",
    ("修罗场反应", "不在乎"): "即使出轨败露也无所谓，对自己的出轨同样毫无愧疚",
}


def _live_trait_directive(sheet, preset):
    notes = [f"当前性格预设为「{preset}」"] if preset in PRESET_OVERRIDES else []
    for (label, value), desc in TRAIT_OVERRIDES.items():
        if sheet.get(label) == value:
            notes.append(f"{label}={value}（{desc}）")
    special = str(sheet.get("当前特殊状态", "")).strip()
    if special:
        notes.append(f"当前特殊状态：{special}")
    if not notes:
        return ""
    return "本局实时生效的原作性格与状态机制：" + "；".join(notes)


def character_context(sheet, locale="zh_CN"):
    if normalize_locale(locale) != "en":
        return dict(sheet)
    status = {
        "催眠中（言听计从，无法违抗）": "Hypnotized (obedient and unable to resist)",
        "醉酒中（口风变松、容易随波逐流）": "Drunk (more talkative and easily swayed)",
        "今日情绪动摇（容易随波逐流）": "Emotionally unsettled today (easily swayed)",
        "当前衣着：只穿内衣": "Wearing underwear only",
        "当前衣着：赤身裸体": "Nude",
    }
    context = {}
    for key, value in sheet.items():
        key_en = t(key, "en")
        if isinstance(value, str):
            if key_en == "Special Status" and has_cjk(value):
                parts = re.split(r"[；;]\s*", value)
                value = "; ".join(status.get(part, part) for part in parts if part in status or not has_cjk(part))
            else:
                value = game_label(value, "en")
        if not (has_cjk(key_en) or has_cjk(value)):
            context[key_en] = value
    return context


def role_blocks(event, record, persona_store=None, locale="zh_CN"):
    locale = normalize_locale(locale)
    english = locale == "en"
    ids = actors_for(event)
    if not ids:
        return {"system": "", "character": ""}
    config = persona_store.load() if persona_store is not None else default_config(locale)
    observed = record.get("character_context", {})
    heroine_states = record.get("state_after", {}).get("heroines", {})
    systems, characters = [], []
    preset_key, archetype_key, personality_key = (t(key, locale) for key in ("当前性格预设", "性格类型", "性格"))
    overrides = PRESET_OVERRIDES_EN if english else PRESET_OVERRIDES
    separator = ": " if english else "："
    for entity in ids:
        name = event.names.get(entity) or t(ACTOR_LABELS[entity], locale)
        system = config["system_prompts"]["rival" if entity == "rival" else "heroine"]
        systems.append(system.replace("{char}", name))
        sheet = character_context(observed.get(entity, {}), locale)
        preset = ""
        if entity != "rival":
            raw_traits = heroine_states.get(entity, {}).get("traits")
            observed_preset = sheet.pop(preset_key, "")
            preset = infer_preset(raw_traits, locale) if isinstance(raw_traits, dict) else observed_preset
            if preset in overrides or config["custom_overrides"].get(entity):
                sheet.pop(archetype_key, None)
        persona = (persona_store.effective_character(entity, preset) if persona_store is not None
                   else effective_character(config, entity, preset, locale))
        settings = [("角色定位", persona.get("archetype")), ("人物简介", persona.get("bio"))]
        if entity == "rival":
            settings.append(("性格指引", persona.get("personality_presets", {}).get(sheet.get(personality_key))))
        else:
            directive = "" if english else _live_trait_directive(sheet, preset)
            if english:
                sheet[preset_key] = preset or t("默认", locale)
            if directive:
                settings.append(("当前生效的原作机制性格指引", directive))
        settings.extend((("说话风格与称呼", persona.get("speech_style")),
                         ("关系阶段行为指引", persona.get("relationship_guide")),
                         ("自定义能力与附加规则", persona.get("capabilities"))))
        lines = [f"Play the following character: {name}" if english else f"请你扮演以下角色：{name}"]
        lines.extend(f"{t(label, locale)}{separator}{value.strip()}" for label, value in settings if isinstance(value, str) and value.strip())
        lines.extend(f"{label}{separator}{value}" for label, value in sheet.items()
                     if (isinstance(value, str) and value.strip()) or type(value) in (int, float, bool))
        characters.append("\n".join(lines))
    return {"system": "\n\n".join(systems), "character": "\n\n".join(characters)}
