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


def role_blocks(event, record, persona_store=None):
    ids = actors_for(event)
    if not ids:
        return {"system": "", "character": ""}
    config = persona_store.load() if persona_store is not None else DEFAULT_CONFIG
    observed = record.get("character_context", {})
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
        settings.extend((("说话风格与称呼", persona.get("speech_style")),
                         ("关系阶段行为指引", persona.get("relationship_guide")),
                         ("自定义能力与附加规则", persona.get("capabilities"))))
        lines = [f"请你扮演以下角色：{name}"]
        lines.extend(f"{label}：{value.strip()}" for label, value in settings if isinstance(value, str) and value.strip())
        lines.extend(f"{label}：{value}" for label, value in sheet.items()
                     if (isinstance(value, str) and value.strip()) or type(value) in (int, float, bool))
        characters.append("\n".join(lines))
    return {"system": "\n\n".join(systems), "character": "\n\n".join(characters)}
