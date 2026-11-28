import argparse
from pathlib import Path
import sys

from .game_debug import LaunchProfile
from .live_prompt import DEFAULT_SAVE_ID, SAVE_ROOT, save_directory
from .setup_runtime import LOCAL


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:2] == ["review"]:
        from .prompt_reviewer import main as review
        return review(sys.argv[2:])
    parser = argparse.ArgumentParser(description="V2 日志调试器",
                                     epilog="终端 Prompt Reviewer：python -m tools.llm_debug review --help")
    parser.add_argument("--start-game", action="store_true", default=True, help="打开工具并立即启动隔离测试游戏（默认）")
    parser.add_argument("--no-start-game", dest="start_game", action="store_false", help="只打开调试器")
    parser.add_argument("--verify", action="store_true", help="无窗口验证 Prompt 生成和原作日志回填")
    parser.add_argument("--engine", help="覆盖配置中的 Godot 路径")
    parser.add_argument("--bridge-dir", type=Path, help="覆盖测试会话的输出根目录")
    parser.add_argument("--save-id", default=DEFAULT_SAVE_ID, help="Mod 配置名；原作存档槽独立识别")
    args = parser.parse_args()
    profile = LaunchProfile.load(LOCAL / "game_debug.json")
    if args.engine:
        profile.engine = args.engine
    if args.bridge_dir:
        profile.bridge_dir = str(args.bridge_dir)
    try:
        save_directory(SAVE_ROOT, args.save_id)
    except ValueError as exc:
        parser.error(str(exc))

    if args.verify:
        from .verify_game_log import main as verify
        return verify(profile)

    import tkinter as tk
    from .app import Debugger

    root = tk.Tk()
    app = Debugger(root, profile, args.save_id)
    if args.start_game:
        root.after_idle(app.toggle_game)
    root.mainloop()


if __name__ == "__main__":
    main()
