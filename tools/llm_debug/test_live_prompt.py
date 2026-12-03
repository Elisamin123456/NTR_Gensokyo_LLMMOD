"""Verify the file-backed path used by the Debugger's Hook poll."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from .api_client import APIError, write_json
from .api_settings import SettingsBridge
from .app import Debugger, publish_turn
from .event_hook import EventHookReader
from .live_prompt import SavePromptScheduler, _seal_checkpoint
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
            self.assertEqual(preview["event"].splitlines(), [
                "当前事件：玩家对Ada进行交谈", "原作本轮语气/意图参考：Ada「原始正文。」",
            ])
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
            self.assertEqual(content["event"].splitlines(), [
                "当前事件：玩家对Ada进行交谈", "原作本轮语气/意图参考：Ada「原始正文。」",
            ])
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

    def test_windows_checkpoint_fallback_publishes_once_and_cleans_temporary_files(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "checkpoints" / "sealed.json"
            with patch("tools.llm_debug.live_prompt.os.link", side_effect=PermissionError(5, "拒绝访问")) as hardlink:
                _seal_checkpoint(path, {"long_term": "保存了约定"})
                _seal_checkpoint(path, {"long_term": "另一个版本"})
            self.assertEqual(hardlink.call_count, 2)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"long_term": "保存了约定"})
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_api_auto_retry_reads_current_setting_and_retains_failed_turn_context(self):
        with TemporaryDirectory() as root:
            scheduler = SavePromptScheduler(root, "game", catalog=CATALOG)
            record = next_record(1)
            record.update(player_input="继续上次的话", replace_requested=True)
            hook = EventHookReader(Path(root))
            api = Mock()
            write_json(scheduler.persona_store.path, {"auto_retry_on_error": True})
            api.reply.side_effect = [APIError("HTTP 503", 503), compact_json({
                "log_output": [{"dialogue": "接口恢复了", "action": ""}], "system_dispatch": {},
            })]
            turn = scheduler.capture(record, enabled=True, raw_input=record["player_input"], api_client=api)
            self.assertIsNotNone(turn.response)
            self.assertEqual(api.reply.call_count, 2)
            self.assertEqual(api.reply.call_args_list[0], api.reply.call_args_list[1])

            write_json(scheduler.persona_store.path, {"auto_retry_on_error": False})
            api.reply.reset_mock(side_effect=True)
            api.reply.side_effect = APIError("接口超时")
            failure = scheduler.regenerate(record, turn, {"event_id": "run:1", "attempt": 1}, api_client=api)
            api.reply.assert_called_once()
            self.assertEqual(failure.result["error"], "接口超时")
            self.assertEqual(scheduler.pending["run:1"]["玩家说"], record["player_input"])
            self.assertEqual(scheduler.pending["run:1"]["attempt"], 1)
            publish_turn(hook, record, failure, 1)
            published = json.loads((Path(root) / "log_reply-1-1.json").read_bytes())
            self.assertEqual((published["error"], published["lines"]), ("接口超时", {}))

            write_json(scheduler.persona_store.path, {"auto_retry_on_error": True})
            api.reply.reset_mock(side_effect=True)
            api.reply.side_effect = [APIError("第一次超时"), APIError("第二次超时")]
            second = scheduler.regenerate(record, failure, {"event_id": "run:1", "attempt": 2}, api_client=api)
            self.assertEqual(api.reply.call_count, 2)
            self.assertEqual(second.result["error"], "第二次超时")
            self.assertEqual(scheduler.pending["run:1"]["attempt"], 2)

            for attempt, error in ((3, TimeoutError()), (4, RuntimeError("未预期异常")), (5, "格式错误")):
                api.reply.side_effect = error if isinstance(error, Exception) else None
                api.reply.return_value = error
                previous = {"error": second.result["error"]}
                second = scheduler.regenerate(record, previous, {"event_id": "run:1", "attempt": attempt}, api_client=api)
                self.assertTrue(second.result["error"])
                self.assertEqual(json.loads(second.payload)["input"], record["player_input"])
                self.assertEqual(scheduler.pending["run:1"]["attempt"], attempt)
            restored = scheduler.regenerate(record, {"error": "格式错误"}, {"event_id": "run:1", "attempt": 6},
                                            api_client=sample_api_client())
            self.assertIsNotNone(restored.response)
            scheduler.acknowledge("run:1", ["run:1:0"], attempt=6)
            self.assertEqual(scheduler.history_events, ["run:1"])

    def test_custom_protocol_round_trips_rival_long_term_and_preserves_legacy_callers(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            hook = EventHookReader(root)
            scheduler = SavePromptScheduler(root, "game", catalog={})
            bridge = SettingsBridge(path=root / "settings.json")
            self.addCleanup(bridge.pool.shutdown)

            def request(token, operation, **fields):
                write_json(root / "api_settings_request.json",
                           {"operation": operation, "id": token, "actor": "rival", **fields})
                bridge.poll_game(hook, scheduler)
                return json.loads((root / f"api_settings_{token}.json").read_bytes())

            before = request("1", "custom_status")["custom"]
            self.assertEqual(before["long_term"], "")
            first = request("2", "custom_save", revision=before["revision"], long_term="记住了值班约定。",
                            memory="今天做了记录。", prefix="对手前缀", suffix="对手后缀")["custom"]
            self.assertIn("今天做了记录。", first["memory"])
            self.assertEqual(first["long_term"], "记住了值班约定。")
            self.assertNotIn("记住了值班约定。", first["memory"])
            legacy = request("3", "custom_save", revision=first["revision"], memory=first["memory"],
                             prefix="更新前缀", suffix=first["suffix"])["custom"]
            self.assertEqual(legacy["long_term"], "记住了值班约定。")
            self.assertIn("当前记忆已更新", request("4", "custom_save", revision=before["revision"],
                                               prefix="", suffix="")["message"])
            self.assertEqual(scheduler.memory_tiers("rival")["today"], "今天做了记录。")
            scheduler.save_memory_tiers("rival", "新长期记忆", "", "新流水")
            self.assertEqual(request("5", "custom_status")["custom"]["long_term"], "新长期记忆")
            self.assertEqual(scheduler.custom_prompt.sections()["rival"]["prefix"], "更新前缀")


class GodotHookTests(unittest.TestCase):
    def test_headless_authored_hooks_retry_failures_and_edit_rival_memory(self):
        source = Path(__file__).parent
        bundled = sorted(source.glob(".local/runtime/godot-*/*_console.exe"))
        executable = shutil.which("godot4") or shutil.which("godot") or (bundled[-1] if bundled else None)
        if executable is None:
            self.skipTest("Godot executable is unavailable")
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "project.godot").write_text('config_version=5\n[application]\nconfig/name="LLM Hook Test"\n',
                                               encoding="utf-8")
            for name in ("log_view_hook.gd", "api_settings_hook.gd"):
                shutil.copyfile(source / "runtime_support" / name, root / name)
            (root / "harness.gd").write_text(GODOT_HOOK_HARNESS, encoding="utf-8")
            result = subprocess.run([str(executable), "--headless", "--path", directory, "--script", "res://harness.gd",
                                     "--quit-after", "10",
                                     "--log-file", str(root / "godot.log")],
                                    cwd=root, capture_output=True, encoding="utf-8", errors="replace", timeout=30)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("LLM_HOOK_TEST_PASSED", output)
            self.assertNotIn("SCRIPT ERROR", output)


GODOT_HOOK_HARNESS = r"""
extends SceneTree

