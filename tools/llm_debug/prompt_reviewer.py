"""Review the same prompt used by the live game."""
import argparse
from pathlib import Path
import sys

from .event_hook import EventHookReader, split_event
from .json_protocol import parse_json
from .model_prompt import build_model_prompt
from .prompt_debug import load_character_catalog
from .prompt_interpreter import interpret_hook, interpret_response, sample_response
from .prompt_scheduler import compact_json, hook_blocks
from .role_context import role_blocks


def _read_record(source, sequence):
    if source.is_dir() or source.name == "events.jsonl":
        directory = source if source.is_dir() else source.parent
        records, _ = EventHookReader(directory).read_records()
    else:
        records = [parse_json(source.read_text(encoding="utf-8-sig"))]
    for record in reversed(records):
        if sequence is None or record["sequence"] == sequence:
            return record
    raise ValueError("找不到指定的 Hook 事件")


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="查看实际的八块 Prompt",
                                     prog="python -m tools.llm_debug review")
    parser.add_argument("source", type=Path, nargs="?", help="Hook 记录或 events 目录")
    parser.add_argument("--session-dir", type=Path, help="读取该会话最新的 Prompt")
    parser.add_argument("--sequence", type=int, help="事件序号")
    parser.add_argument("--input", default="", help="本轮玩家输入")
    parser.add_argument("--locale", default="zh_CN", help="原作语言")
    parser.add_argument("--export", type=Path, help="导出 UTF-8 JSON")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--wire", action="store_true", help="原样输出请求 JSON")
    output.add_argument("--response", type=Path, help="验证并预览回复")
    output.add_argument("--sample-response", action="store_true", help="预览固定测试回复")
    args = parser.parse_args(argv)
    rendered = None
    try:
        if args.source is None:
            if args.session_dir is None:
                raise ValueError("请指定 --session-dir 或 Hook 来源")
            if args.response or args.sample_response:
                raise ValueError("预览回复需要对应的 Hook 记录")
            payload = (args.session_dir / "latest_prompt.json").read_bytes().decode("utf-8")
            if parse_json(payload) is None:
                raise ValueError("该会话还没有捕获到事件")
        else:
            record = _read_record(args.source, args.sequence)
            player_input = args.input or record.get("player_input", "")
            active = bool(player_input.strip())
            event = interpret_hook(split_event(record), load_character_catalog(locale=args.locale), replace_log=active)
            payload = build_model_prompt(event, {**hook_blocks(event, player_input), **role_blocks(event, record)})
            if active and (args.response or args.sample_response):
                raw = (args.response.read_text(encoding="utf-8-sig") if args.response
                       else compact_json(sample_response(event)))
                rendered = interpret_response(event, raw)["rendered_log"]
        if args.export:
            args.export.write_bytes(payload.encode("utf-8"))
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{exc}\n")
    if args.wire:
        sys.stdout.write(payload)
        return
    print(payload)
    if rendered is not None:
        print("\n日志预览")
        for row in rendered:
            print(row["text"])


if __name__ == "__main__":
    main()
