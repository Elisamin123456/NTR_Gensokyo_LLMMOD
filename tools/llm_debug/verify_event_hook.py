"""Headless verification of the V2 stream in a disposable game and a fixture."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
import subprocess
import tempfile
import time
import zipfile
import os

from .event_hook import EventHookReader, split_event
from .game_debug import LaunchProfile, start_test_game
from .setup_runtime import HOOK_SCRIPTS, LOCAL


def wait_for(predicate, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(0.05)
    raise TimeoutError("Event hook verification timed out")


def verify_real_observer(profile: LaunchProfile, root: Path) -> dict:
    directory = Path(tempfile.mkdtemp(prefix="hook-verify-", dir=root))
    environment = {**profile.environment, **{key: str(directory / key.lower())
                   for key in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP")}}
    for key in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP"):
        Path(environment[key]).mkdir()
    channel = start_test_game(replace(profile, headless=True, bridge_dir=str(directory),
                                      environment=environment))
    try:
        hook = channel.event_hook()
        result = channel.directory / "result.json"
        wait_for(lambda: result.exists() and (hook.directory / "observer_ready.json").exists())
        status = hook.status()
        assert status["mode"] == "observe_only"

        def inspect():
            request_id = hook.request_snapshot()

            def response():
                value = hook.snapshot_response()
                return value if value and value["request_id"] == request_id else None

            return wait_for(response)

        first = inspect()
        initial, offset = hook.read_records()
        assert not initial, "Boot messages appeared as progress"
        stamp = result.stat().st_mtime_ns
        channel.request_snapshot()
        wait_for(lambda: result.stat().st_mtime_ns != stamp)
        second = inspect()
        assert first["state"] == second["state"], "Read-only inspection changed full state"
        assert first["original_log"] == second["original_log"], "Inspection changed original log"
        assert hook.read_records(offset) == ([], offset), "Snapshot inspection created a semantic event"

        stamp = result.stat().st_mtime_ns
        action = channel.directory / "cmd.json"
        temporary = action.with_suffix(".tmp")
        temporary.write_text('[{"next": true}]', encoding="utf-8")
        temporary.replace(action)
        wait_for(lambda: result.stat().st_mtime_ns != stamp)
        assert channel.read_result()["done"] == 1
        records = wait_for(lambda: hook.read_records(offset)[0])
        assert [record["event"]["kind"] for record in records] == ["next"], records
        record = records[0]
        assert record["state_before"] == second["state"]
        assert record["state_after"] == inspect()["state"]
        assert record["state_before"]["slot"] != record["state_after"]["slot"]
        assert record["log_segments"] and record["emitted_cues"][0]["kind"] == "next"
        parts = split_event(record)
        assert parts["stats"]["event_id"] == parts["event"]["event_id"]
        output = channel.read_stdout()
        assert "SCRIPT ERROR:" not in output and "ERROR:" not in output
        return {"observer_loaded": True, "original_signals": status["signals"],
                "read_only_inspection_preserved_state_log_and_rng": True,
                "isolated_game_actions_executed": 1, "startup_progress_records": len(initial),
                "captured_progress_records": len(records),
                "slot_before": record["state_before"]["slot"], "slot_after": record["state_after"]["slot"],
                "numeric_changes_captured": len(parts["stats"]["changes"]), "bridge": str(channel.directory)}
    finally:
        channel.stop()


def verify_signal_fixture(profile: LaunchProfile, root: Path) -> dict:
    directory = Path(tempfile.mkdtemp(prefix="hook-fixture-", dir=root))
    pack_path = directory / "fixture.zip"
    source = Path(__file__).parent / "fixtures" / "event_hook"
    with zipfile.ZipFile(pack_path, "w") as pack:
        for path in source.iterdir():
            pack.write(path, path.name)
        for name in HOOK_SCRIPTS:
            pack.write(Path(__file__).parent / "runtime_support" / name, f"llm_debug/{name}")
    bridge = directory / "bridge"
    args = replace(profile, project=str(pack_path), headless=True, bridge_dir=str(bridge)).command()
    with (directory / "stdout.log").open("w", encoding="utf-8") as output:
        result = subprocess.run(args, cwd=str(directory), stdout=output, stderr=subprocess.STDOUT,
                                env={**os.environ, **profile.environment}, timeout=10,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    output = (directory / "stdout.log").read_text(encoding="utf-8", errors="replace")
    assert result.returncode == 0 and "ERROR:" not in output, directory
    records = EventHookReader(bridge / "events").events()
    assert [record["event"]["kind"] for record in records] == ["notice", "command", "command"], records
    notice, *records = records
    assert notice["state_before"] == notice["state_after"]
    assert records[0]["state_after"] == records[1]["state_before"]
    for index, record in enumerate(records, start=1):
        assert record["sequence"] == notice["sequence"] + index
        assert record["event"]["id"] == "fixture"
        assert record["action_parameters"]["command"]["step"] == index
        assert [line["text"] for line in record["log_segments"]] == ["fixture event"]
        assert record["log_segments"][0].get("refused", False) == (index == 1)
        changes = {tuple(change["path"]): change["delta"] for change in record["numeric_changes"]}
        assert changes == {("ap",): -1, ("heroines", "fixture_entity", "pc", "affection"): 2}
        assert record["rng_before"] == record["rng_after"]
        assert record["emitted_cues"] == [{"kind": "command", "arg": "fixture", "who": "fixture_entity"}]
    return {"fixture_only": True, "event_signal_captured": True, "command_parameters_captured": True,
            "same_frame_records": len(records), "numeric_deltas_per_event": 2,
            "log_and_cues_captured": True, "refused_style_captured": True, "bridge": str(bridge)}


def main():
    profile = LaunchProfile.load(LOCAL / "game_debug.json")
    root = LOCAL / "test_environment"
    report = {"real_game": verify_real_observer(profile, root),
              "synthetic_signal_fixture": verify_signal_fixture(profile, root),
              "execution_mode": "headless", "computer_use": False,
              "llm_calls": 0, "log_replacement": False, "system_dispatch": False}
    path = root / "event_hook_verification.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    main()
