"""Editable text around player input, scoped to the Mod configuration."""
import json

from .api_client import write_json
from .persona_store import ALL_ACTORS
from .role_context import actors_for


EMPTY = {"prefix": "", "suffix": ""}


class CustomPrompt:
    def __init__(self, path):
        self.path = path

    def sections(self):
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.is_file() else {}

    def set(self, actor, prefix, suffix):
        if actor != "global" and actor not in ALL_ACTORS:
            raise ValueError("未知的自定义配置页面")
        sections = self.sections()
        sections[actor] = {"prefix": prefix, "suffix": suffix}
        write_json(self.path, sections)

    def around(self, event):
        data = self.sections()
        global_text = data.get("global", EMPTY)
        roles = [data[actor] for actor in actors_for(event) if actor in data]
        return {
            "pre_input": "\n\n".join(text for text in (global_text["prefix"], *(r["prefix"] for r in roles)) if text),
            "post_input": "\n\n".join(text for text in (*(r["suffix"] for r in roles), global_text["suffix"]) if text),
        }
