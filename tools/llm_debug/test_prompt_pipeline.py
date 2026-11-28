"""Check the requested wire format and the dialogue-and-action log template."""
import json
import unittest

from .event_hook import split_event
from .model_prompt import build_model_prompt
from .prompt_interpreter import interpret_hook, interpret_response, sample_response
from .prompt_scheduler import MODULE_ORDER, compact_json, hook_blocks


SPEECH = "[color=#07aa99]Ada[/color]「原始正文。」"
FEEDBACK = "（Ada　好感：微增）"
CATALOG = {"ada": {"aliases": ["Ada"], "profile": {"name": "Ada"}}}


def recorded_event(kind="command"):
    return {
        "event_id": "run:1", "sequence": 1,
        "event": {"kind": kind, "id": "talk", "entity_id": "ada"},
        "action_parameters": {"target": "ada", "command": {"id": "talk", "effect": {"mood": 99}}},
        "cues": [{"kind": "param", "arg": "mood_up", "who": "ada"}],
        "log_segments": [{"source_log_id": "run:1:0", "text": SPEECH},
                         {"source_log_id": "run:1:1", "text": FEEDBACK}],
        "state_before": {"day": 1, "slot": "early", "ap": 5, "pc": {"room": "hall"},
                         "heroines": {"ada": {"pc": {"mood": 40, "relation": "friend"}}}},
        "state_after": {
            "day": 1, "slot": "early", "ap": 4, "pc": {"room": "hall"}, "rng_seed": "private",
            "heroines": {"ada": {"pc": {"mood": 43, "affection_carry": 90, "relation": "friend"}},
                         "other": {"pc": {"mood": 55}}},
        },
    }


