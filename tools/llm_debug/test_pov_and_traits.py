"""Tests for dynamic original trait presets, room-based POV witness memory, and knowledge sightings."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.llm_debug.background_activity import background_events
from tools.llm_debug.character_memory import CharacterMemory, stage
from tools.llm_debug.event_hook import split_event
from tools.llm_debug.prompt_interpreter import interpret_hook
from tools.llm_debug.role_context import role_blocks


CATALOG = {
    "reimu": {"profile": {"name": "灵梦"}, "aliases": ["灵梦"]},
    "marisa": {"profile": {"name": "魔理沙"}, "aliases": ["魔理沙"]},
    "sanae": {"profile": {"name": "早苗"}, "aliases": ["早苗"]},
    "sakuya": {"profile": {"name": "咲夜"}, "aliases": ["咲夜"]},
    "rival": {"profile": {"name": "拓海"}, "aliases": ["拓海"]},
}


def _record(action_id="talk", target="reimu", logs=None, pc_room="living", heroines=None, rival_room="living",
            character_context=None):
    default_heroines = {
        "reimu": {"room": "living", "self": {"asleep": False, "day_sleep": False}, "traits": {}},
        "marisa": {"room": "living", "self": {"asleep": False, "day_sleep": False}, "traits": {}},
        "sanae": {"room": "garden", "self": {"asleep": False, "day_sleep": False}, "traits": {}},
        "sakuya": {"room": "living", "self": {"asleep": True, "day_sleep": False}, "traits": {}},
    }
    if heroines:
        for key, val in heroines.items():
            default_heroines[key] = {**default_heroines[key], **val}
    state = {
        "day": 2, "slot": "noon", "ap": 2,
        "pc": {"name": "悠斗", "room": pc_room},
        "rival": {"name": "拓海", "room": rival_room},
        "heroines": default_heroines,
    }
    return {
        "event_id": "run:10", "sequence": 10,
        "event": {"kind": "command", "id": action_id, "entity_id": target},
        "action_parameters": {"target": target, "command": {"id": action_id, "label": "交谈" if action_id == "talk" else "大家一起聊"}},
        "log_segments": logs or [{"source_log_id": "run:10:0", "text": "灵梦「今天午饭不错。」点头。"}],
        "cues": [], "emitted_cues": [],
        "state_before": state, "state_after": state,
        "character_context": character_context or {},
    }


class PovAndTraitsTests(unittest.TestCase):
    def test_same_room_witnesses_record_conversation_while_other_rooms_and_asleep_do_not(self):
        rec = _record(action_id="talk", target="reimu")
        event = interpret_hook(split_event(rec), CATALOG, replace_log=True)
        response = {"log_output": [{"dialogue": "今天天气不错。", "action": "放下茶杯"}], "system_dispatch": {}}
        staged = stage(event, player_input="灵梦，午饭合胃口吗？", response=response, state=rec["state_after"])

        self.assertIn("reimu", staged)
        self.assertIn("marisa", staged)
        self.assertIn("rival", staged)
        self.assertNotIn("sanae", staged)   # in garden, not in living room
        self.assertNotIn("sakuya", staged)  # asleep in living room

        with TemporaryDirectory() as tmp:
            mem = CharacterMemory(Path(tmp) / "chars")
            mem.append(staged, {"run:10:0"})
            marisa_text = mem.current("marisa", "魔理沙", 2)
            self.assertIn("在场目睹玩家悠斗对灵梦进行了", marisa_text)
            self.assertIn("灵梦说：今天天气不错。", marisa_text)
            self.assertNotIn("魔理沙说：今天天气不错。", marisa_text)
            self.assertEqual(mem.current("sanae", "早苗", 2), "")

            # Regenerating/removing the reply removes it from both participant and witness cleanly.
            mem.remove_reply("run:10", {"reimu": "灵梦", "marisa": "魔理沙", "rival": "拓海"})
            self.assertEqual(mem.current("marisa", "魔理沙", 2), "")
            self.assertEqual(mem.current("reimu", "灵梦", 2), "")

    def test_group_chat_records_memory_for_all_awake_characters_in_room(self):
        rec = _record(
            action_id="chat_all",
            target="",
            logs=[{"source_log_id": "run:10:0", "text": "大家围在起居室聊了起来。"}],
        )
        event = interpret_hook(split_event(rec), CATALOG, replace_log=False)
        staged = stage(event, player_input="大家最近习惯这里了吗？", state=rec["state_after"])
        self.assertEqual(set(staged), {"reimu", "marisa", "rival"})

    def test_dynamic_trait_preset_and_hypno_status_inject_into_character_prompt(self):
        rec = _record(
            heroines={
                "reimu": {
                    "room": "living",
                    "self": {"asleep": False, "day_sleep": False},
                    "traits": {
                        "chastity": "loose",
                        "fickleness": "fickle",
                        "initiative": "aggressive",
                        "jealousy": "indifferent",
                        "libido": "insatiable",
                    },
                }
            },
            character_context={
                "reimu": {
                    "当前性格预设": "碧池",
                    "贞操观念": "和谁都能上床",
                    "积极性": "肉食",
                    "当前特殊状态": "催眠中（言听计从，无法违抗）",
                }
            },
        )
        event = interpret_hook(split_event(rec), CATALOG, replace_log=True)
        blocks = role_blocks(event, rec)
        self.assertIn("当前生效的原作机制性格指引", blocks["character"])
        self.assertIn("碧池", blocks["character"])
        self.assertIn("和谁都能上床", blocks["character"])
        self.assertIn("催眠中", blocks["character"])
        self.assertNotIn("一途专情", blocks["character"])
        self.assertNotIn("独占欲与嫉妒心强", blocks["character"])

    def test_knowledge_sighting_diff_creates_background_pov_event(self):
        before = _record()["state_before"]
        after = {
            **before,
            "heroines": {
                **before["heroines"],
                "reimu": {
                    **before["heroines"]["reimu"],
                    "knowledge": [
                        {"about": "sanae", "actor": "pc", "day": 2, "kind": "entered",
                         "place": "room_pc", "room": "living", "source": "seen"}
                    ],
                },
            },
        }
        rec = {**_record(), "state_before": before, "state_after": after}
        events = background_events(rec, {"pc": "悠斗", "reimu": "灵梦", "sanae": "早苗", "rival": "拓海"}, CATALOG)
        knowledge_events = [e for e in events if e["kind"] == "knowledge"]
        self.assertEqual(len(knowledge_events), 1)
        self.assertIn("亲眼看到悠斗与早苗一起进入了", knowledge_events[0]["per_actor"]["reimu"])


if __name__ == "__main__":
    unittest.main()
