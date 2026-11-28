"""Exercise shared settings, HTTP calls, and native log replacement on localhost."""
from contextlib import contextmanager
from dataclasses import replace
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import mkdtemp
from threading import Thread
from unittest.mock import Mock

from .api_settings import SettingsBridge
from .app import Debugger
from .game_debug import LaunchProfile
from .live_prompt import SavePromptScheduler
from .setup_runtime import LOCAL
from .verify_event_hook import wait_for


@contextmanager
def local_api(action="远程角色动作"):
    calls = []
    recovery_attempts = 0

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, body, status=200):
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            calls.append((self.path, self.headers.get("Authorization"), None))
            self.reply({"data": [{"id": "test-a"}, {"id": "test-b"}]})

        def do_POST(self):
            nonlocal recovery_attempts
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, self.headers.get("Authorization"), body))
            schema = body.get("response_format", {}).get("json_schema", {})
            if schema.get("name") == "daily_memory":
                content = json.dumps({actor: "我记下了今天发生的事。" for actor in schema["schema"]["properties"]},
                                     ensure_ascii=False)
            elif "response_format" in body:
                prompt = json.loads(body["messages"][-1]["content"])
                if prompt["input"] in ("API 故障测试", "scene input test"):
                    recovery_attempts += 1
                    if recovery_attempts == 1:
                        self.reply({"error": {"message": "unavailable"}}, status=503)
                        return
                    if recovery_attempts == 2 and prompt["input"] == "API 故障测试":
                        self.reply({"choices": [{"message": {"content": '{"log_output":[]}'}}]})
                        return
                turns = sum(1 for _, _, item in calls
                            if item and item.get("response_format", {}).get("json_schema", {}).get("name") == "roleplay_log")
                template = prompt["output_format"].split("请你以:'", 1)[-1].splitlines()
                rows = [{"dialogue": f"远程角色对白{turns}", "action": action} for _ in template]
                content = json.dumps({"log_output": rows}, ensure_ascii=False)
            else:
                content = "连接测试成功"
            self.reply({"choices": [{"message": {"content": content}}]})

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", calls
        finally:
            server.shutdown()
            thread.join()