class PromptPipelineTests(unittest.TestCase):
    def test_prompt_has_ordered_blocks_with_blank_lines(self):
        record = recorded_event()
        record["state_after"]["pc"]["name"] = "悠斗"
        event = interpret_hook(split_event(record), CATALOG, replace_log=True)
        wire = build_model_prompt(event, hook_blocks(event, "  接着说  "))
        prompt = json.loads(wire)
        self.assertEqual(tuple(prompt), MODULE_ORDER)
        self.assertEqual(wire.count("\n\n"), len(MODULE_ORDER) - 1)
        self.assertEqual([prompt[key] for key in ("system", "character", "memory", "injected_prompt_mod")],
                         ["", "", "", ""])
        self.assertEqual(prompt["event"], "当前事件：悠斗对Ada进行交谈")
        self.assertEqual(prompt["input"], "接着说")
        self.assertIn("Ada的心情值：43", prompt["state"].splitlines())
        self.assertTrue(all("：" in line for line in prompt["state"].splitlines()))
        self.assertEqual(prompt["output_format"],
                         "你因为悠斗的交谈，对他增加了心情3点。\n请你以:'Ada「你对悠斗的对话」你的动作'的格式进行输出")
        for private in ("source_log_id", "event_id", "rng_seed", "affection_carry", "effect",
                        "log_output", "system_dispatch", "原始正文。"):
            self.assertNotIn(private, wire)

    def test_dialogue_replaces_original_body_and_keeps_separate_feedback(self):
        record = recorded_event()
        event = interpret_hook(split_event(record), CATALOG, replace_log=True)
        response = sample_response(event)
        self.assertEqual(response, {
            "log_output": [{"dialogue": "对话内容", "action": "角色动作"}],
            "system_dispatch": {},
        })
        result = interpret_response(event, compact_json(response))
        self.assertEqual(result["rendered_log"], [
            {"source_log_id": "run:1:0", "text": "Ada「'对话内容'」角色动作"},
            record["log_segments"][1],
        ])

    def test_narration_uses_dialogue_and_action_with_the_original_target_name(self):
        record = recorded_event()
        record["event"]["id"] = "mix"
        record["log_segments"][0]["text"] = "没有回话。"
        event = interpret_hook(split_event(record), CATALOG, replace_log=True)
        response = sample_response(event)
        self.assertEqual(response["log_output"], [{"dialogue": "对话内容", "action": "角色动作"}])
        self.assertEqual(interpret_response(event, compact_json(response))["rendered_log"][0]["text"],
                         "Ada「'对话内容'」角色动作")

    def test_two_speakers_in_one_message_keep_their_order(self):
        record = recorded_event()
        record["log_segments"][0]["text"] = "Ada「第一句」Bo「第二句」"
        event = interpret_hook(split_event(record), {**CATALOG, "bo": {"aliases": ["Bo"]}}, replace_log=True)
        prompt = json.loads(build_model_prompt(event, hook_blocks(event, "你好")))
        self.assertEqual(prompt["output_format"],
                         "Ada：你因为玩家的交谈，对他增加了心情3点。\n"
                         "请你以:'Ada「你对玩家的对话」你的动作\nBo「你对玩家的对话」你的动作'的格式进行输出")
        response = sample_response(event)
        response["log_output"] = [{"dialogue": "甲", "action": "起身"}, {"dialogue": "乙", "action": "点头"}]
        result = interpret_response(event, compact_json(response))
        self.assertEqual(result["rendered_log"][0]["text"], "Ada「'甲'」起身\nBo「'乙'」点头")
        self.assertEqual(result["rendered_log"][1]["text"], FEEDBACK)

    def test_attitude_uses_native_reaction_and_settled_changes_for_the_speaker(self):
        record = recorded_event()
        before = record["state_before"]["heroines"]["ada"]
        after = record["state_after"]["heroines"]["ada"]
        before["pc"].update(affection=20, affection_carry=819)
        after["pc"].update(affection=21, affection_carry=638)
        before["self"] = {"lust": 5, "loneliness": 10}
        after["self"] = {"lust": 8, "loneliness": 4}
        record["original_reactions"] = {"ada": "smile", "other": "angry"}
        record["emitted_cues"] = [{"kind": "reaction", "arg": "smile", "who": "ada"}]
        event = interpret_hook(split_event(record), CATALOG, replace_log=True)
        text = hook_blocks(event, "你好")["output_format"]["text"]
        self.assertEqual(text.splitlines()[:3], [
            "你对这次交谈的反应是微笑。",
            "你因为玩家的交谈，对他增加了好感度0.819点、性欲3点、心情3点。",
            "你因为玩家的交谈，对他减少了寂寞6点。",
        ])
        self.assertNotIn("愤怒", text)

    def test_talk_without_native_dialogue_uses_dialogue_only_for_active_input(self):
        record = recorded_event()
        record["log_segments"][0]["text"] = "在大家面前和Ada聊了几句。"
        for action in ("talk", "g_talk", "talk_all"):
            record["event"]["id"] = action
            for room in ("dining", "living"):
                with self.subTest(action=action, room=room):
                    record["state_before"]["pc"]["room"] = room
                    record["state_after"]["pc"]["room"] = room
                    event = interpret_hook(split_event(record), CATALOG, replace_log=True)
                    response = sample_response(event)
                    row = response["log_output"][0]
                    self.assertIn("dialogue", row)
                    text = hook_blocks(event, "你好")["output_format"]["text"]
                    self.assertIn("「你对玩家的对话」", text)
                    rendered = interpret_response(event, compact_json(response))["rendered_log"]
                    expected = "Ada「'对话内容'」角色动作"
                    self.assertEqual(rendered[0]["text"], expected)
                    self.assertEqual(rendered[1]["text"], FEEDBACK)
        record["state_before"]["pc"]["room"] = "dining"
        record["state_after"]["pc"]["room"] = "dining"
        original = interpret_hook(split_event(record), CATALOG)
        self.assertEqual(hook_blocks(original)["output_format"]["text"], "保持原作输出。")

    def test_response_requires_the_event_fields_and_number_of_lines(self):
        event = interpret_hook(split_event(recorded_event()), CATALOG, replace_log=True)
        for rows in ([], [{"action": "角色动作"}], [{"dialogue": "正文", "action": 1}],
                     [{"dialogue": "正文", "action": "[color=red]动作[/color]"}]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                interpret_response(event, compact_json({"log_output": rows, "system_dispatch": {}}))
