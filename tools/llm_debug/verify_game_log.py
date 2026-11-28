"""Verify the original log node through the normal CommandBar signal, headless only."""
from dataclasses import replace
import json
from pathlib import Path
import tempfile
from unittest.mock import Mock

from .api_client import APISettings
from .api_settings import SettingsBridge
from .app import Debugger
from .game_debug import LaunchProfile
from .live_prompt import SavePromptScheduler
from .prompt_interpreter import FORMAT_TAG
from .prompt_scheduler import MODULE_ORDER
from .setup_runtime import LOCAL
from .verify_api import local_api
from .verify_event_hook import wait_for


def verify(profile=None, *, root=None):
    with local_api(action="验收动作") as (endpoint, calls):
        return _verify(profile, root, endpoint, calls)


def _verify(profile, root, endpoint, calls):
    root = root or LOCAL / "test_environment"
    root.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix="native-log-", dir=root))
    profile = profile or LaunchProfile.load(LOCAL / "game_debug.json")
    environment = dict(profile.environment)
    for name in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP"):
        path = directory / name.lower()
        path.mkdir()
        environment[name] = str(path)
    script = Path(__file__).parent / "fixtures" / "native_log_probe.gd"
    environment["LLM_MOD_VERIFY_LOG"] = str(script)
    debugger = Debugger.__new__(Debugger)
    debugger.profile = replace(profile, headless=True, environment=environment,
                               bridge_dir=str(directory / "bridge"))
    debugger.hook, debugger.channel = None, None
    debugger.ready = False
    debugger.allow_mock = profile.native_autoplay
    debugger.api = SettingsBridge(directory / "api_settings.json")
    APISettings(address=endpoint, model="test-a", call_api=profile.native_autoplay).save(debugger.api.path)
    debugger.scheduler = SavePromptScheduler(directory / "saves", "native-test")
    for name in ("history", "status", "mod_enabled", "call_api", "launch_button", "prompt_title", "event_box",
                 "stats_box", "prompt_box", "response_box", "decoded_box"):
        setattr(debugger, name, Mock())
    debugger.history.curselection.return_value = ()
    debugger.mod_enabled.get.return_value = True
    debugger.toggle_game()
    channel, hook = debugger.channel, debugger.hook
    assert channel and hook, debugger.status.set.call_args
    try:
        def turn_for(record):
            def processed():
                debugger.read_session()
                return next((turn for turn in debugger.turns if not isinstance(turn, dict)
                             and turn.parts["event"]["event_id"] == record["event_id"]), None)

            return wait_for(processed, timeout=7)

        def snapshot():
            request_id = hook.request_snapshot()

            def response():
                data = hook.snapshot_response()
                return data if data and data["request_id"] == request_id else None

            return wait_for(response, timeout=3)

        def next_command(after=0):
            records, _ = hook.read_records()
            return next((record for record in records if record["sequence"] > after
                         and record["event"]["kind"] == "command"), None)

        record = wait_for(next_command, timeout=14)
        assert record.get("replace_requested") is True
        held = snapshot()
        assert "LLM_NATIVE_HOLD_CONFIRMED" in channel.read_stdout(), channel.read_stdout()
        if not profile.native_autoplay:
            assert "LLM_NATIVE_TITLE_START_CONFIRMED" in channel.read_stdout(), channel.read_stdout()
        assert held["log_view"]["pending"] == 1 and "…" in held["log_view"]["text"]
        assert held["log_view"]["index_below_commands"] and held["log_view"]["input_visible"]
        assert held["log_view"]["exe_on_right"] and not held["log_view"]["input_armed"]
        assert record["event"]["id"] == "talk" and record["player_input"] == "log hook test\nsecond line"
        assert record["state_before"]["ap"] - record["state_after"]["ap"] == 1
        original_line = FORMAT_TAG.sub("", record["log_segments"][0]["text"])
        assert original_line not in held["log_view"]["text"].replace("\u2060", "")

        # The normal debugger startup, Hook poll and render methods run with dummy window widgets.
        turn = turn_for(record)
        assert turn.result["api"] and calls
        prompt = json.loads(turn.payload)
        assert tuple(prompt) == MODULE_ORDER and turn.payload.count("\n\n") == len(MODULE_ORDER) - 1
        assert prompt["system"].startswith("请你扮演") and prompt["character"].startswith("请你扮演以下角色：")
        assert "修罗场反应：" in prompt["character"] and "当前位置：" in prompt["character"]
        assert set(record["character_context"]["rival"]) == {"真命", "目标", "所托之事", "性欲", "强度", "性格"}
        assert "log hook test" not in prompt["memory"] and prompt["injected_prompt_mod"] == ""
        assert prompt["input"] == record["player_input"] and prompt["event"].startswith("当前事件：")
        assert "log hook test" not in prompt["event"] and "\n" not in prompt["event"]
        assert prompt["state"] and all("：" in line for line in prompt["state"].splitlines())
        assert "log_output" not in turn.payload and "system_dispatch" not in turn.payload
        replies = turn.response["log_output"]
        assert replies and all(row == {"dialogue": "远程角色对白1", "action": "验收动作"} for row in replies)
        marker = "「'远程角色对白1'」验收动作"
        player = record["state_after"]["pc"]
        user = player.get("name") or player.get("short") or "玩家"
        assert "\n请你以:'" in prompt["output_format"]
        assert "增加了好感度" in prompt["output_format"]
        assert prompt["output_format"].endswith(f"「你对{user}的对话」你的动作'的格式进行输出")

        def replaced():
            data = snapshot()
            text = data["log_view"]["text"].replace("\u2060", "")
            return data if data["log_view"]["pending"] == 0 and marker in text else None

        final = wait_for(replaced, timeout=4)
        assert original_line not in final["log_view"]["text"].replace("\u2060", "")
        debugger.mod_enabled.get.return_value = False
        debugger.toggle_mod()

        def restored():
            data = snapshot()
            text = data["log_view"]["text"].replace("\u2060", "")
            return data if not data["log_view"]["input_visible"] and marker not in text else None

        raw = wait_for(restored, timeout=4)
        assert original_line in raw["log_view"]["text"].replace("\u2060", "")
        assert raw["log_view"]["text"] != final["log_view"]["text"]
        for data in (final, raw):
            assert data["state"] == held["state"]
            assert data["original_log"] == held["original_log"]

        debugger.mod_enabled.get.return_value = True
        debugger.toggle_mod()
        wait_for(lambda: snapshot()["log_view"]["input_visible"], timeout=4)
        (hook.directory / "probe_blank").touch()
        calls_before_blank = len(calls)
        blank = wait_for(lambda: next_command(record["sequence"]), timeout=4)
        assert blank["log_segments"] and not blank.get("replace_requested")
        unmodified = snapshot()["log_view"]
        assert unmodified["pending"] == 0
        assert FORMAT_TAG.sub("", blank["log_segments"][0]["text"]) in unmodified["text"].replace("\u2060", "")
        blank_turn = turn_for(blank)
        assert len(calls) == calls_before_blank
        blank_prompt = json.loads(blank_turn.payload)
        assert blank_prompt["event"] and blank_prompt["state"]
        assert blank_prompt["input"] == "" and blank_prompt["output_format"] == "保持原作输出。"
        assert blank_turn.response is None and blank_turn.result["rendered_log"] == blank["log_segments"]
        assert (debugger.scheduler.session_dir / "latest_prompt.json").read_text(encoding="utf-8") == blank_turn.payload

        (hook.directory / "probe_timeout").touch()
        late = wait_for(lambda: next_command(blank["sequence"]), timeout=4)
        assert late["replace_requested"] and snapshot()["log_view"]["pending"] == 1
        wrong_event = {**late, "event_id": "another-event"}
        row = {**late["log_segments"][0], "text": "wrong-reply-marker"}
        hook.publish_log_reply(wrong_event, [row])
        fallback = wait_for(lambda: (data if (data := snapshot())["log_view"]["pending"] == 0 else None),
                            timeout=7)
        assert "wrong-reply-marker" not in fallback["log_view"]["text"]
        terminal_log = FORMAT_TAG.sub("", late["log_segments"][0]["text"])
        assert terminal_log in fallback["log_view"]["text"].replace("\u2060", "")
        assert "等待回复超时" in fallback["log_view"]["reply_error"]
        timed_out = turn_for(late)
        assert fallback["log_view"]["regenerate_available"]
        (hook.directory / "probe_timeout_retry").touch()

        def retry_applied(record, attempt):
            debugger.read_session()
            return next((item for item in hook.read_timeline()[0]
                         if item.get("record_type") == "reply_applied" and item["event_id"] == record["event_id"]
                         and item["attempt"] == attempt and item["sources"]), None)

        wait_for(lambda: retry_applied(late, 1), timeout=7)
        retry = snapshot()
        assert not retry["log_view"]["reply_error"] and retry["state"] == fallback["state"]
        assert retry["original_log"] == fallback["original_log"]
        assert json.loads(calls[-1][2]["messages"][-1]["content"])["input"] == "timeout test"
        assert calls[-1][2]["messages"][-1]["content"] == timed_out.payload

        def verify_input(trigger, action, text, after):
            (hook.directory / trigger).touch()
            event = wait_for(lambda: next((row for row in hook.read_records()[0]
                            if row["sequence"] > after and row["event"]["id"] == action), None), timeout=4)
            assert event["replace_requested"] and event["player_input"] == text
            waiting = snapshot()
            assert waiting["log_view"]["pending"] == 1
            turn = turn_for(event)
            modules = json.loads(turn.payload)
            assert modules["input"] == text and modules["event"].startswith("当前事件：")
            assert (debugger.scheduler.session_dir / "latest_prompt.json").read_text(encoding="utf-8") == turn.payload
            applied = wait_for(lambda: next((item for item in hook.read_timeline()[0]
                if item.get("record_type") == "reply_applied" and item.get("event_id") == event["event_id"]), None), timeout=4)
            shown = snapshot()
            assert shown["log_view"]["pending"] == 0
            displayed = [row["text"] for row in turn.result["rendered_log"] if row["source_log_id"] in applied["sources"]]
            assert displayed and all(text in shown["log_view"]["text"].replace("\u2060", "") for text in displayed)
            assert any(line.startswith("请你以:'") for line in modules["output_format"].splitlines())
            assert modules["output_format"].endswith("你的动作'的格式进行输出")
            assert shown["state"] == waiting["state"] and shown["original_log"] == waiting["original_log"]
            debugger.history.curselection.return_value = (len(debugger.records) - 1,)
            debugger.select_event()
            debugger.prompt_box.insert.assert_called_with("1.0", turn.payload)
            assert json.loads(debugger.response_box.insert.call_args.args[1]) == turn.response
            debugger.history.curselection.return_value = ()
            return event, turn, modules, applied

        mix, mixed, mixed_modules, _ = verify_input("probe_mix", "mix", "mix input", late["sequence"])
        assert mix["log_segments"] and "\n" not in mixed_modules["event"]
        assert "「" in mixed_modules["output_format"]
        assert len(mixed.response["log_output"]) == 1
        assert mixed.response["log_output"][0]["dialogue"].startswith("远程角色对白")
        assert any(row["text"].endswith("验收动作") for row in mixed.result["rendered_log"])
        def unchanged(trigger, kind, after):
            (hook.directory / trigger).touch()
            row = wait_for(lambda: next((item for item in hook.read_records()[0]
                           if item["sequence"] > after and item["event"]["kind"] == kind), None), timeout=4)
            assert not row.get("replace_requested")
            inspected = turn_for(row)
            assert inspected.response is None and inspected.result["rendered_log"] == row["log_segments"]
            return row

        stepped = unchanged("probe_next", "next", mix["sequence"])
        assert stepped["event"]["kind"] == "next"
        empty, _, _, applied = verify_input("probe_silent", "silent_fixture", "silent input", stepped["sequence"])
        assert empty["log_segments"] == []
        assert applied["sources"] == [empty["event_id"] + ":fallback"]
        notice = unchanged("probe_notice", "notice", empty["sequence"])
        assert notice["event"]["kind"] == "notice"
        assert notice["state_before"] == notice["state_after"]
        native_entries = [entry for journal in debugger.scheduler.character_memory.snapshot().values()
                          for entry in journal["entries"] if any(row["dialogue"] == "这是只记入原作角色记忆的对白。"
                                                               for row in entry["replies"])]
        assert len(native_entries) == 1 and not native_entries[0]["input"]
        assert any(row["action"] == "已经拉起了你的胳膊。" for row in native_entries[0]["replies"])
        dining, dining_turn, dining_prompt, _ = verify_input("probe_dining", "g_talk", "dining input", notice["sequence"])
        assert dining["state_before"]["pc"]["room"] == "dining"
        assert dining["log_segments"] and not any("「" in row["text"] for row in dining["log_segments"])
        assert "的对话」" in dining_prompt["output_format"]
        assert dining_turn.response["log_output"][0]["action"] == "验收动作"
        assert dining_turn.response["log_output"][0]["dialogue"].startswith("远程角色对白")
        (hook.directory / "probe_background").touch()
        background = wait_for(lambda: next((row for row in hook.read_records()[0]
            if row["sequence"] > dining["sequence"] and "reimu" in
            row["state_after"]["heroines"]["marisa"].get("chat_with_slot", [])), None), timeout=5)
        assert not background.get("player_input") and not background.get("replace_requested")
        assert turn_for(background).response is None
        for actor, that_peer in (("marisa", "reimu"), ("reimu", "marisa")):
            peer = debugger.scheduler.catalog[that_peer]["profile"]["name"]
            entries = debugger.scheduler.character_memory.get(actor)["entries"]
            assert any(not entry["input"] and any(
                row["source"].startswith(background["event_id"] + ":background:")
                and row["action"] == f"与{peer}交谈。" for row in entry["replies"]) for entry in entries)

        (hook.directory / "probe_scene").touch()
        scene_action = wait_for(lambda: next((row for row in hook.read_records()[0] if
            row["event"]["kind"] == "scene_act" and row.get("player_input") == "scene input test"), None), timeout=7)
        assert scene_action["event"]["entity_id"] == "marisa" and scene_action["log_surface"] == "scene"
        assert scene_action["state_after"]["scene"]["actions"] == scene_action["state_before"]["scene"]["actions"] + 1
        scene_waiting = snapshot()["log_view"]
        assert scene_waiting["scene_input"] and scene_waiting["scene_text"] == "…" and scene_waiting["pending"] == 1
        scene_turn = turn_for(scene_action)
        scene_prompt = json.loads(scene_turn.payload)
        assert scene_prompt["input"] == "scene input test" and "魔理沙" in scene_prompt["event"]
        assert "的对话」你的动作" in scene_prompt["output_format"]
        assert scene_turn.response is None and "HTTP 503" in scene_turn.result["error"]
        failed_scene = wait_for(lambda: (view if "HTTP 503" in (view := snapshot())["log_view"]["reply_error"]
                                        else None), timeout=5)
        assert failed_scene["log_view"]["regenerate_available"] and not failed_scene["log_view"]["scene_text"]
        (hook.directory / "probe_scene_retry").touch()

        def scene_applied(attempt):
            debugger.read_session()
            accepted = [entry for entry in debugger.scheduler.character_memory.get("marisa")["entries"]
                        if entry.get("generated_event_id") == scene_action["event_id"]]
            view = snapshot()
            matches = [turn for turn in debugger.turns if not isinstance(turn, dict)
                       and turn.result["event_id"] == scene_action["event_id"] and turn.result.get("attempt", 0) == attempt]
            if len(accepted) == 1 and matches and view["log_view"]["pending"] == 0:
                return view, matches[0], accepted[0]
            return None

        shown, retried_scene, memory = wait_for(lambda: scene_applied(1), timeout=7)
        scene_text = shown["log_view"]["scene_text"].replace("\u2060", "")
        assert "远程角色对白" in scene_text and "验收动作" in scene_text
        assert memory["input"] == "scene input test" and memory["replies"][0]["dialogue"].startswith("远程角色对白")
        assert shown["state"] == scene_action["state_after"]
        assert retried_scene.payload == scene_turn.payload and shown["original_log"] == failed_scene["original_log"]
        (hook.directory / "probe_scene_regenerate").touch()
        regenerated, regenerated_turn, updated_memory = wait_for(lambda: scene_applied(2), timeout=7)
        assert regenerated["log_view"]["scene_text"] != shown["log_view"]["scene_text"]
        assert regenerated_turn.payload == scene_turn.payload and updated_memory["input"] == memory["input"]
        assert regenerated["state"] == shown["state"] and regenerated["original_log"] == shown["original_log"]
        assert updated_memory["replies"][0]["dialogue"] != memory["replies"][0]["dialogue"]
        prior_calls = len(calls)
        (hook.directory / "probe_scene_blank").touch()
        blank_scene = wait_for(lambda: next((row for row in hook.read_records()[0] if
            row["sequence"] > scene_action["sequence"] and row["event"]["kind"] == "scene_act"), None), timeout=6)
        assert blank_scene["state_after"]["scene"]["actions"] == scene_action["state_after"]["scene"]["actions"] + 1
        assert not blank_scene.get("replace_requested") and turn_for(blank_scene).response is None and len(calls) == prior_calls
        assert snapshot()["log_view"]["scene_text"] == ""
        (hook.directory / "probe_scene_close").touch()
        wait_for(lambda: not snapshot()["log_view"]["scene_input"], timeout=4)
        if not debugger.allow_mock:
            connected = debugger.api.settings()
            APISettings().save(debugger.api.path)
            previous_calls = len(calls)
            (hook.directory / "probe_no_api").touch()
            no_api = wait_for(lambda: next((row for row in hook.read_records()[0]
                              if row["event"]["id"] == "no_api_fixture"), None), timeout=4)
            failed = turn_for(no_api)
            assert failed.response is None and "连接并选择模型" in failed.result["error"]
            error = wait_for(lambda: (view if (view := snapshot()["log_view"])["reply_error"] else None), timeout=4)
            assert "连接并选择模型" in error["reply_error"]
            assert "对话内容" not in error["text"] and "角色动作" not in error["text"]
            assert "连接并选择模型" not in error["text"] and len(calls) == previous_calls
            connected.save(debugger.api.path)
            native_before = snapshot()
            (hook.directory / "probe_no_api_retry").touch()
            accepted = wait_for(lambda: retry_applied(no_api, 1), timeout=7)
            assert accepted["sources"] == [no_api["event_id"] + ":fallback"]
            assert len(calls) == previous_calls + 1 and calls[-1][2]["messages"][-1]["content"] == failed.payload
            native_after = snapshot()
            assert not native_after["log_view"]["reply_error"] and native_after["state"] == native_before["state"]
            assert native_after["original_log"] == native_before["original_log"]
        output = channel.read_stdout()
        assert "ERROR:" not in output, output
        return {"native_command": "talk", "ap_spent": 1, "input_below_command_bar": True,
                "native_log_held": True, "native_dialogue_and_action_template": True, "disable_restored_log": True,
                "empty_input_preview_and_original_log": True, "wrong_event_rejected_and_timeout_restores_log": True,
                "timed_out_turn_and_failed_scene_retry_same_event": True,
                "narration_uses_dialogue_and_action": True, "native_next_preserves_output": True,
                "silent_event_uses_display_only_slot": True, "debugger_prompt_panel_verified": True,
                "native_notice_in_character_memory": True, "multiline_focus_enter_and_exe": True,
                "same_frame_native_action_and_offscreen_chat_in_memory": True,
                "scene_composer_log_memory_regenerate_and_blank_input": True,
                "missing_api_shows_game_error": not debugger.allow_mock,
                "dining_talk_without_native_dialogue": True, "native_attitude_changes_in_prompt": True,
                "normal_debugger_startup": True, "native_new_game_from_title": not profile.native_autoplay,
                "state_rng_and_original_log_preserved": True, "headless": True, "directory": str(directory)}
    except (AssertionError, TimeoutError):
        print(channel.read_stdout())
        raise
    finally:
        channel.stop()
        debugger.api.pool.shutdown()


def main(profile=None):
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    report = verify(profile)
    (LOCAL / "test_environment" / "native_log_verification.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
