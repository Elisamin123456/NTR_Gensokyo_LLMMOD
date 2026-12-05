"""Start an installed game or the full Mod debugger."""
import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import mkdtemp
import traceback

from .game_debug import LaunchProfile, PROJECT_ROOT, start_test_game
from .i18n import normalize_locale, t


def profile_for(data_dir, mode):
    original = PROJECT_ROOT / "game" / "original.exe"
    embedded = original.is_file()
    engine = original if embedded else PROJECT_ROOT / "engine" / "Godot.exe"
    pack = None if embedded else str(PROJECT_ROOT / "game" / "original_game.zip")
    native_debug = not embedded and mode == "debug"
    env = {name: str(data_dir / folder) for name, folder in
           (("APPDATA", "appdata"), ("LOCALAPPDATA", "localappdata"), ("TEMP", "temp"), ("TMP", "temp"))}
    for folder in set(env.values()):
        Path(folder).mkdir(parents=True, exist_ok=True)
    if embedded:
        env["LLM_MOD_SAVE_MODE"] = mode
    if mode == "debug":
        env["LLM_MOD_DEBUG_HYPNO"] = "1"
    shared_save = data_dir.parent.parent / "save"
    if shared_save.is_dir():
        env["LLM_MOD_SAVE_DIR"] = str(shared_save)
    return LaunchProfile(engine=str(engine), project=pack, bridge_dir=str(data_dir / "bridge"),
                         environment=env, engine_args=["--max-fps", "60"],
                         native_autoplay=native_debug,
                         game_args=["--debug-ui"] if native_debug else [])


def run_window(data_dir, mode, profile):
    import tkinter as tk
    from tkinter import messagebox

    from .app import Debugger

    root = tk.Tk()
    if mode == "play":
        root.withdraw()
    app = Debugger(root, profile, "release", save_root=data_dir / "mod_saves",
                   api_path=data_dir / "api_settings.json", allow_mock=mode == "debug")
    locale = normalize_locale(os.environ.get("LLM_MOD_UI_LANGUAGE"))
    app.toggle_game()
    if app.channel is None:
        messagebox.showerror(t("日志 Mod", locale), t(app.status.get(), locale), parent=root)
        app.close()
        return 1

    if mode == "play":
        def monitor_game():
            if app.channel.process.poll() is None:
                root.after(400, monitor_game)
            else:
                if not app.ready:
                    messagebox.showerror(t("日志 Mod", locale),
                                         t("游戏启动失败。查看 {path}", locale, path=app.channel.directory / "stdout.log"),
                                         parent=root)
                app.close()

        root.after(400, monitor_game)
    root.mainloop()
    return 0


def verify_title(profile, root):
    from .verify_event_hook import wait_for

    root.mkdir(parents=True, exist_ok=True)
    directory = Path(mkdtemp(prefix="native-title-", dir=root))
    environment = dict(profile.environment)
    environment.pop("LLM_MOD_SAVE_DIR", None)
    for name in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP"):
        folder = directory / name.lower()
        folder.mkdir()
        environment[name] = str(folder)
    channel = start_test_game(replace(profile, headless=True, environment=environment,
                                      bridge_dir=str(directory / "bridge")))
    try:
        hook = channel.event_hook()
        wait_for(lambda: (hook.directory / "observer_ready.json").is_file())
        request = hook.request_snapshot()

        def report():
            snapshot = hook.snapshot_response()
            return snapshot if snapshot and snapshot.get("request_id") == request else None

        snapshot = wait_for(report, timeout=5)
        assert snapshot["title_visible"], f"正式启动没有显示标题界面。\n{channel.read_stdout()}"
        assert not (channel.directory / "result.json").exists(), channel.read_stdout()
        assert "ERROR:" not in channel.read_stdout(), channel.read_stdout()
        return {"native_title_visible": True, "native_autoplay": False}
    finally:
        channel.stop()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("play", "debug"), required=True)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    data_dir = args.data.resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    try:
        profile = profile_for(data_dir, args.mode)
        if args.verify:
            from tkinter import Tcl
            from .verify_game_log import verify

            profile = replace(profile, game_args=[*profile.game_args, "--lang=zh_CN"])
            tcl_version = Tcl().eval("info patchlevel")
            root = data_dir / "verification"
            title = verify_title(profile, root) if args.mode == "play" else {}
            result = {**verify(profile, root=root), **title}
            result.update(mode=args.mode, tcl_version=tcl_version, game_args=profile.game_args)
            (data_dir / f"verify-{args.mode}.json").write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            return 0
        return run_window(data_dir, args.mode, profile)
    except (OSError, ValueError, RuntimeError, AssertionError) as exc:
        (data_dir / f"start-{args.mode}-error.log").write_text(traceback.format_exc(), encoding="utf-8")
        if not args.verify:
            from tkinter import messagebox
            locale = normalize_locale(os.environ.get("LLM_MOD_UI_LANGUAGE"))
            messagebox.showerror(t("日志 Mod", locale), t(str(exc), locale))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
