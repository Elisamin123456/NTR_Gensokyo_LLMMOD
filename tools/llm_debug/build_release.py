"""Build a self-contained Windows installer from the existing extracted project."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

from .game_debug import PROJECT_ROOT
from .setup_runtime import LOCAL, OVERRIDE_CONFIG, build_pack, prompt_data_files


MODULE = Path(__file__).resolve().parent
DEFAULT_ENGINE = LOCAL / "runtime" / "godot-4.7.2" / "Godot_v4.7.2-stable_win64.exe"
FRAMEWORK = Path(os.environ.get("WINDIR", "C:/Windows")) / "Microsoft.NET/Framework64/v4.0.30319"
PYTHON_EXTENSIONS = {"python.exe", "pythonw.exe", "LICENSE.txt"}
EXCLUDED_PYTHON_DIRS = {"__pycache__", "site-packages", "test", "tests", "turtledemo", "idlelib", "ensurepip"}


def compile_exe(destination, *, payload=None):
    command = [str(FRAMEWORK / "csc.exe"), "/nologo", "/target:winexe", "/platform:x64",
               "/optimize+", "/codepage:65001", f"/out:{destination}",
               "/r:System.Windows.Forms.dll", "/r:System.Web.Extensions.dll",
               f"/r:{FRAMEWORK / 'System.IO.Compression.dll'}",
               f"/r:{FRAMEWORK / 'System.IO.Compression.FileSystem.dll'}"]
    if payload:
        command.extend(["/define:INSTALLER", f"/resource:{payload},ModPayload"])
    command.append(str(MODULE / "release_windows" / "Program.cs"))
    subprocess.run(command, check=True)


def package_python(archive):
    home = Path(sys.base_prefix)
    for path in sorted(home.iterdir()):
        if path.is_file() and (path.name in PYTHON_EXTENSIONS or path.suffix.lower() == ".dll"):
            archive.write(path, "python/" + path.name)
    for folder in ("Lib", "DLLs", "tcl"):
        for path in sorted((home / folder).rglob("*")):
            relative = path.relative_to(home)
            if path.is_file() and not EXCLUDED_PYTHON_DIRS.intersection(relative.parts):
                archive.write(path, "python/" + relative.as_posix())


def package_mod(archive, *, mod_only):
    for source in sorted(MODULE.glob("*.py")):
        if not source.name.startswith("test_") and source.name != "build_release.py":
            archive.write(source, source.relative_to(PROJECT_ROOT).as_posix())
    native_probe = MODULE / "fixtures" / "native_log_probe.gd"
    archive.write(native_probe, native_probe.relative_to(PROJECT_ROOT).as_posix())
    for doc in sorted((PROJECT_ROOT / "docs").glob("prompt_*.md")):
        archive.write(doc, doc.relative_to(PROJECT_ROOT).as_posix())
    paths = sorted((MODULE / "runtime_support").glob("*.gd")) if mod_only else prompt_data_files(PROJECT_ROOT)
    for path in paths:
        archive.write(path, path.relative_to(PROJECT_ROOT).as_posix())


def build(original, output, engine=DEFAULT_ENGINE, *, mod_only=False, native_overlay=False):
    original, output, engine = original.resolve(), output.resolve(), engine.resolve()
    if original == output or original.suffix.lower() != ".exe":
        raise ValueError("请分别指定原作 EXE 和输出安装器")
    launcher_output = output.with_name("modstart.exe")
    public = mod_only or native_overlay
    if public and launcher_output in (original, output):
        raise ValueError("Mod 发布版会单独生成 modstart.exe，请将它和原作 EXE、安装器分开")
    if not native_overlay and not engine.is_file():
        raise FileNotFoundError(engine)
    with original.open("rb") as file:
        fingerprint = hashlib.file_digest(file, "sha256").hexdigest()
    output.parent.mkdir(parents=True, exist_ok=True)
    release = datetime.now(timezone.utc).strftime("mod-%Y%m%d%H%M%S")
    manifest = {"original_name": original.name, "original_size": original.stat().st_size,
                "original_sha256": fingerprint, "release_id": release, "local_game_assets": mod_only,
                "native_overlay": native_overlay}
    with tempfile.TemporaryDirectory(prefix="release-build-", dir=output.parent) as temp:
        staging = Path(temp)
        launcher = staging / "launcher.exe"
        compile_exe(launcher)
        game = staging / "original_game.zip"
        if not public:
            build_pack(PROJECT_ROOT, game, event_hook=True)
        payload = staging / "payload.zip"
        with ZipFile(payload, "w", ZIP_DEFLATED, compresslevel=3) as archive:
            archive.writestr("release.json", json.dumps(manifest, ensure_ascii=False))
            archive.write(launcher, "launcher.exe")
            if not native_overlay:
                archive.write(engine, "engine/Godot.exe")
            if mod_only:
                for name in ("LICENSE.txt", "COPYRIGHT.txt"):
                    archive.write(engine.parent / name, "engine/" + name)
            elif not native_overlay:
                archive.write(game, "game/original_game.zip")
                archive.writestr("game/override.cfg", OVERRIDE_CONFIG)
            package_python(archive)
            package_mod(archive, mod_only=public)
        installer = staging / "modsetup.exe"
        compile_exe(installer, payload=payload)
        installer.replace(output)
        if public:
            shutil.copyfile(launcher, launcher_output)
    return {**manifest, "installer": str(output), "bytes": output.stat().st_size}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--original", required=True, type=Path)
    parser.add_argument("--output", type=Path, default=LOCAL / "release" / "modsetup.exe")
    parser.add_argument("--engine", type=Path, default=DEFAULT_ENGINE)
    package = parser.add_mutually_exclusive_group()
    package.add_argument("--mod-only", action="store_true", help="Build an installer that uses local extracted resources")
    package.add_argument("--native-overlay", action="store_true", help="Load the Mod using the original executable")
    args = parser.parse_args()
    print(json.dumps(build(args.original, args.output, args.engine, mod_only=args.mod_only,
                           native_overlay=args.native_overlay), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
