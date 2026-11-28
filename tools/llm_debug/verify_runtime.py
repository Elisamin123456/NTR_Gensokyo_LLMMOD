"""Start the configured test runtime and exercise only the empty refresh command."""
from __future__ import annotations

import argparse
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import time

from .core import Scope, clean_snapshot
from .game_debug import GameDebugChannel, LaunchProfile
from .setup_runtime import LOCAL


def verify_runtime(*, windowed: bool = False, timeout: float = 30) -> dict:
    configured = LaunchProfile.load(LOCAL / "game_debug.json")
    root = LOCAL / "test_environment"
    directory = Path(tempfile.mkdtemp(prefix="verify-window-" if windowed else "verify-headless-", dir=root))
    channel = GameDebugChannel(replace(configured, headless=not windowed, bridge_dir=str(directory)))
    try:
        channel.launch()
        path = directory / "result.json"
        deadline = time.monotonic() + timeout
        while not path.exists() and time.monotonic() < deadline and channel.process.poll() is None:
            time.sleep(0.1)
        if not path.exists():
            raise RuntimeError(f"Game bridge did not become ready. Inspect {directory / 'stdout.log'}")
        first = channel.read_result()
        stamp = path.stat().st_mtime_ns
        channel.request_snapshot()
        deadline = time.monotonic() + timeout
        while path.stat().st_mtime_ns == stamp and time.monotonic() < deadline:
            time.sleep(0.1)
        if path.stat().st_mtime_ns == stamp:
            raise RuntimeError("Game did not consume cmd.json=[]")
        second = channel.read_result()
        if second["state"] != first["state"]:
            raise AssertionError("Empty refresh changed the exported game state")
        entity = next(iter(second["state"]["heroines"]))
        clean_snapshot(channel.snapshot(Scope("runtime-verification", "main", entity)))
        log = channel.read_stdout()
        report = {"mode": "windowed" if windowed else "headless", "ready": first["stopped"],
            "bridge_state_unchanged": True, "snapshot_valid": True,
            "entities": list(second["state"]["heroines"]), "screen": second.get("screen"),
            "script_errors": log.count("SCRIPT ERROR:"), "errors": log.count("ERROR:"),
            "warnings": log.count("WARNING:"), "bridge": str(directory),
            "stdout": str(directory / "stdout.log"), "engine": channel.profile.engine}
        if report["script_errors"] or report["errors"]:
            raise RuntimeError(f"Runtime produced errors. Inspect {report['stdout']}")
        report_path = root / ("windowed_verification.json" if windowed else "headless_verification.json")
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return report
    finally:
        channel.stop()


def main():
    parser = argparse.ArgumentParser(description="Verify configured Godot runtime without executing gameplay commands")
    parser.add_argument("--windowed", action="store_true")
    args = parser.parse_args()
    print(json.dumps(verify_runtime(windowed=args.windowed), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    main()
