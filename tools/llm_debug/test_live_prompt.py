"""Verify the file-backed path used by the Debugger's Hook poll."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from .app import Debugger
from .event_hook import EventHookReader
from .live_prompt import SavePromptScheduler
from .prompt_interpreter import sample_response
from .prompt_scheduler import MODULE_ORDER, compact_json
from .test_prompt_pipeline import CATALOG, FEEDBACK, recorded_event


def next_record(sequence):
    source = deepcopy(recorded_event())
    source["sequence"] = sequence
    source["event_id"] = f"run:{sequence}"
    for index, line in enumerate(source["log_segments"]):
        line["source_log_id"] = f"run:{sequence}:{index}"
    source["state_before"]["ap"], source["state_after"]["ap"] = 6 - sequence, 5 - sequence
    return source


def sample_api_client():
    return Mock(reply=Mock(side_effect=lambda event, *_: compact_json(sample_response(event))))


class LivePromptTests(unittest.TestCase):
    def test_prompt_placeholders_are_empty_and_each_save_is_independent(self):
        with TemporaryDirectory() as root:
            a = SavePromptScheduler(root, "slot-1", catalog=CATALOG)
            b = SavePromptScheduler(root, "slot-2", catalog=CATALOG)
            self.assertEqual({p.name for p in a.blocks_dir.iterdir()}, {name + ".json" for name in MODULE_ORDER})
            for name in MODULE_ORDER:
                self.assertFalse(a.read_blocks()[name])
            first = a.capture(next_record(1), enabled=True, raw_input="A", api_client=sample_api_client())
            a.acknowledge("run:1", ["run:1:0"])
            saved_a = (a.session_dir / "latest_prompt.json").read_bytes()
            second = b.capture(next_record(2), enabled=True, raw_input="B", api_client=sample_api_client())
            self.assertEqual((a.session_dir / "latest_prompt.json").read_bytes(), saved_a)
            self.assertEqual(a.read_blocks()["memory"],
                             [{"玩家说": "A", "角色回复": [{"角色": "ada", "正文": "Ada「'对话内容'」角色动作"}]}])
            self.assertEqual(b.read_blocks()["memory"], [])
            self.assertEqual(b.read_blocks()["character"], "")
            self.assertEqual((a.read_blocks()["input"], b.read_blocks()["input"]), ("A", "B"))
            self.assertEqual((a.read_blocks()["state"]["at"]["ap"], b.read_blocks()["state"]["at"]["ap"]),
                             ([5, 4], [4, 3]))
            for scheduler, turn in ((a, first), (b, second)):
                payload = json.loads(turn.payload)
                self.assertEqual(list(payload), list(MODULE_ORDER))
                self.assertEqual(payload["memory"], "")
                self.assertNotIn("source_log_id", turn.payload)
                self.assertEqual((scheduler.session_dir / "latest_prompt.json").read_bytes(),
                                 turn.payload.encode("utf-8"))
                self.assertEqual(turn.payload.count("\n\n"), len(MODULE_ORDER) - 1)

    def test_hook_poll_processes_each_event_without_preview_and_mode_gates_mock(self):
        with TemporaryDirectory() as root:
            root = Path(root)
            scheduler = SavePromptScheduler(root, "slot-1", catalog=CATALOG, allow_mock=True)
            stream = root / "events.jsonl"
            first, second, third = (next_record(i) for i in range(1, 4))
            for record in (first, second, third):
                record["replace_requested"] = True
            first["player_input"] = "  input  "
            second["player_input"] = "second conversation"

            app = Debugger.__new__(Debugger)
            app.hook = EventHookReader(root)
            app.scheduler = scheduler
            app.channel = Mock()
            app.channel.process.poll.return_value = None
            app.ready, app.offset, app.records, app.turns = True, 0, [], []
            app.history = Mock()
            app.history.curselection.return_value = ()
            app.status, app.select_event, app.mod_enabled = Mock(), Mock(), Mock()
            app.mod_enabled.get.return_value = True
            stream.write_text("".join(compact_json(event) + "\n" for event in (first, second)), encoding="utf-8")

            app.read_session()
            self.assertEqual([turn.result["event_id"] for turn in app.turns], ["run:1", "run:2"])
            self.assertEqual(json.loads(app.turns[0].payload)["input"], "input")
            self.assertEqual(json.loads(app.turns[1].payload)["input"], "second conversation")
            for turn in app.turns:
                self.assertEqual(turn.response["log_output"], [{"dialogue": "对话内容", "action": "角色动作"}])
                self.assertEqual(turn.result["rendered_log"][0]["text"], "Ada「'对话内容'」角色动作")
                self.assertEqual(turn.result["rendered_log"][1]["text"], FEEDBACK)
            reply = json.loads((root / "log_reply-2.json").read_bytes())
            self.assertEqual(reply["event_id"], "run:2")
            self.assertEqual(reply["lines"], {})
            scheduler.acknowledge("run:2", ["run:2:0"])
            self.assertEqual(scheduler.history, [])

            app.mod_enabled.get.return_value = False
            with stream.open("a", encoding="utf-8") as output:
                output.write(compact_json(third) + "\n")
            app.read_session()
            self.assertEqual(len(app.turns), 3)
            self.assertIsNone(app.turns[-1].response)
            self.assertEqual(app.turns[-1].result["rendered_log"], third["log_segments"])
            preview = json.loads(app.turns[-1].payload)
            self.assertEqual(preview["output_format"], "保持原作输出。")
            self.assertEqual(preview["event"], "当前事件：玩家对Ada进行交谈")
            self.assertEqual(preview["input"], "")
            self.assertEqual(json.loads((root / "log_reply-3.json").read_bytes())["lines"], {})
            self.assertEqual(scheduler.read_blocks()["event"]["event_id"], "run:3")
            self.assertEqual(scheduler.read_blocks()["state"]["at"]["ap"], [3, 2])
            self.assertEqual(scheduler.read_blocks()["output_format"]["event_id"], "run:3")
            self.assertEqual(first["log_segments"][1]["text"], FEEDBACK)
            app.history.curselection.return_value = (2,)
            app.prompt_title, app.prompt_box, app.event_box, app.stats_box = (Mock() for _ in range(4))
            app.response_box, app.decoded_box = Mock(), Mock()
            Debugger.select_event(app)
            app.prompt_box.insert.assert_called_once_with("1.0", app.turns[-1].payload)
            self.assertIn("本事件无回复", app.prompt_title.set.call_args.args[0])

    def test_narration_with_input_and_blank_input_have_distinct_prompts(self):
        with TemporaryDirectory() as root:
            calls = []

            def model(payload):
                calls.append(json.loads(payload))
                row = {"action": "角色动作"}
                if "的对话」" in calls[-1]["output_format"]:
                    row["dialogue"] = "对话内容"
                return compact_json({"log_output": [row], "system_dispatch": {}})

            scheduler = SavePromptScheduler(root, "game", catalog=CATALOG, model=model)
            mix = next_record(1)
            mix["event"]["id"] = "mix"
            mix["log_segments"][0]["text"] = "你没有可以掺进去的药。"
            turn = scheduler.capture(mix, enabled=True, raw_input="asd")
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]["input"], "asd")
            self.assertEqual(calls[0]["event"], "当前事件：玩家对Ada进行混入药物")
            self.assertTrue(calls[0]["output_format"].endswith("\n请你以:'Ada「你对玩家的对话」你的动作'的格式进行输出"))
            self.assertEqual(turn.result["rendered_log"][0]["text"], "Ada「'对话内容'」角色动作")
            self.assertEqual(turn.result["rendered_log"][1]["text"], FEEDBACK)
            self.assertEqual(scheduler.read_blocks()["state"]["at"]["ap"], [5, 4])
            for enabled, input_text in ((True, " "), (False, "本轮关闭 Mod")):
                with self.subTest(enabled=enabled):
                    passthrough = scheduler.capture(mix, enabled=enabled, raw_input=input_text)
                    self.assertIsNone(passthrough.response)
                    self.assertEqual(len(calls), 1)
                    preview = json.loads(passthrough.payload)
                    self.assertEqual(preview["event"], calls[0]["event"])
                    self.assertEqual(preview["input"], input_text.strip())
                    self.assertEqual(preview["output_format"], "保持原作输出。")
                    self.assertEqual(passthrough.result["rendered_log"], mix["log_segments"])
                    latest = (scheduler.session_dir / "latest_prompt.json").read_text(encoding="utf-8")
                    self.assertEqual(latest, passthrough.payload)
            sent = scheduler.capture(next_record(2), enabled=True, raw_input="你好")
            self.assertEqual(len(calls), 2)
            content = calls[1]
            self.assertEqual(content["input"], "你好")
            self.assertEqual(content["event"], "当前事件：玩家对Ada进行交谈")
            self.assertIn("Ada的心情值：43", content["state"].splitlines())
            for noise in ("source_log_id", "event_id", "request_id", "rng", "AP"):
                self.assertNotIn(noise, sent.payload)

    def test_input_on_a_silent_event_gets_one_display_only_slot(self):
        with TemporaryDirectory() as root:
            scheduler = SavePromptScheduler(root, "game", catalog=CATALOG, allow_mock=True)
            record = next_record(1)
            record["log_segments"] = []
            record["event"] = {"kind": "next", "id": "", "entity_id": ""}
            record["action_parameters"] = {}
            record["cues"] = []
            turn = scheduler.capture(record, enabled=True, raw_input="继续")
            prompt = json.loads(turn.payload)
            self.assertEqual(prompt["output_format"], "请你以:'「你对玩家的对话」你的动作'的格式进行输出")
            self.assertEqual(prompt["event"], "当前事件：玩家进行推进时间")
            self.assertEqual(turn.result["rendered_log"],
                             [{"source_log_id": "run:1:fallback", "text": "「'对话内容'」角色动作"}])
            self.assertEqual(record["log_segments"], [])

    def test_checkpoint_is_immutable_and_only_confirmed_conversations_survive(self):
        with TemporaryDirectory() as root:
            first = "a" * 64
            second = "b" * 64
            a = SavePromptScheduler(root, "game", catalog=CATALOG)
            a.capture(next_record(1), enabled=True, raw_input="保存的 A", api_client=sample_api_client())
            a.acknowledge("run:1", ["run:1:0"])
            a.checkpoint(first)
            a.capture(next_record(2), enabled=True, raw_input="没有展示的 B", api_client=sample_api_client())
            a.checkpoint(second)
            a.acknowledge("run:2", ["run:2:0"])
            a.checkpoint(first)
            self.assertEqual(a.read_blocks()["input"], "没有展示的 B")
            a.restore(first, {"ap": 4})
            self.assertEqual(a.read_blocks()["input"], "")
            b = SavePromptScheduler(root, "game", catalog=CATALOG)
            self.assertEqual(b.read_blocks()["memory"], [])
            b.restore(first, {"ap": 4})
            self.assertEqual([row["玩家说"] for row in b.history], ["保存的 A"])
            self.assertEqual(b.read_blocks()["event"]["event_id"], "run:1")
            self.assertEqual(b.read_blocks()["state"]["at"]["ap"], [5, 4])
            b.restore(second, {"ap": 3})
            self.assertEqual([row["玩家说"] for row in b.history], ["保存的 A"])
            b.restore("c" * 64, {"ap": 2})
            self.assertEqual(b.read_blocks()["event"], {})
            self.assertEqual(b.read_blocks()["state"]["at"]["ap"], 2)
            self.assertEqual(b.history, [])
            self.assertTrue(b._checkpoint_path(first).exists())
            self.assertTrue(b._checkpoint_path(second).exists())

    def test_native_checkpoint_recovered_if_process_exits_before_polling_it(self):
        with TemporaryDirectory() as root:
            root = Path(root)
            key = "d" * 64
            stream = root / "events.jsonl"
            first, tail = next_record(1), next_record(2)
            first["player_input"], tail["player_input"] = "保存前", "没保存"
            a = SavePromptScheduler(root, "game", catalog=CATALOG)
            a.bind(EventHookReader(root))
            for record in (first, tail):
                a.capture(record, enabled=True, raw_input=record["player_input"], api_client=sample_api_client())
            marks = [first, {"record_type": "reply_applied", "event_id": "run:1", "sources": ["run:1:0"]},
                     {"record_type": "checkpoint", "key": key},
                     tail, {"record_type": "reply_applied", "event_id": "run:2", "sources": ["run:2:0"]}]
            stream.write_text("".join(compact_json(mark) + "\n" for mark in marks), encoding="utf-8")
            self.assertFalse(a._checkpoint_path(key).exists())
            b = SavePromptScheduler(root, "game", catalog=CATALOG, model=Mock(side_effect=AssertionError("no replay calls")))
            b.restore(key, {"ap": 4})
            self.assertEqual([row["玩家说"] for row in b.history], ["保存前"])
            self.assertEqual(b.read_blocks()["event"]["event_id"], "run:1")
            self.assertTrue(b._checkpoint_path(key).exists())
