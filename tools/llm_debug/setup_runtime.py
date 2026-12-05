"""Prepare a portable runtime and a read-only resource pack for game testing.

No original resource is edited. Re-run this module after editing extracted assets.
The editor executable is downloaded separately from the official release archive.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import zipfile

from .game_debug import PROJECT_ROOT, LaunchProfile, inspect_engine

LOCAL = Path(__file__).resolve().parent / ".local"
RUNTIME_FOLDERS = [".godot", "art", "audio", "background", "data", "scenes", "scripts", "theme"]
RUNTIME_FILES = ["project.binary", "icudt_godot.dat", "icon.png", "icon.png.import", "default_bus_layout.tres.remap"]
HOOK_SCRIPTS = ("event_observer.gd", "log_view_hook.gd", "save_hook.gd", "api_settings_hook.gd", "native_setup.gd")
OVERRIDE_CONFIG = '[autoload]\nLLMDebugEventObserver="*res://llm_debug/event_observer.gd"\n'


def prompt_data_files(source: Path) -> tuple[Path, ...]:
    data = source / "data"
    optional = ("en.json", "en/traits.json", "en/rival.json", "zh_CN/traits.json", "zh_CN/rival.json")
    return (data / "expressions.json", data / "rooms.json", data / "i18n" / "zh_CN.json",
            *(data / "i18n" / name for name in optional if (data / "i18n" / name).is_file()),
            *sorted((data / "characters").glob("*.json")))


def build_pack(source: Path, destination: Path, *, event_hook: bool = False) -> dict:
    destination.parent.mkdir(parents=True, exist_ok=True)
    files = [source / name for name in RUNTIME_FILES if (source / name).is_file()]
    for folder in RUNTIME_FOLDERS:
        files.extend(p for p in (source / folder).rglob("*") if p.is_file())
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_STORED) as pack:
        for path in sorted(files):
            pack.write(path, path.relative_to(source).as_posix())
        pack.write(Path(__file__).parent / "runtime_support" / "proneback_view.gd", "scripts/proto/proneback_view.gd")
        if event_hook:
            for name in HOOK_SCRIPTS:
                pack.write(Path(__file__).parent / "runtime_support" / name, f"llm_debug/{name}")
    with destination.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"path": str(destination), "original_files": len(files), "compatibility_files": 1,
            "instrumentation_files": len(HOOK_SCRIPTS) if event_hook else 0,
            "bytes": destination.stat().st_size, "sha256": digest}


def install_local_game(source: Path, release: Path) -> dict:
    data_files = prompt_data_files(source)
    missing = [path for path in [source / "project.binary", *data_files] if not path.is_file()]
    required_folders = [source / folder for folder in RUNTIME_FOLDERS]
    missing.extend(path for path in required_folders if not path.is_dir())
    if not any(path.parent.name == "characters" for path in data_files):
        missing.append(source / "data" / "characters")
    if missing:
        raise FileNotFoundError("本地解包目录缺少 " + ", ".join(str(path.relative_to(source)) for path in missing))
    game = release / "game"
    pack = build_pack(source, game / "original_game.zip", event_hook=True)
    (game / "override.cfg").write_text(OVERRIDE_CONFIG, encoding="utf-8")
    for path in data_files:
        target = release / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    return pack


def prepare_environment(engine: Path, *, rebuild: bool = True, event_hook: bool = True) -> dict:
    environment_root = LOCAL / "test_environment"
    environment = {"APPDATA": str(environment_root / "appdata"),
                   "LOCALAPPDATA": str(environment_root / "localappdata"),
                   "TEMP": str(environment_root / "temp"), "TMP": str(environment_root / "temp")}
    for value in environment.values():
        Path(value).mkdir(parents=True, exist_ok=True)
    pack_path = environment_root / "event_hook" / "original_game.zip" if event_hook else environment_root / "original_game.zip"
    pack = build_pack(PROJECT_ROOT, pack_path, event_hook=event_hook) if rebuild or not pack_path.exists() else {"path": str(pack_path)}
    if event_hook:
        (pack_path.parent / "override.cfg").write_text(OVERRIDE_CONFIG, encoding="utf-8")
    profile = LaunchProfile(engine=str(engine.resolve()), project=str(pack_path),
        bridge_dir=str(environment_root / "bridge"), environment=environment,
        engine_args=["--max-fps", "60"], game_args=[])
    profile.save(LOCAL / "game_debug.json")
    version = subprocess.run([str(engine), "--version"], capture_output=True, encoding="utf-8", timeout=15).stdout.strip()
    report = {"engine": str(engine), "version": version, "capabilities": inspect_engine(str(engine)),
              "source": str(PROJECT_ROOT), "pack": pack, "environment": environment,
              "profile": str(LOCAL / "game_debug.json"), "game_bridge": profile.bridge_dir,
              "event_hook": event_hook}
    (environment_root / "environment.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description="Prepare the original-game test environment without editing game assets")
    parser.add_argument("--engine", type=Path, default=LOCAL / "runtime" / "godot-4.7.2" / "Godot_v4.7.2-stable_win64.exe")
    parser.add_argument("--keep-pack", action="store_true", help="Keep the previously generated resource pack")
    parser.add_argument("--no-event-hook", action="store_true", help="Build the original baseline pack without an observer")
    parser.add_argument("--install-local", type=Path, metavar="EXTRACTED")
    parser.add_argument("--build-pck", type=Path, metavar="OUTPUT_PCK",
                        help="Build a standalone community Godot 4 .pck containing only Mod hooks")
    args = parser.parse_args()
    if args.build_pck is not None:
        from .pck_builder import build_mod_pck
        print(json.dumps(build_mod_pck(args.build_pck.resolve()), ensure_ascii=False, indent=2))
        return
    if args.install_local is not None:
        install_local_game(args.install_local.resolve(), PROJECT_ROOT)
        return
    print(json.dumps(prepare_environment(args.engine, rebuild=not args.keep_pack, event_hook=not args.no_event_hook), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    main()
