"""Authored role templates and character journal boundaries."""
import tempfile
import unittest
import json
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

from .character_memory import CharacterMemory, stage
from .event_hook import EventHookReader, split_event
from .live_prompt import SavePromptScheduler
from .prompt_interpreter import interpret_hook, sample_response
from .prompt_scheduler import compact_json
from .role_context import role_blocks
from .test_prompt_pipeline import recorded_event


def observed(actor, name, *, day=1):
    record = recorded_event()
    record["event"]["entity_id"] = actor
    record["action_parameters"]["target"] = actor
    record["log_segments"][0]["text"] = f"{name}「原作对白」"
    record["state_after"]["day"] = day
    record["state_after"]["rival"] = {"name": name} if actor == "rival" else {}
    catalog = {actor: {"aliases": (name,), "profile": {"name": name}}}
    return record, interpret_hook(split_event(record), catalog, replace_log=True)


class RoleMemoryTests(unittest.TestCase):
    def test_heroine_and_rival_have_their_authored_templates_and_native_fields(self):
        for actor in ("reimu", "marisa", "sanae", "sakuya"):
            with self.subTest(actor=actor):
                record, event = observed(actor, "测试角色")
                record["character_context"] = {actor: {"好感度": "不太在意", "修罗场反应": "发怒"}}
                blocks = role_blocks(event, record)
                self.assertIn("请你扮演测试角色进行对话。", blocks["system"])
                self.assertIn("你无法使用灵力和魔法", blocks["system"])
                self.assertTrue(blocks["character"].startswith("请你扮演以下角色：测试角色\n"))
                self.assertIn("好感度：不太在意\n修罗场反应：发怒", blocks["character"])
        record, event = observed("rival", "对手姓名")
        record["character_context"] = {"rival": {"目标": "博丽灵梦", "所托之事": "无"}}
        blocks = role_blocks(event, record)
        self.assertIn("请你扮演对手姓名进行对话。", blocks["system"])
        self.assertIn("四位幻想乡的女人和一位陌生男人", blocks["system"])
        self.assertEqual(blocks["character"], "目标：博丽灵梦\n所托之事：无")

    def test_prompt_uses_that_day_and_summaries_while_archive_keeps_originals(self):
        with tempfile.TemporaryDirectory() as root:
            journal = CharacterMemory(Path(root) / "memory")
            for day in (1, 2, 3):
                _, event = observed("sakuya", "咲夜", day=day)
                staged = stage(event, f"第{day}轮", sample_response(event))
                journal.append(staged, ["run:1:0"])
            _, reimu = observed("reimu", "灵梦")
            journal.append(stage(reimu, "只对灵梦说", sample_response(reimu)), ["run:1:0"])
            self.assertEqual(set(journal.snapshot()), {"sakuya", "reimu"})
            text = journal.prompt(event)
            self.assertIn("第3轮", text)
            self.assertNotIn("第1轮", text)
            self.assertNotIn("只对灵梦说", text)
            self.assertEqual(journal.due(2, set()), {1: ["reimu", "sakuya"], 2: ["sakuya"]})
            summarize = Mock(return_value={"sakuya": "我和玩家聊过。", "reimu": "我听到了玩家的话。"})
            journal.summarize_day(1, ("sakuya", "reimu"), {"sakuya": "咲夜", "reimu": "灵梦"}, summarize)
            day, notes, instruction = summarize.call_args.args
            self.assertEqual(day, 1)
            self.assertIn("第1轮", notes["sakuya"])
            self.assertNotIn("第2轮", notes["sakuya"])
            self.assertIn("第一人称", instruction)
            after = journal.prompt(event)
            self.assertIn("第1天：\n我和玩家聊过。", after)
            self.assertIn("第3轮", after)
            self.assertNotIn("第1轮", after)
            self.assertIn("第1轮", (journal.directory / "sakuya.md").read_text(encoding="utf-8"))
            self.assertEqual(journal.due(2, set()), {2: ["sakuya"]})

    def test_known_passthrough_memory_day_summary_and_custom_edits(self):
        with tempfile.TemporaryDirectory() as root:
            record, _ = observed("sakuya", "咲夜")
            catalog = {"sakuya": {"aliases": ["咲夜"], "profile": {"name": "咲夜"}}}
            scheduler = SavePromptScheduler(root, "game", catalog=catalog)
            record["event"]["kind"] = "notice"
            record["log_segments"] += [{"source_log_id": "run:1:2", "text": "咲夜把杯子放回桌上。"},
                                       {"source_log_id": "run:1:3", "text": "屋外有一个身份不明的人。"}]
            original = scheduler.capture(record)
            self.assertIsNone(original.response)
            view = scheduler.custom_values("sakuya")
            self.assertIn("原作对白", view["memory"])
            self.assertIn("把杯子放回桌上", view["memory"])
            self.assertNotIn("身份不明", view["memory"])
            settings = {"actor": "global", "prefix": "全局前", "suffix": "全局后"}
            scheduler.save_custom(settings)
            scheduler.save_custom({**view, "memory": view["memory"] + "\n\n手动备注", "prefix": "角色前", "suffix": "角色后"})
            scheduler.checkpoint("1" * 64)
            next_day = deepcopy(record)
            next_day["state_after"]["day"] = 2
            next_day["event"] = {"kind": "next", "id": "early", "entity_id": ""}
            next_day["log_segments"] = []
            api = Mock()
            api.summarize_day.return_value = {"sakuya": "我放好了杯子。"}
            self.assertTrue(scheduler.summary_due(next_day))
            self.assertIsNone(scheduler.capture(next_day, api_client=api).response)
            api.summarize_day.assert_called_once()
            self.assertIn("手动备注", api.summarize_day.call_args.args[1]["sakuya"])
            api.reply.assert_not_called()
            scheduler.capture(next_day, api_client=api)
            api.summarize_day.assert_called_once()
            talk, _ = observed("sakuya", "咲夜", day=2)
            prompt = json.loads(scheduler.capture(talk, enabled=True, raw_input="今天好").payload)
            self.assertIn("我放好了杯子", prompt["memory"])
            self.assertNotIn("原作对白", prompt["memory"])
            self.assertEqual(prompt["pre_input"], "全局前\n\n角色前")
            self.assertEqual(prompt["post_input"], "角色后\n\n全局后")
            scheduler.restore("1" * 64, {"day": 1})
            self.assertIn("手动备注", scheduler.custom_values("sakuya")["memory"])

    def test_regeneration_removes_only_the_selected_reply_and_recovers_at_save_boundary(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            catalog = {"sakuya": {"aliases": ["咲夜"], "profile": {"name": "咲夜"}}}
            scheduler = SavePromptScheduler(root, "game", catalog=catalog)
            scheduler.bind(EventHookReader(root))
            name = "sakuya"
            timeline = []
            for index, reply in enumerate(("保留我", "被替换的那条"), 1):
                record, _ = observed(name, "咲夜")
                record.update(event_id=f"run:{index}", sequence=index, player_input="同样的输入", replace_requested=True)
                for row_index, row in enumerate(record["log_segments"]):
                    row["source_log_id"] = f"run:{index}:{row_index}"
                api = Mock(reply=Mock(return_value=compact_json(
                    {"log_output": [{"dialogue": reply, "action": "点头"}], "system_dispatch": {}})))
                turn = scheduler.capture(record, enabled=True, raw_input=record["player_input"], api_client=api)
                ack = {"record_type": "reply_applied", "event_id": record["event_id"], "sources": [f"run:{index}:0"]}
                scheduler.control(ack)
                timeline.extend((record, ack))

            def model(_event, payload, _recent):
                memory = scheduler.custom_values(name)["memory"]
                self.assertNotIn("被替换的那条", memory)
                self.assertIn("保留我", memory)
                self.assertEqual(payload, turn.payload)
                return compact_json({"log_output": [{"dialogue": "替代文本", "action": "抬头"}], "system_dispatch": {}})

            request = {"record_type": "regenerate", "event_id": "run:2", "sequence": 2, "attempt": 1,
                       "sources": ["run:2:0"]}
            scheduler.regenerate(record, turn, request, api_client=Mock(reply=model))
            scheduler.control(ack)
            self.assertEqual(scheduler.history_events, ["run:1"])
            ack = {**ack, "attempt": 1}
            scheduler.control(ack)
            timeline.extend((request, ack))
            self.assertEqual(scheduler.history_events, ["run:1", "run:2"])
            self.assertIn("替代文本", scheduler.custom_values(name)["memory"])
            self.assertNotIn("被替换的那条", scheduler.custom_values(name)["memory"])
            archive = (scheduler.character_memory.directory / "sakuya.md").read_text(encoding="utf-8")
            self.assertNotIn("被替换的那条", archive)

            key = "2" * 64
            timeline.append({"record_type": "checkpoint", "key": key})
            (root / "events.jsonl").write_text("".join(compact_json(row) + "\n" for row in timeline), encoding="utf-8")
            restored = SavePromptScheduler(root, "game", catalog=catalog)
            restored.restore(key, {"day": 1})
            self.assertEqual(restored.history, scheduler.history)
            self.assertEqual(restored.custom_values(name)["memory"], scheduler.custom_values(name)["memory"])
