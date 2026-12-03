"""Build role prompts from editable personas and native descriptions."""
from pathlib import Path

from .persona_store import ACTOR_LABELS, DEFAULT_CONFIG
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


PRESET_GUIDES = {
    "专一": "一心想着一个人，不和恋人以外的人上床；嫉妒心强，耐得住寂寞，对心仪对象忠诚专一。",
    "容易随波逐流": "感情容易动摇转移，寂寞或被温柔对待时极易顺从；身体敏感，容易被带偏并主动靠过来。",
    "碧池": "贞操观开放，和谁都能上床且毫无愧疚；容易动心、性欲强、会主动挑逗邀请，不会嫉妒。",
}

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


def _infer_preset_from_traits(raw_traits):
    if not isinstance(raw_traits, dict) or not raw_traits:
        return ""
    chastity = str(raw_traits.get("chastity", ""))
    fickle = str(raw_traits.get("fickleness", ""))
    initiative = str(raw_traits.get("initiative", ""))
    jealousy = str(raw_traits.get("jealousy", ""))
    libido = str(raw_traits.get("libido", ""))
    loneliness = str(raw_traits.get("loneliness", ""))
    if chastity in ("any", "loose", "open") and (
        initiative in ("carnivore", "aggressive") or libido in ("insatiable", "high") or jealousy in ("indifferent", "none")
    ):
        return "碧池"
    if fickle in ("fickle", "flighty") and loneliness in ("lonely", "needy") and chastity in ("moody", "any", "loose"):
        return "容易随波逐流"
    if fickle == "devoted" and chastity in ("lover_only", "cautious") and jealousy in ("jealous", "possessive"):
        return "专一"
    return ""


def _live_trait_directive(sheet, raw_traits):
    preset = str(sheet.get("当前性格预设", "")).strip() or _infer_preset_from_traits(raw_traits)
    notes = []
    if preset in PRESET_GUIDES:
        notes.append(f"当前性格预设为「{preset}」：{PRESET_GUIDES[preset]}")
    for (label, value), desc in TRAIT_OVERRIDES.items():
        if sheet.get(label) == value:
            notes.append(f"{label}={value}（{desc}）")
    special = str(sheet.get("当前特殊状态", "")).strip()
    if special:
        notes.append(f"当前特殊状态：{special}")
    if not notes:
        return ""
    return "以下为本局实时生效的原作性格与状态机制，对话态度必须严格服从，不得与机制割裂：" + "；".join(notes)


def role_blocks(event, record, persona_store=None):
    ids = actors_for(event)
    if not ids:
        return {"system": "", "character": ""}
    config = persona_store.load() if persona_store is not None else DEFAULT_CONFIG
    observed = record.get("character_context", {})
    heroine_states = record.get("state_after", {}).get("heroines", {})
    systems, characters = [], []
    for entity in ids:
        name = event.names.get(entity) or ACTOR_LABELS[entity]
        system = config["system_prompts"]["rival" if entity == "rival" else "heroine"]
        systems.append(system.replace("{char}", name))
        sheet = observed.get(entity, {})
        persona = config["characters"][entity]
        settings = [("角色定位", persona.get("archetype")), ("人物简介", persona.get("bio"))]
        if entity == "rival":
            settings.append(("性格指引", persona.get("personality_presets", {}).get(sheet.get("性格"))))
        else:
            raw_traits = heroine_states.get(entity, {}).get("traits", {}) if isinstance(heroine_states, dict) else {}
            directive = _live_trait_directive(sheet, raw_traits)
            if directive:
                settings.append(("当前生效的原作机制性格指引", directive))
        settings.extend((("说话风格与称呼", persona.get("speech_style")),
                         ("关系阶段行为指引", persona.get("relationship_guide")),
                         ("自定义能力与附加规则", persona.get("capabilities"))))
        lines = [f"请你扮演以下角色：{name}"]
        lines.extend(f"{label}：{value.strip()}" for label, value in settings if isinstance(value, str) and value.strip())
        lines.extend(f"{label}：{value}" for label, value in sheet.items()
                     if (isinstance(value, str) and value.strip()) or type(value) in (int, float, bool))
        characters.append("\n".join(lines))
    return {"system": "\n\n".join(systems), "character": "\n\n".join(characters)}
