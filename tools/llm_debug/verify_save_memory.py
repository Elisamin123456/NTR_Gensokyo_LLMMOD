"""Run actual SaveMenu save/load across a headless game restart."""
from dataclasses import replace
import json
from pathlib import Path
import shutil
import tempfile
from unittest.mock import Mock
import uuid

from .api_client import APISettings
from .api_settings import SettingsBridge
from .app import Debugger
from .game_debug import LaunchProfile, start_test_game
from .live_prompt import SavePromptScheduler
from .setup_runtime import LOCAL
from .verify_api import local_api
from .verify_event_hook import wait_for


def verify():
    with local_api() as (endpoint, _):
        return _verify(endpoint)


def _verify(endpoint):
    root = LOCAL / "test_environment"
    directory = Path(tempfile.mkdtemp(prefix="save-memory-", dir=root))
    profile = LaunchProfile.load(LOCAL / "game_debug.json")
    environment = {name: str(directory / name.lower()) for name in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP")}
    for path in environment.values():
        Path(path).mkdir()
    fixture = Path(__file__).parent / "fixtures" / "native_save_probe.gd"
    profile = replace(profile, headless=True, environment=environment, bridge_dir=str(directory / "bridge"),
                      engine_args=[*profile.engine_args, "--script", str(fixture)])

    def open_game():
        channel = start_test_game(profile)
        app = Debugger.__new__(Debugger)
        app.hook, app.channel = channel.event_hook(), channel
        app.api = SettingsBridge(directory / "api_settings.json")
        APISettings(address=endpoint, model="test-a", call_api=True).save(app.api.path)
        app.scheduler = SavePromptScheduler(directory / "mod", "test")
        app.scheduler.bind(app.hook)
        app.records, app.turns, app.ready, app.offset = [], [], True, 0
        app.history, app.status, app.select_event, app.mod_enabled, app.stats_box = (Mock() for _ in range(5))
        app.call_api = Mock()
        app.history.curselection.return_value = ()
        app.mod_enabled.get.return_value = True
        app.hook.set_log_mode(True, True)
        wait_for(lambda: (app.hook.directory / "observer_ready.json").exists())
        return app

    def perform(app, kind, *, expected, **options):
        probe = uuid.uuid4().hex
        app.hook._write_json("probe_action.json", {"id": probe, "kind": kind, **options})

        def complete():
            stdout = app.channel.read_stdout()
            assert "ERROR:" not in stdout, stdout
            app.read_session()
            return f"SAVE_PROBE_DONE {probe}" in stdout and expected()

        try:
            wait_for(complete, timeout=8)
        except TimeoutError:
            print(app.channel.read_stdout())
            raise

    def messages(app):
        return [turn["玩家说"] for turn in app.scheduler.history]

    def role_inputs(app):
        return [entry["input"] for journal in app.scheduler.character_memory.snapshot().values()
                for entry in journal["entries"] if entry["input"]]

    first = open_game()
    try:
        perform(first, "talk", text="保存在槽一", expected=lambda: messages(first) == ["保存在槽一"])
        saved_event = first.scheduler.read_blocks()["event"]["event_id"]
        perform(first, "save", slot=1, expected=lambda: len(list((first.scheduler.directory / "checkpoints").glob("*.json"))) == 1)
        perform(first, "talk", text="直接退出前未保存", expected=lambda: len(messages(first)) == 2)
    finally:
        first.channel.stop()
        first.api.pool.shutdown()
    second = open_game()
    try:
        assert messages(second) == []
        perform(second, "load", slot=1, expected=lambda: messages(second) == ["保存在槽一"])
        assert role_inputs(second) == ["保存在槽一"]
        assert second.scheduler.read_blocks()["event"]["event_id"] == saved_event
        raw_save = next(Path(environment["APPDATA"]).rglob("save_1.json"))
        shutil.copyfile(raw_save, raw_save.with_name("save_2.json"))
        perform(second, "load", slot=2, expected=lambda: messages(second) == [])
        assert role_inputs(second) == []
        # An identical native blob in a different slot cannot inherit slot 1's memory.
        perform(second, "load", slot=1, expected=lambda: messages(second) == ["保存在槽一"])
        assert len(list((second.scheduler.directory / "checkpoints").glob("*.json"))) == 1
        perform(second, "talk", text="快速保存", expected=lambda: messages(second) == ["保存在槽一", "快速保存"])
        quick_event = second.scheduler.read_blocks()["event"]["event_id"]
        perform(second, "direct_save", slot=0,
                expected=lambda: len(list((second.scheduler.directory / "checkpoints").glob("*.json"))) == 2)
        perform(second, "talk", text="快速保存之后", expected=lambda: len(messages(second)) == 3)
        perform(second, "direct_load", slot=0, expected=lambda: messages(second) == ["保存在槽一", "快速保存"])
        assert second.scheduler.read_blocks()["event"]["event_id"] == quick_event
    finally:
        second.channel.stop()
        second.api.pool.shutdown()
    return {"headless": True, "native_save_menu": True, "unsaved_tail_discarded": True,
            "restart_restored_saved_event_and_dialogue": True, "identical_blob_in_other_slot_stayed_empty": True,
            "original_checkpoint_retained": True, "native_quick_save_restored": True, "directory": str(directory)}


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    report = verify()
    (LOCAL / "test_environment" / "save_memory_verification.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