const LogHook = preload("res://log_view_hook.gd")
const SettingsHook = preload("res://api_settings_hook.gd")
var failed := false

class Status:
	extends RefCounted
	var day := 1

class Game:
	extends Node
	var log: Array = []
	var state := Status.new()

func check(condition: bool, label: String) -> void:
	if not condition:
		failed = true
		push_error(label)

func write(path: String, data: Dictionary) -> void:
	var file := FileAccess.open(path, FileAccess.WRITE)
	file.store_string(JSON.stringify(data))
	file.close()

func _initialize() -> void:
	_run.call_deferred()

func _run() -> void:
	var directory := ProjectSettings.globalize_path("res://")
	var game := Game.new()
	root.add_child(game)
	var hook = LogHook.new(game, directory)
	hook.regenerate_button = Button.new()
	hook.regenerate_button.pressed.connect(hook._retry_reply)
	hook._reply_error = Label.new()
	root.add_child(hook.regenerate_button)
	root.add_child(hook._reply_error)
	var observed := {}
	hook._regenerate = func(request): observed.merge(request, true)
	write(directory.path_join("log_mode.json"), {"enabled": true, "call_api": true})
	hook.tick(func(): pass)

	var event_id := "run:1"
	var pending := {"event_id": event_id, "sequence": 1, "day": 1, "attempt": 0, "sources": [],
		"rows": [], "anchor": {"original": "已滚出日志"}, "extras": hook._front,
		"extra": {"source_log_id": event_id + ":fallback"}}
	hook._latest_turn = pending
	hook._wait_for_reply(pending)
	write(directory.path_join("log_reply-1.json"), {"event_id": event_id, "lines": {}, "error": "HTTP 503"})
	var acks: Array = hook.tick(func(): pass)
	check(acks.size() == 1 and acks[0].sources.is_empty(), "failed acknowledgment")
	check(not hook._latest_turn.is_empty() and not hook.regenerate_button.disabled, "failed turn can retry")
	check(hook._reply_error.visible and hook._reply_error.text.contains("HTTP 503"), "error label")

	pending.anchor = null
	hook.regenerate_button.pressed.emit()
	check(hook.regenerate_button.disabled and observed.get("attempt") == 1, "retry emits next attempt")
	pending.deadline = 0
	acks = hook.tick(func(): pass)
	check(acks.size() == 1 and acks[0].attempt == 1 and not hook.regenerate_button.disabled, "timeout can retry")
	check(hook._reply_error.text.contains("超时"), "timeout label")

	hook.regenerate_button.pressed.emit()
	write(directory.path_join("log_reply-1-2.json"), {"event_id": event_id, "lines": []})
	hook.tick(func(): pass)
	check(not hook.regenerate_button.disabled and hook._reply_error.text.contains("格式无效"), "malformed reply can retry")
	hook.regenerate_button.pressed.emit()
	write(directory.path_join("log_reply-1-3.json"), {
		"event_id": event_id, "lines": {event_id + ":fallback": "恢复了"}
	})
	acks = hook.tick(func(): pass)
	check(acks.size() == 1 and acks[0].sources == [event_id + ":fallback"], "applied replacement")
	check(not hook.regenerate_button.disabled and not hook._reply_error.visible, "success can retry")
	hook.regenerate_button.pressed.emit()
	write(directory.path_join("log_reply-1-4.json"), {"event_id": event_id, "lines": {}})
	hook.tick(func(): pass)
	check(hook.regenerate_button.disabled and hook._latest_turn.is_empty(), "passthrough disables retry")
	hook._latest_turn = pending
	hook.close_day(1)
	check(not hook._can_retry(), "closed day disables retry")

	var settings = SettingsHook.new(directory)
	var page := VBoxContainer.new()
	root.add_child(page)
	settings._api_page = page
	settings._build_custom(page)
	settings._custom_tabs.current_tab = 5
	settings._custom_request("custom_status")
	check(settings._custom_tabs.get_tab_title(5) == "对手", "rival settings tab")
	var request_path := directory.path_join("api_settings_request.json")
	var request: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(request_path))
	check(request.actor == "rival" and request.operation == "custom_status", "rival status request")
	DirAccess.remove_absolute(request_path)
	write(directory.path_join("api_settings_%s.json" % request.id), {"custom": {
		"actor": "rival", "prefix": "", "suffix": "", "revision": "base", "memory": "流水", "long_term": "旧约定"
	}})
	settings.poll()
	var form: Dictionary = settings._forms.rival
	check(form.long_term.text == "旧约定" and form.memory.text == "流水", "long-term readback")
	check(not settings._forms.global.has("long_term"), "global tab has no memory field")
	form.long_term.text = "新约定"
	settings._custom_request("custom_save")
	request = JSON.parse_string(FileAccess.get_file_as_string(request_path))
	check(request.long_term == "新约定" and request.memory == "流水" and request.revision == "base", "long-term save")
	if not failed:
		print("LLM_HOOK_TEST_PASSED")
	quit(1 if failed else 0)
"""
