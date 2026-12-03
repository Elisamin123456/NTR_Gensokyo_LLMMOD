"""Verify the file-backed path used by the Debugger's Hook poll."""
from concurrent.futures import Future, ThreadPoolExecutor
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from .api_client import APIClient, APIError, APISettings, write_json
from .api_settings import SettingsBridge
from .app import Debugger, publish_turn
from .debug_workspace import DebugWorkspace
from .event_hook import EventHookReader
from .live_prompt import SavePromptScheduler, _seal_checkpoint
from .persona_store import DEFAULT_CONFIG, PRESET_OVERRIDES, infer_trait_preset
from .prompt_interpreter import sample_response
from .prompt_scheduler import MODULE_ORDER, compact_json
from .test_prompt_pipeline import CATALOG, FEEDBACK, recorded_event
from .test_pov_and_traits import CATALOG as HERO_CATALOG, _record as heroine_record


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


class CustomSyncTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.root = Path(directory)
        self.hook = EventHookReader(self.root)
        self.scheduler = SavePromptScheduler(self.root, "game", catalog=HERO_CATALOG)
        self.scheduler.bind(self.hook)
        self.bridge = SettingsBridge(self.root / "settings.json")
        self.addCleanup(self.bridge.pool.shutdown)
        self.token = 0

    def request(self, operation, actor, **fields):
        self.token += 1
        token = str(self.token)
        write_json(self.root / "api_settings_request.json",
                   {"operation": operation, "id": token, "actor": actor, **fields})
        changed = self.bridge.poll_game(self.hook, self.scheduler)
        reply = self.root / f"api_settings_{token}.json"
        return changed, json.loads(reply.read_bytes()) if reply.is_file() else None

    def workspace(self):
        workspace = DebugWorkspace.__new__(DebugWorkspace)
        workspace._get_scheduler = lambda: self.scheduler
        for attr in ("active_preset_label", "archetype_entry", "bio_box", "style_box", "rel_box", "cap_box",
                     "rival_preset_frame", "ai_rival_btn", "status_var", "refresh_memory_tab", "_load_system_tab"):
            setattr(workspace, attr, Mock())
        workspace.char_actor = Mock()
        workspace.char_actor.get.return_value = "reimu"
        workspace.character_wrappers = {key: Mock() for key in ("prefix", "suffix")}
        return workspace

    def test_title_restart_refresh_and_model_prompt_use_live_preset(self):
        devoted = {"chastity": "cautious", "fickleness": "devoted", "jealousy": "possessive"}
        easy = {"chastity": "moody", "fickleness": "easy", "loneliness": "needy"}
        loose = {"chastity": "loose", "initiative": "aggressive", "fickleness": "easy", "loneliness": "needy"}
        self.assertEqual(infer_trait_preset({"chastity": "loose", "libido": "high"}), "")
        self.assertEqual(infer_trait_preset({"chastity": "loose", "libido": "insatiable"}), "碧池")
        self.assertEqual(infer_trait_preset({"chastity": "loose", "jealousy": "indifferent"}), "碧池")
        self.assertEqual(infer_trait_preset({"chastity": "any", "initiative": "aggressive"}), "")
        self.assertEqual(infer_trait_preset({"chastity": "moody", "fickleness": "flighty", "loneliness": "lonely"}), "")

        workspace = self.workspace()
        for traits, label in ((devoted, "专一"), (easy, "容易随波逐流"), (loose, "碧池")):
            with self.subTest(preset=label):
                record = heroine_record(heroines={"reimu": {"traits": traits}},
                                        character_context={"reimu": {"当前性格预设": "专一", "性格类型": "一途专情"}})
                state = record["state_after"]
                write_json(self.root / "latest_state.json", {"session_id": "run", "state": state})
                # The refresh can see the new game before the timeline restore is consumed.
                workspace.refresh_all()
                workspace.active_preset_label.set.assert_called_with(f"当前局内预设：{label}")
                guide = PRESET_OVERRIDES[label]["relationship_guide"]
                workspace.archetype_entry.insert.assert_called_with(0, PRESET_OVERRIDES[label]["archetype"])
                workspace.rel_box.insert.assert_called_with("1.0", guide)
                self.scheduler.control({"record_type": "restore", "key": "", "state": state})
                _, reply = self.request("custom_status", "reimu")
                custom = reply["custom"]
                self.assertEqual((custom["active_preset"], custom["relationship_guide"]), (label, guide))
                workspace.style_box.insert.assert_called_with("1.0", custom["speech_style"])
                client = sample_api_client()
                self.scheduler.capture(record, enabled=True, raw_input="你好", api_client=client)
                prompt = json.loads(client.reply.call_args.args[1])["character"]
                for key in ("archetype", "speech_style", "relationship_guide"):
                    self.assertIn(custom[key], prompt)
                self.assertNotIn("一途专情", prompt)
                self.assertNotIn("独占欲与嫉妒心强", prompt)

        _, reply = self.request("custom_save", "reimu", bio="自订生平", speech_style="自订口吻",
                                prefix="自订前置词", memory_revisions=custom["memory_revisions"])
        self.assertEqual(reply["custom"]["bio"], "自订生平")
        self.assertTrue(self.scheduler.persona_store.load()["custom_overrides"]["reimu"])
        checkpoint = "a" * 64
        self.scheduler.checkpoint(checkpoint)
        next_game = heroine_record(heroines={"reimu": {"traits": devoted}})
        self.scheduler.restore(checkpoint, next_game["state_after"])
        self.assertEqual(self.scheduler.effective_character("reimu")["speech_style"], "自订口吻")
        self.assertIn("自订口吻", json.loads(self.scheduler.capture(next_game).payload)["character"])
        changed, reply = self.request("custom_reset", "reimu")
        self.assertTrue(changed)
        self.assertEqual((reply["custom"]["active_preset"], reply["custom"]["prefix"]), ("碧池", ""))
        self.assertEqual(reply["custom"]["archetype"], PRESET_OVERRIDES["碧池"]["archetype"])
        self.assertNotIn("reimu", self.scheduler.persona_store.load()["custom_overrides"])

    def test_legacy_manual_persona_survives_preset_until_reset(self):
        write_json(self.scheduler.persona_store.path, {"characters": {"marisa": {"bio": "旧版手写设定"}}})
        self.assertEqual(self.scheduler.persona_store.effective_character("marisa", "碧池")["bio"], "旧版手写设定")
        self.scheduler.persona_store.reset(section="character", actor="marisa")
        persona = self.scheduler.persona_store.effective_character("marisa", "碧池")
        self.assertIn("魔法之森", persona["bio"])
        self.assertNotIn("专一认真", persona["bio"])

    def test_game_and_debugger_share_all_fields_and_keep_other_memory_layers(self):
        scheduler = self.scheduler
        scheduler.restore("", {"day": 3})
        prompts = {key: f"新 {key}" for key in DEFAULT_CONFIG["system_prompts"]}
        global_fields = {"prefix": "全局前", "suffix": "全局后", "background_api_mode": "template_only",
                         "auto_retry_on_error": True, "system_prompts": prompts}
        changed, reply = self.request("custom_save", "global", **global_fields)
        self.assertTrue(changed)
        self.assertEqual(reply["custom"], {"actor": "global", **global_fields})
        self.assertEqual(scheduler.persona_store.load()["system_prompts"], prompts)

        def editor(value):
            widget = Mock()
            widget.get.return_value = value
            return widget

        workspace = self.workspace()
        workspace.refresh_all()
        workspace.archetype_entry = editor("新性格")
        workspace.bio_box = editor("新背景")
        workspace.style_box = editor("新口吻")
        workspace.rel_box = editor("新关系")
        workspace.cap_box = editor("新规则")
        workspace.character_wrappers = {"prefix": editor("角色前"), "suffix": editor("角色后")}
        workspace.save_character_form()
        _, reply = self.request("custom_status", "reimu")
        reimu = reply["custom"]
        self.assertEqual([reimu[key] for key in ("prefix", "suffix", "archetype", "bio", "speech_style",
                                                "relationship_guide", "capabilities")],
                         ["角色前", "角色后", "新性格", "新背景", "新口吻", "新关系", "新规则"])
        app = Debugger.__new__(Debugger)
        app.hook, app.scheduler, app.api, app.debug_workspace = self.hook, scheduler, self.bridge, workspace
        app.ready, app.offset = True, 0
        app.records = []
        app.channel, app.status, app.call_api, app.mod_enabled = (Mock() for _ in range(4))
        app.channel.process.poll.return_value = None
        write_json(self.root / "api_settings_request.json", {
            "id": "900", "operation": "custom_save", "actor": "reimu", "speech_style": "游戏内修改",
            "memory_revisions": reimu["memory_revisions"],
        })
        app.read_session()
        self.assertEqual(json.loads((self.root / "api_settings_900.json").read_bytes())["message"], "已保存")
        workspace.style_box.insert.assert_called_with("1.0", "游戏内修改")
        record = heroine_record()
        record["state_after"]["day"] = 3
        prompt = json.loads(scheduler.capture(record).payload)
        self.assertIn("游戏内修改", prompt["character"])
        self.assertIn("新 heroine", prompt["system"])
        self.assertEqual(prompt["pre_input"], "全局前\n\n角色前")
        self.assertEqual(prompt["post_input"], "角色后\n\n全局后")

        branches = {key: f"新{key}" for key in DEFAULT_CONFIG["characters"]["rival"]["personality_presets"]}
        rival = scheduler.custom_values("rival")
        changed, reply = self.request("custom_save", "rival", personality_presets=branches, long_term="约定",
                                      summaries="第1天：\n旧事", today="新流水", memory_revisions=rival["memory_revisions"])
        self.assertTrue(changed)
        self.assertEqual(reply["custom"]["personality_presets"], branches)
        self.assertEqual(scheduler.memory_tiers("rival"), {"long_term": "约定", "summaries": "第1天：\n旧事",
                                                           "today": "新流水"})
        revisions = reply["custom"]["memory_revisions"]
        scheduler.save_memory_tiers("rival", None, None, "调试器新流水")
        changed, reply = self.request("custom_save", "rival", long_term="新约定", memory_revisions=revisions)
        self.assertTrue(changed)
        self.assertEqual(reply["custom"]["today"], "调试器新流水")
        changed, reply = self.request("custom_save", "rival", today="过期流水", memory_revisions=revisions)
        self.assertFalse(changed)
        self.assertIn("当前记忆已更新", reply["message"])

        self.request("custom_reset", "global")
        self.assertEqual(scheduler.custom_values("global")["system_prompts"], DEFAULT_CONFIG["system_prompts"])
        self.assertEqual(scheduler.custom_values("rival")["personality_presets"], branches)
        self.request("custom_reset", "rival")
        self.assertEqual(scheduler.custom_values("rival")["personality_presets"],
                         DEFAULT_CONFIG["characters"]["rival"]["personality_presets"])
        self.assertEqual(scheduler.memory_tiers("rival")["today"], "调试器新流水")

    def test_cross_day_rejects_day_layers_and_allows_unchanged_long_term_base(self):
        scheduler = self.scheduler
        scheduler.restore("", {"day": 1})
        before = scheduler.custom_values("rival")["memory_revisions"]
        scheduler.capture(heroine_record())
        for key in ("today", "summaries"):
            changed, reply = self.request("custom_save", "rival", memory_revisions=before, **{key: "过期编辑"})
            self.assertFalse(changed)
            self.assertIn("当前记忆已更新", reply["message"])
        changed, reply = self.request("custom_save", "rival", long_term="跨日仍有效", memory_revisions=before)
        self.assertTrue(changed)
        self.assertEqual(reply["custom"]["long_term"], "跨日仍有效")

    def test_game_generates_rival_draft_asynchronously(self):
        self.bridge.update(address="https://example.invalid/v1", model="model")
        context = {"性格": "强势", "真命": "灵梦"}
        future = Future()
        with patch.object(self.bridge.pool, "submit", return_value=future) as submit:
            self.assertEqual(self.request("custom_generate_rival", "rival", rival_context=context), (False, None))
            self.assertEqual(submit.call_args.args[0].__name__, "generate_rival_persona")
            self.assertEqual(submit.call_args.args[1], context)
        self.assertFalse(self.bridge.poll_game(self.hook, self.scheduler))
        future.set_result({"bio": "草稿", "speech_style": "语气", "relationship_guide": "指引"})
        self.assertFalse(self.bridge.poll_game(self.hook, self.scheduler))
        reply = json.loads((self.root / "api_settings_1.json").read_bytes())
        self.assertEqual(reply["generated"]["bio"], "草稿")
        self.assertEqual(self.scheduler.custom_values("rival")["bio"], DEFAULT_CONFIG["characters"]["rival"]["bio"])


class TokenRoutingTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.scheduler = SavePromptScheduler(self.root, "game", catalog=HERO_CATALOG)
        self.hook = EventHookReader(self.root / "events")
        self.bridge = SettingsBridge(self.root / "settings.json")
        self.addCleanup(self.bridge.pool.shutdown)
        self.debugger = Debugger.__new__(Debugger)
        self.debugger.scheduler, self.debugger.hook = self.scheduler, self.hook
        self.primary = APISettings("https://primary.invalid/v1", "main-key", "main", True, ("main", "shared"))

    def test_legacy_config_fallback_and_independent_interface_require_the_correct_model(self):
        write_json(self.bridge.path, {"address": self.primary.address, "api_key": "main-key",
                                      "model": "main", "call_api": True, "models": ["main", "shared"]})
        settings = self.bridge.settings()
        self.assertEqual(settings, self.primary)
        self.assertEqual(settings.for_secondary(), self.primary)
        shared = self.bridge.update(secondary_address="  ", secondary_api_key="unused", secondary_model=" shared ")
        self.assertEqual((shared.for_secondary().address, shared.for_secondary().api_key, shared.for_secondary().model),
                         (self.primary.address, "main-key", "shared"))
        with patch.object(APIClient, "_request", return_value={"choices": [{"message": {"content": "收到"}}]}) as request:
            APIClient(settings).secondary_client().chat([])
            self.assertEqual(request.call_args.args[1]["model"], "main")
        independent = self.bridge.update(secondary_address=" https://background.invalid/v2 ", secondary_api_key="",
                                         secondary_model="", secondary_models=("worker",))
        self.assertEqual(self.bridge.settings(), independent)
        self.assertEqual(independent.for_secondary().api_key, "")
        with patch.object(APIClient, "_request") as request:
            with self.assertRaisesRegex(APIError, "请在 LLM API 设置中为次要接口选择模型"):
                APIClient(independent).secondary_client().chat([])
            request.assert_not_called()

    def test_secondary_settings_operations_discover_select_and_test_without_exposing_keys(self):
        self.primary.save(self.bridge.path)
        self.hook.directory.mkdir()
        opener = Mock()
        opener.open.side_effect = [
            BytesIO(b'{"data":[{"id":"worker"}]}'),
            BytesIO(b'{"choices":[{"message":{"content":"OK"}}]}'),
            BytesIO(b'{"data":[{"id":"main"},{"id":"shared"}]}'),
            BytesIO(b'{"choices":[{"message":{"content":"OK"}}]}'),
        ]

        def game_request(token, operation, **fields):
            write_json(self.hook.directory / "api_settings_request.json", {"operation": operation, "id": token, **fields})
            self.bridge.poll_game(self.hook, self.scheduler)
            if self.bridge.game_request:
                self.bridge.game_request[-1].result(timeout=3)
                self.bridge.poll_game(self.hook, self.scheduler)
            return json.loads((self.hook.directory / f"api_settings_{token}.json").read_bytes())

        address = "https://background.invalid/v2"
        with patch("tools.llm_debug.api_client.build_opener", return_value=opener):
            connected = game_request("1", "secondary_connect", address=address, api_key="worker-key", model="")
            self.assertEqual(connected["settings"], {
                "address": self.primary.address, "has_key": True, "model": "main", "models": ["main", "shared"],
                "secondary_address": address, "secondary_has_key": True, "secondary_model": "",
                "secondary_models": ["worker"],
            })
            selected = game_request("2", "secondary_select", model="worker")
            self.assertEqual(selected["settings"]["secondary_model"], "worker")
            tested = game_request("3", "secondary_test", address=address, api_key="", model="worker", message="测试")
            self.assertEqual(tested, {"message": "OK"})
            form = {"address": "", "api_key": "", "model": "", "message": "测试"}
            future = self.bridge.remote("secondary_connect", form)
            _, shared = self.bridge.finish("secondary_connect", future)
            self.assertEqual(shared.secondary_model, "")
            self.assertEqual(shared.secondary_models, ("main", "shared"))
            self.assertEqual(self.bridge.select_model("shared", secondary=True).secondary_model, "shared")
            self.assertEqual(self.bridge.select_model("", secondary=True).secondary_model, "")
            self.assertEqual(self.bridge.finish("secondary_test", self.bridge.remote("secondary_test", form)), ("OK", None))
        requests = [item.args[0] for item in opener.open.call_args_list]
        self.assertEqual([(req.full_url, req.get_header("Authorization")) for req in requests], [
            (address + "/models", "Bearer worker-key"), (address + "/chat/completions", "Bearer worker-key"),
            (self.primary.address + "/models", "Bearer main-key"),
            (self.primary.address + "/chat/completions", "Bearer main-key"),
        ])
        self.assertEqual([json.loads(req.data)["model"] for req in (requests[1], requests[3])], ["worker", "main"])
        self.assertEqual(self.bridge.settings().api_key, "main-key")

    def test_foreground_retries_and_regeneration_with_usage_and_live_bridge_publication(self):
        write_json(self.scheduler.persona_store.path, {"auto_retry_on_error": True})
        record = heroine_record()
        record.update(player_input="继续", replace_requested=True)
        client = self.debugger.api_client(self.primary)
        reply = {"choices": [{"message": {"content": "继续聊吧。"}}]}
        client._request = Mock(side_effect=[
            {"choices": [], "usage": {"total_tokens": 4}},
            APIError("不支持结构化输出", 400),
            {**reply, "usage": {"prompt_tokens": 7, "completion_tokens": 3}},
            {**reply, "usage": {"total_tokens": 0}}, reply,
        ])
        turn = self.scheduler.capture(record, enabled=True, raw_input=record["player_input"], api_client=client)
        self.assertEqual(turn.result["token_usage"]["last_action_tokens"], 14)
        self.assertNotIn("response_format", client._request.call_args.args[1])
        self.assertTrue(all(call.args[1]["model"] == "main" for call in client._request.call_args_list))
        request = {"event_id": record["event_id"], "attempt": 1}
        self.assertEqual(self.scheduler.regenerate(record, turn, request, api_client=client)
                         .result["token_usage"]["last_action_tokens"], 0)
        result = self.scheduler.regenerate(record, turn, {**request, "attempt": 2}, api_client=client).result
        usage = {"last_action_tokens": None, "total_tokens": 14, "primary_tokens": 14, "secondary_tokens": 0,
                 "last_background_tokens": None}
        self.assertEqual(result["token_usage"], usage)
        self.assertEqual(json.loads((self.scheduler.session_dir / "latest_result.json").read_bytes())["token_usage"], usage)
        self.debugger.refresh_token_usage()  # The native verifier constructs Debugger without Tk widgets.
        self.assertEqual(json.loads((self.hook.directory / "token_usage.json").read_bytes()), usage)
        self.debugger.token_label_var = Mock()
        self.debugger.refresh_token_usage()
        self.debugger.token_label_var.set.assert_called_once_with(
            "本次行动：-- tokens  |  累计总消耗：14 tokens（主：14 / 次：0）")

    def test_secondary_routes_background_daily_merge_and_both_rival_entries(self):
        self.primary.save(self.bridge.path)
        settings = self.bridge.update(secondary_address="https://background.invalid/v2", secondary_api_key="worker-key",
                                      secondary_model="worker")
        client = self.debugger.api_client(settings)
        record = heroine_record()
        record.update(player_input="你好", replace_requested=True)
        captured = []

        def serve(req, **_kwargs):
            payload = json.loads(req.data)
            schema = payload.get("response_format", {}).get("json_schema")
            kind = schema["name"] if schema else "long_term_merge"
            captured.append((kind, req.full_url, req.get_header("Authorization"), payload["model"]))
            if kind == "roleplay_log":
                content = "我们再聊一会儿。"
            elif schema:
                content = compact_json({key: "一条记录" for key in schema["schema"]["properties"]})
            else:
                content = "长期记忆已更新"
            return BytesIO(compact_json({"choices": [{"message": {"content": content}}],
                                        "usage": {"total_tokens": 5}}).encode("utf-8"))

        opener = Mock()
        opener.open.side_effect = serve
        with patch("tools.llm_debug.api_client.build_opener", return_value=opener):
            turn = self.scheduler.capture(record, enabled=True, raw_input=record["player_input"], api_client=client)
            self.assertEqual(turn.result["token_usage"]["last_action_tokens"], 5)
            self.scheduler.acknowledge(record["event_id"], [record["log_segments"][0]["source_log_id"]])
            activity = {"actors": ["rival"], "day": 2, "time": "中午", "place": "客厅",
                        "summary": "整理书架", "kind": "rival_action", "important": True}
            self.assertEqual(self.scheduler.enrich_background_batch([activity], client), "")
            next_day = {**record, "sequence": 11, "event_id": "run:11", "state_after": {**record["state_after"], "day": 3},
                        "event": {"kind": "next", "id": "early", "entity_id": ""}, "log_segments": [],
                        "action_parameters": {}, "replace_requested": False}
            daily = self.scheduler.capture(next_day, api_client=client)
            self.assertNotIn("memory_summary_error", daily.result)
            self.assertEqual(daily.result["token_usage"]["last_action_tokens"], 5)
            self.assertEqual(self.scheduler.character_memory.get_long_term("rival"), "长期记忆已更新")
            workspace = DebugWorkspace.__new__(DebugWorkspace)
            workspace._get_api, workspace._get_scheduler = lambda: self.bridge, lambda: self.scheduler
            workspace._get_rival_context = lambda: {"性格": "温柔"}
            workspace.status_var, workspace.ai_rival_btn, workspace.after = Mock(), Mock(), Mock()
            workspace.generate_rival_ai()
            self.assertEqual(workspace._gen_future.result(timeout=3)["bio"], "一条记录")
            write_json(self.hook.directory / "api_settings_request.json", {
                "operation": "custom_generate_rival", "id": "1", "actor": "rival"})
            self.bridge.poll_game(self.hook, self.scheduler)
            self.bridge.game_request[-1].result(timeout=3)
            self.bridge.poll_game(self.hook, self.scheduler)
            self.assertEqual(json.loads((self.hook.directory / "api_settings_1.json").read_bytes())["generated"]["bio"],
                             "一条记录")
        kinds = [entry[0] for entry in captured]
        self.assertEqual(kinds[:3], ["roleplay_log", "background_memory", "daily_memory"])
        self.assertIn("long_term_merge", kinds)
        self.assertEqual(kinds[-2:], ["rival_persona", "rival_persona"])
        self.assertEqual(captured[0][1:], (self.primary.address + "/chat/completions", "Bearer main-key", "main"))
        self.assertTrue(all(entry[1:] == (settings.secondary_address + "/chat/completions", "Bearer worker-key", "worker")
                            for entry in captured[1:]))
        self.assertEqual(self.scheduler.token_usage(), {
            "last_action_tokens": 5, "total_tokens": len(captured) * 5, "primary_tokens": 5,
            "secondary_tokens": (len(captured) - 1) * 5, "last_background_tokens": 5,
        })

    def test_usage_updates_are_thread_safe_and_do_not_mix_action_and_background(self):
        def record(role, scope):
            for _ in range(500):
                self.scheduler.record_usage({"role": role, "total_tokens": 1}, action_scope=scope)

        with ThreadPoolExecutor(max_workers=4) as pool:
            work = [pool.submit(record, role, scope)
                    for role, scope in [("primary", "foreground"), ("secondary", "background")] * 2]
            for pending in work:
                pending.result()
        self.assertEqual(self.scheduler.token_usage(), {
            "last_action_tokens": 1000, "total_tokens": 2000, "primary_tokens": 1000,
            "secondary_tokens": 1000, "last_background_tokens": 1,
        })