def verify():
    directory = Path(mkdtemp(prefix="native-api-", dir=LOCAL / "test_environment"))
    profile = LaunchProfile.load(LOCAL / "game_debug.json")
    env = {name: str(directory / name.lower()) for name in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP")}
    for path in env.values():
        Path(path).mkdir()
    fixture = Path(__file__).parent / "fixtures" / "native_api_probe.gd"
    bridge = SettingsBridge(directory / "api_settings.json")
    with local_api() as (endpoint, calls):
        debugger = Debugger.__new__(Debugger)
        debugger.profile = replace(profile, headless=True, environment=env, bridge_dir=str(directory / "bridge"),
                                   engine_args=[*profile.engine_args, "--script", str(fixture)],
                                   game_args=[*profile.game_args, "--llm-test-url=" + endpoint])
        debugger.hook, debugger.channel, debugger.api, debugger.ready = None, None, bridge, False
        debugger.scheduler = SavePromptScheduler(directory / "saves", "native-api", allow_mock=True)
        for name in ("history", "status", "mod_enabled", "call_api", "launch_button", "prompt_title", "event_box",
                     "stats_box", "prompt_box", "response_box", "decoded_box"):
            setattr(debugger, name, Mock())
        debugger.history.curselection.return_value = ()
        debugger.mod_enabled.get.return_value = True
        debugger.toggle_game()
        assert debugger.channel, debugger.status.set.call_args
        channel = debugger.channel
        try:
            def done():
                debugger.read_session()
                stdout = channel.read_stdout()
                assert "ERROR:" not in stdout, stdout
                return ("API_BLANK_VERIFIED" in stdout and len(debugger.scheduler.history) == 3
                        and len(debugger.records) > 4 and debugger.turns[-1].response is None)

            wait_for(done, timeout=24)
            assert "API_SETTINGS_VERIFIED" in channel.read_stdout()
            saved = bridge.settings()
            assert saved.address == endpoint and saved.model == "test-b" and saved.call_api
            assert saved.api_key == "local-verification-key"
            assert debugger.call_api.set.call_args.args == (True,)
            test = bridge.remote("test", {"address": endpoint, "model": saved.model, "api_key": "",
                                          "message": "从 Debugger 发送测试"})
            assert bridge.finish("test", test) == ("连接测试成功", None)
            assert len(calls) == 6 and calls[0][:2] == ("/v1/models", "Bearer local-verification-key")
            assert all(key == "Bearer local-verification-key" for _, key, _ in calls)
            assert all(path == "/v1/chat/completions" for path, _, _ in calls[1:])
            game_payloads = [body for _, _, body in calls if body and "response_format" in body]
            assert saved.api_key not in json.dumps(game_payloads)
            assert [len(body["messages"]) for body in game_payloads] == [1, 1, 1]
            assert all(body["model"] == "test-b" for body in game_payloads)
            current = json.loads(game_payloads[-1]["messages"][-1]["content"])
            assert "第一轮 API 游戏对话" in current["memory"] and "第二轮 API 游戏对话" in current["memory"]
            assert "第三轮 API 游戏对话" not in current["memory"] and current["input"] == "第三轮 API 游戏对话"
            assert "手动编辑的当日记忆" in current["memory"]
            assert current["pre_input"] == "全局前置测试\n\n角色前置测试"
            assert current["post_input"] == "角色后置测试\n\n全局后置测试"
            assert "CUSTOM_SETTINGS_VERIFIED" in channel.read_stdout()
            event_count = len(debugger.records)
            (debugger.hook.directory / "probe_regenerate").touch()

            def regenerated():
                debugger.read_session()
                stdout = channel.read_stdout()
                assert "ERROR:" not in stdout, stdout
                return "API_REGENERATE_VERIFIED" in stdout and any(
                    "远程角色对白4" in row["正文"] for turn in debugger.scheduler.history for row in turn["角色回复"])

            wait_for(regenerated, timeout=10)
            assert len(calls) == 7 and len(debugger.records) == event_count
            assert json.loads(calls[-1][2]["messages"][-1]["content"]) == current
            assert len(debugger.scheduler.history) == 3
            memory = json.dumps(debugger.scheduler.character_memory.snapshot(), ensure_ascii=False)
            assert "远程角色对白3" not in memory and "远程角色对白4" in memory
            assert all("远程角色对白3" not in note.read_text(encoding="utf-8")
                       for note in debugger.scheduler.character_memory.directory.glob("*.md"))
            (debugger.hook.directory / "probe_failure").touch()

            def failed():
                debugger.read_session()
                stdout = channel.read_stdout()
                assert "ERROR:" not in stdout, stdout
                return "API_HTTP_ERROR_VERIFIED" in stdout

            wait_for(failed, timeout=8)
            assert len(calls) == 8 and len(debugger.scheduler.history) == 3
            assert debugger.turns[-1].response is None and "HTTP 503" in debugger.turns[-1].result["error"]
            failed_turn = debugger.turns[-1]
            failed_id = failed_turn.result["event_id"]
            events_after_failure = len(debugger.records)
            prefix_history = list(debugger.scheduler.history)
            (debugger.hook.directory / "probe_retry_failure").touch()

            def recovered():
                debugger.read_session()
                stdout = channel.read_stdout()
                assert "ERROR:" not in stdout, stdout
                return "API_FAILED_TURN_RETRY_VERIFIED" in stdout and failed_id in debugger.scheduler.history_events

            wait_for(recovered, timeout=10)
            assert len(calls) == 10 and len(debugger.records) == events_after_failure
            assert all(body["messages"][-1]["content"] == failed_turn.payload for _, _, body in calls[-3:])
            assert json.loads(failed_turn.payload)["input"] == "API 故障测试"
            assert debugger.turns[-1].result["attempt"] == 2
            assert debugger.scheduler.history[:-1] == prefix_history
            assert debugger.scheduler.history[-1]["玩家说"] == "API 故障测试"
            assert debugger.scheduler.history_events.count(failed_id) == 1
            assert all(sum(entry.get("fallback_event_id") == failed_id for entry in journal["entries"]) <= 1
                       for journal in debugger.scheduler.character_memory.snapshot().values())
            debugger.call_api.get.return_value = False
            debugger.toggle_api()
            assert not bridge.settings().call_api
            (debugger.hook.directory / "probe_mock").touch()

            def mock_done():
                debugger.read_session()
                stdout = channel.read_stdout()
                assert "ERROR:" not in stdout, stdout
                return "API_SWITCH_OFF_VERIFIED" in stdout and len(debugger.scheduler.history) == 4

            wait_for(mock_done, timeout=8)
            assert len(calls) == 10
            assert debugger.turns[-1].response["log_output"] == [{"dialogue": "对话内容", "action": "角色动作"}]
            assert debugger.turns[-1].result["api"] is False
            debugger.call_api.get.return_value = True
            debugger.toggle_api()
            (debugger.hook.directory / "probe_daily").touch()

            def day_done():
                debugger.read_session()
                stdout = channel.read_stdout()
                assert "ERROR:" not in stdout, stdout
                return ("NATIVE_DAY_ENDED" in stdout
                        and debugger._api_turn is None and debugger._daily_work is None
                        and any(journal["summaries"]
                                for journal in debugger.scheduler.character_memory.snapshot().values()))

            wait_for(day_done, timeout=10)
            assert len(calls) == 11 and calls[-1][2]["response_format"]["json_schema"]["name"] == "daily_memory"
            assert "第一轮 API 游戏对话" in calls[-1][2]["messages"][0]["content"]
            assert "远程角色对白3" not in calls[-1][2]["messages"][0]["content"]
            assert "远程角色对白4" in calls[-1][2]["messages"][0]["content"]
            for actor, journal in debugger.scheduler.character_memory.snapshot().items():
                if journal["summaries"]:
                    archive = (debugger.scheduler.character_memory.directory / f"{actor}.md").read_text(encoding="utf-8")
                    assert "我记下了今天发生的事。" in archive
        finally:
            channel.stop()
            bridge.pool.shutdown()
    return {"game_and_debugger_shared_api_settings": True, "native_api_log": True,
            "model_list_and_key_persisted": True, "native_custom_pages_saved": True,
            "per_character_journal_in_prompt": True, "empty_input_skips_http": True,
            "mock_only_in_debugger": True, "http_failure_keeps_native_log_and_shows_error": True,
            "api_and_format_errors_retry_same_input_without_touching_previous_reply": True,
            "native_day_end_summary_once": True,
            "native_regenerate_replaced_log_memory_and_preserved_state": True,
            "local_http_requests": len(calls)}


if __name__ == "__main__":
    print(json.dumps(verify(), ensure_ascii=False, indent=2))
