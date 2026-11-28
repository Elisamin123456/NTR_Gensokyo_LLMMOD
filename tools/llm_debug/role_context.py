"""Build role prompts from the project's authored templates and native descriptions."""
from functools import lru_cache
from pathlib import Path
import re

from .prompt_interpreter import log_slots


DOCS = Path(__file__).resolve().parents[2] / "docs"
HERO_NAMES = {"reimu": "灵梦", "marisa": "魔理沙", "sanae": "早苗", "sakuya": "咲夜"}


def _text(name):
    return (DOCS / f"prompt_{name}.md").read_text(encoding="utf-8-sig")


@lru_cache(maxsize=1)
def _templates():
    def quoted(source):
        return re.findall(r'^"(?!")([\s\S]*?)"\s*$', source, re.M)

    systems, character = quoted(_text("system")), quoted(_text("character"))
    intros = {}
    for entity, name in HERO_NAMES.items():
        intros[entity] = quoted(_text("character").split(f"/{name}/", 1)[1])[0]
    return systems[0], systems[1], character[0], intros


def actors_for(event):
    speakers = [slot.speaker_id for slot in log_slots(event)]
    if not speakers:
        speakers = [row.get("speaker_id") for row in event.event.get("logs", ()) if row["kind"] == "dialogue"]
    speakers = [entity for entity in speakers if entity in HERO_NAMES or entity == "rival"]
    target = event.event.get("target")
    if not speakers and (target in HERO_NAMES or target == "rival"):
        speakers.append(target)
    return tuple(dict.fromkeys(speakers))


def role_blocks(event, record):
    ids = actors_for(event)
    if not ids:
        return {"system": "", "character": ""}
    heroine, rival, intro_template, intros = _templates()
    observed = record.get("character_context", {})
    systems, characters = [], []
    for entity in ids:
        name = event.names.get(entity) or HERO_NAMES.get(entity, "对手")
        systems.append((rival if entity == "rival" else heroine).replace("{char}", name))
        sheet = observed.get(entity, {})
        lines = [f"{label}：{value}" for label, value in sheet.items() if isinstance(value, str) and value]
        if entity != "rival":
            intro = intro_template.replace("{char}", name).replace("{角色介绍}", intros[entity])
            lines.insert(0, intro)
        if lines:
            characters.append("\n".join(lines))
    return {"system": "\n\n".join(systems), "character": "\n\n".join(characters)}