class GodotHookTests(unittest.TestCase):
    def test_headless_authored_hooks_retry_failures_and_edit_rival_memory(self):
        source = Path(__file__).parent
        bundled = sorted(source.glob(".local/runtime/godot-4.7.2/*_console.exe"))
        executable = bundled[-1] if bundled else shutil.which("godot4") or shutil.which("godot")
        if executable is None:
            self.skipTest("Godot executable is unavailable")
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "project.godot").write_text(
                'config_version=5\n[application]\nconfig/name="LLM Hook Test"\n'
                '[display]\nwindow/size/viewport_width=640\nwindow/size/viewport_height=480\n'
                'window/stretch/mode="canvas_items"\n', encoding="utf-8")
            for name in ("log_view_hook.gd", "api_settings_hook.gd", "event_observer.gd", "save_hook.gd"):
                shutil.copyfile(source / "runtime_support" / name, root / name)
            (root / "harness.gd").write_text(GODOT_HOOK_HARNESS, encoding="utf-8")
            result = subprocess.run([str(executable), "--headless", "--path", directory, "--script", "res://harness.gd",
                                     "--quit-after", "10",
                                     "--log-file", str(root / "godot.log")],
                                    cwd=root, capture_output=True, encoding="utf-8", errors="replace", timeout=30)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            if bundled:
                self.assertIn("Godot Engine v4.7.2", output)
            self.assertIn("LLM_HOOK_TEST_PASSED", output)
            self.assertNotIn("SCRIPT ERROR", output)


