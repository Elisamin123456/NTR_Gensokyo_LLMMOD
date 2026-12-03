"""Read the Godot event stream and split each record into event and stats."""
import argparse
from pathlib import Path
import json
import sys
import time
import uuid


def numeric_changes(before, after, path=()):
    changes = []
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(before.keys() | after.keys()):
            changes.extend(numeric_changes(before.get(key), after.get(key), (*path, key)))
    elif isinstance(before, list) and isinstance(after, list):
        for index in range(max(len(before), len(after))):
            left = before[index] if index < len(before) else None
            right = after[index] if index < len(after) else None
            changes.extend(numeric_changes(left, right, (*path, index)))
    elif type(before) in (int, float) and type(after) in (int, float) and before != after:
        changes.append({"path": list(path), "before": before, "after": after, "delta": after - before})
    return changes


def describe_event(record: dict) -> dict:
    before, after = record["state_before"], record["state_after"]
    return {**record, "numeric_changes": numeric_changes(before, after),
            "rng_before": {k: before.get(k) for k in ("rng_seed", "rng_state")},
            "rng_after": {k: after.get(k) for k in ("rng_seed", "rng_state")}}


def numeric_stats(value):
    """Keep numeric leaves and their original paths, including list indices."""
    if type(value) in (int, float):
        return value
    if isinstance(value, dict):
        fields = {key: number for key, child in value.items()
                  if (number := numeric_stats(child)) is not None}
        return fields or None
    if isinstance(value, list):
        items = [numeric_stats(child) for child in value]
        return items if any(item is not None for item in items) else None
    return None


def split_event(record: dict) -> dict:
    before, after = record["state_before"], record["state_after"]
    progress = {key: after[key] for key in ("day", "slot", "ap") if key in after}
    leading = ("sequence", "event", "event_id", "log_segments", "action_parameters")
    event = {key: record[key] for key in leading if key in record}
    event = {"progress": progress, **event}
    event.update({key: value for key, value in record.items()
                  if key not in (*leading, "state_before", "state_after")})
    event["progress_before"] = {key: before[key] for key in progress if key in before}

    def facts(state):
        pc = state.get("pc", {})
        heroines = state.get("heroines", {})
        return {
            "room": pc.get("room"),
            "relations": {entity: hero.get("pc", {}).get("relation") for entity, hero in heroines.items()},
        }

    names = {entity: [after.get(entity, {}).get(key) for key in ("name", "short")]
             for entity in ("pc", "rival")}
    return {
        "event": event,
        "stats": {
            "event_id": record["event_id"],
            "changes": numeric_changes(before, after),
            "before": numeric_stats(before) or {},
            "after": numeric_stats(after) or {},
            "facts_before": facts(before),
            "facts_after": facts(after),
            "speaker_names": names,
        },
    }


class EventHookReader:
    def __init__(self, directory: Path):
        self.directory = Path(directory)

    def status(self) -> dict:
        return json.loads((self.directory / "observer_ready.json").read_text(encoding="utf-8"))

    def latest(self) -> dict | None:
        path = self.directory / "latest_event.json"
        record = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        return describe_event(record) if record else None

    def events(self, limit: int = 20) -> list[dict]:
        records, _ = self.read_records()
        return [describe_event(record) for record in records[-limit:]] if limit else []

    def read_records(self, offset: int = 0) -> tuple[list[dict], int]:
        records, offset = self.read_timeline(offset)
        return [record for record in records if "record_type" not in record], offset

    def read_timeline(self, offset: int = 0) -> tuple[list[dict], int]:
        """Read completed JSONL lines from this session's append-only stream."""
        path = self.directory / "events.jsonl"
        if not path.exists():
            return [], offset
        records = []
        with path.open("rb") as stream:
            stream.seek(offset)
            for line in stream:
                if not line.endswith(b"\n"):
                    break
                records.append(json.loads(line))
                offset += len(line)
        return records, offset

    def state(self) -> dict:
        return json.loads((self.directory / "latest_state.json").read_text(encoding="utf-8"))

    def _write_json(self, name, data):
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / name
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        for attempt in range(10):
            try:
                temporary.replace(path)
                return
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(0.005)

    def set_log_mode(self, enabled, call_api=False):
        self._write_json("log_mode.json", {"enabled": bool(enabled), "call_api": bool(call_api)})

    def publish_token_usage(self, usage: dict):
        self._write_json("token_usage.json", usage)

    def publish_log_reply(self, record, rendered_log, attempt=0, *, error=""):
        suffix = f"-{attempt}" if attempt else ""
        self._write_json(f'log_reply-{int(record["sequence"])}{suffix}.json', {
            "event_id": record["event_id"],
            "lines": {line["source_log_id"]: line["text"] for line in rendered_log},
            "error": error,
        })

    def request_snapshot(self) -> str:
        request_id = uuid.uuid4().hex
        self._write_json("snapshot_request.json", {"request_id": request_id})
        return request_id

    def snapshot_response(self) -> dict | None:
        path = self.directory / "snapshot_response.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="将 Hook 记录拆成 event 和 stats，每次推进输出一行 JSON")
    parser.add_argument("directory", type=Path, help="包含 events.jsonl 的目录")
    parser.add_argument("--sequence", type=int, help="仅导出指定序号")
    args = parser.parse_args()
    if not (args.directory / "events.jsonl").is_file():
        parser.error("目录中没有 events.jsonl")
    records, _ = EventHookReader(args.directory).read_records()
    for record in records:
        if args.sequence is None or record["sequence"] == args.sequence:
            print(json.dumps(split_event(record), ensure_ascii=False))


if __name__ == "__main__":
    main()