GODOT_HOOK_HARNESS = r"""
extends SceneTree

const LogHook = preload("res://log_view_hook.gd")
const SettingsHook = preload("res://api_settings_hook.gd")
const Observer = preload("res://event_observer.gd")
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

func reply_to(settings, path: String, data: Dictionary) -> Dictionary:
	var request: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(path))
	DirAccess.remove_absolute(path)
	write(path.get_base_dir().path_join("api_settings_%s.json" % request.id), data)
	settings.poll()
	return request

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
	await process_frame
	await process_frame
	var view := get_root().get_visible_rect()
	var token_panel := hook._token_bar.get_child(0) as PanelContainer
	var bounds := token_panel.get_global_rect()
	check(hook.snapshot().token_bar_visible and hook.snapshot().token_bar_text == "本次行动：-- | 累计总消耗：0 tokens",
		"initial token bar")
	check(is_equal_approx(bounds.get_center().x, view.get_center().x) or absf(bounds.get_center().x - view.get_center().x) < 1.0,
		"token capsule %s centered in viewport %s" % [bounds, view])
	check(is_equal_approx(bounds.end.y, view.end.y - 4.0), "token capsule at window bottom")
	check(hook._token_bar.mouse_filter == Control.MOUSE_FILTER_IGNORE and token_panel.mouse_filter == Control.MOUSE_FILTER_IGNORE
		and hook._token_label.mouse_filter == Control.MOUSE_FILTER_IGNORE, "token overlay does not handle mouse clicks")
	var token_file := directory.path_join("token_usage.json")
	write(token_file, {"last_action_tokens": 0, "total_tokens": 12, "primary_tokens": 0, "secondary_tokens": 12})
	hook.tick(func(): pass)
	check(hook.snapshot().token_bar_text == "本次行动：0 tokens | 累计总消耗：12 tokens", "zero is a reported action count")
	write(token_file, {"last_action_tokens": null, "total_tokens": 17})
	hook.tick(func(): pass)
	check(hook.snapshot().token_bar_text == "本次行动：-- | 累计总消耗：17 tokens", "missing action usage with known cumulative total")
	write(directory.path_join("log_mode.json"), {"enabled": false})
	hook.tick(func(): pass)
	check(not hook.snapshot().token_bar_visible, "token overlay hidden with Mod off")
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
	settings._build_api(page)
	var request_path := directory.path_join("api_settings_request.json")
	var scroll := page.get_node("LLMAPISettingsScroll") as ScrollContainer
	check(scroll != null and scroll.follow_focus, "scrollable LLM API settings")
	check(settings._address.name == "Endpoint" and settings._key.name == "APIKey" and settings._key.secret
		and settings._test.name == "TestMessage", "legacy API field names")
	check(settings._secondary_key.secret and settings._secondary_model.get_item_text(0) == "跟随主模型", "secondary secret and fallback")
	var connect_secondary := page.find_child("SecondaryConnect", true, false) as Button
	var test_secondary := page.find_child("SecondaryTest", true, false) as Button
	settings._request("status")
	var api_data := {"address": "https://primary.invalid/v1", "model": "main", "models": ["main"],
		"has_key": true, "secondary_address": "https://secondary.invalid/v2", "secondary_has_key": true,
		"secondary_model": "worker", "secondary_models": ["worker", "alternate"]}
	reply_to(settings, request_path, {"settings": api_data})
	check(settings._address.text == api_data.address and settings._model.get_item_text(0) == "main",
		"primary settings readback")
	check(settings._secondary_address.text == api_data.secondary_address and settings._secondary_key.text.is_empty()
		and not settings._secondary_key.placeholder_text.is_empty() and settings._secondary_model.selected == 1,
		"secondary settings readback")
	settings._secondary_key.text = "worker-key"
	connect_secondary.pressed.emit()
	var request := reply_to(settings, request_path, {"settings": api_data})
	check(request.operation == "secondary_connect" and request.address == api_data.secondary_address
		and request.api_key == "worker-key", "secondary connect protocol")
	settings._secondary_model.select(0)
	settings._secondary_model.item_selected.emit(0)
	api_data.secondary_model = ""
	request = reply_to(settings, request_path, {"settings": api_data})
	check(request.operation == "secondary_select" and request.model == "", "secondary fallback selection")
	settings._secondary_model.select(2)
	settings._secondary_test.text = "测试次要模型"
	test_secondary.pressed.emit()
	request = reply_to(settings, request_path, {"message": "连接成功"})
	check(request.operation == "secondary_test" and request.model == "alternate"
		and request.message == "测试次要模型" and settings._feedback.text == "连接成功", "secondary test protocol")
	settings._build_custom(page)
	settings._custom_tabs.current_tab = 5
	settings._custom_request("custom_status")
	check(settings._custom_tabs.get_tab_title(5) == "对手", "rival settings tab")
	request = JSON.parse_string(FileAccess.get_file_as_string(request_path))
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
	reply_to(settings, request_path, {"message": "已保存"})

	var observer := Observer.new()
	check(observer._infer_trait_preset({"chastity": "loose", "initiative": "aggressive"}) == "碧池", "loose preset")
	check(observer._infer_trait_preset({"chastity": "loose", "libido": "high"}).is_empty(), "high alone is default")
	check(observer._infer_trait_preset({"chastity": "moody", "fickleness": "easy", "loneliness": "needy"}) == "容易随波逐流",
		"easy preset")
	check(observer._infer_trait_preset({"chastity": "cautious", "fickleness": "devoted", "jealousy": "possessive"}) == "专一",
		"devoted preset")
	observer.free()

	var tabs: TabContainer = settings._custom_tabs
	check(tabs.get_tab_count() == 6 and page.has_node("LLMSaveCustom") and page.has_node("LLMCustomPages"), "custom nodes")
	for index in range(tabs.get_tab_count()):
		check(tabs.get_tab_control(index) is ScrollContainer, "scrollable tab")
	var rival := {"actor": "rival", "active_preset": "默认", "prefix": "前", "suffix": "后", "revision": "new",
		"memory_revisions": {"long_term": "lt", "summaries": "sum", "today": "day"},
		"memory": "兼容合并文本", "long_term": "新约定", "summaries": "第1天：\n旧事", "today": "今日记录",
		"archetype": "定位", "bio": "背景", "speech_style": "语气", "relationship_guide": "指引", "capabilities": "能力",
		"personality_presets": {"旁观": "旁观分支", "病弱": "病弱分支", "温柔": "温柔分支", "强势": "强势分支"}}
	settings._custom_request("custom_status")
	reply_to(settings, request_path, {"custom": rival})
	check(form.active_preset.text == "当前局内预设：默认" and form.archetype.text == "定位", "rival persona readback")
	check(form.bio.text == "背景" and form.speech_style.text == "语气" and form.relationship_guide.text == "指引"
		and form.capabilities.text == "能力", "all persona fields")
	check(form.summaries.text == "第1天：\n旧事" and form.today.text == "今日记录" and form.memory == form.today, "three memory editors")
	for key in rival.personality_presets:
		check(form.personality_presets[key].text == rival.personality_presets[key], "rival branch readback")
	settings._custom_request("custom_generate_rival")
	request = reply_to(settings, request_path, {"generated": {"bio": "生成背景", "speech_style": "生成口吻",
		"relationship_guide": "生成指引"}})
	check(request.operation == "custom_generate_rival" and form.bio.text == "生成背景", "generation fills draft")
	form.personality_presets["旁观"].text = "改写旁观"
	form.today.text = "改写流水"
	settings._custom_request("custom_save")
	request = reply_to(settings, request_path, {"message": "已保存"})
	check(request.bio == "生成背景" and request.speech_style == "生成口吻" and request.relationship_guide == "生成指引"
		and request.personality_presets == {"旁观": "改写旁观"} and request.today == "改写流水"
		and request.memory_revisions.today == "day" and not request.has("summaries"), "rival draft and changed memory tiers")
	settings._custom_request("custom_reset")
	request = reply_to(settings, request_path, {"custom": rival})
	check(request.operation == "custom_reset" and form.bio.text == "背景", "rival reset readback")

	tabs.current_tab = 0
	var global_form: Dictionary = settings._forms.global
	var prompts := {"heroine": "女主", "rival": "对手", "background": "后台", "daily_summary": "摘要", "long_term_merge": "合并"}
	reply_to(settings, request_path, {"custom": {"actor": "global", "prefix": "全局前", "suffix": "全局后",
		"background_api_mode": "template_only", "auto_retry_on_error": true, "system_prompts": prompts}})
	check(global_form.background_api_mode.selected == 2 and global_form.auto_retry_on_error.button_pressed, "global policy readback")
	for key in prompts:
		check(global_form.system_prompts[key].text == prompts[key], "system prompt readback")
		global_form.system_prompts[key].text += "新"
	global_form.background_api_mode.select(1)
	global_form.auto_retry_on_error.button_pressed = false
	settings._custom_request("custom_save")
	request = reply_to(settings, request_path, {"message": "已保存"})
	check(request.background_api_mode == "all" and not request.auto_retry_on_error and request.system_prompts.size() == 5,
		"global policy and prompts saved")

	tabs.current_tab = 3
	var reimu := rival.duplicate()
	reimu.erase("personality_presets")
	reimu.merge({"actor": "reimu", "active_preset": "专一", "archetype": "一途专情", "relationship_guide": "一途专情"}, true)
	reply_to(settings, request_path, {"custom": reimu})
	var reimu_form: Dictionary = settings._forms.reimu
	reimu_form.prefix.text = "编辑中的前缀"
	settings._next_custom_refresh = 0
	settings.poll()
	reimu.merge({"active_preset": "碧池", "archetype": "碧池", "relationship_guide": "开放大胆"}, true)
	reply_to(settings, request_path, {"custom": reimu})
	check(reimu_form.active_preset.text == "当前局内预设：碧池" and reimu_form.archetype.text == "碧池"
		and reimu_form.relationship_guide.text == "开放大胆" and reimu_form.prefix.text == "编辑中的前缀", "visible page hot refresh")
	if not failed:
		print("LLM_HOOK_TEST_PASSED")
	quit(1 if failed else 0)
"""
