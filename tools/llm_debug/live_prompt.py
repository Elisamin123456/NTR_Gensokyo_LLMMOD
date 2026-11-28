"""Run a captured event through the prompt files owned by one Mod save."""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import tempfile

from .event_hook import EventHookReader, split_event
from .character_memory import CharacterMemory, accept, remove_reply, stage, stage_background
from .custom_prompt import EMPTY as EMPTY_CUSTOM, CustomPrompt
from .json_protocol import parse_json
from .prompt_debug import load_character_catalog
from .model_prompt import build_model_prompt
from .prompt_interpreter import interpret_hook, interpret_response, sample_response
from .prompt_scheduler import MODULE_ORDER, compact_json, hook_blocks
from .role_context import HERO_NAMES, role_blocks


SAVE_ROOT = Path(__file__).resolve().parent / ".local" / "mod_saves"
DEFAULT_SAVE_ID = "debug"
HOOK_BLOCKS = ("event", "state", "output_format")
SESSION_BLOCKS = (*HOOK_BLOCKS, "memory", "input")


def save_directory(root, save_id):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", save_id):
        raise ValueError("存档 ID 使用小写字母、数字、短横线或下划线，首字符为字母或数字")
    return Path(root) / ("save-" + save_id)


def _replace_text(path, text):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(text.encode("utf-8"))
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _read(path):
    return parse_json(path.read_text(encoding="utf-8-sig"))


def _seal_checkpoint(path, data):
    """Publish only a complete snapshot, and never replace a prior revision."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(compact_json(data).encode("utf-8"))
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.link(temporary, path)
    except FileExistsError:
        pass
    finally:
        temporary.unlink(missing_ok=True)


def _turn_file(directory, event_id, attempt=0):
    suffix = f"-{attempt}" if attempt else ""
    return directory / ("reply-" + hashlib.sha256(event_id.encode("utf-8")).hexdigest() + suffix + ".json")


def _empty_blocks(state):
    at = {key: state[key] for key in ("day", "slot", "ap") if key in state}
    return {"event": {}, "state": {"at": at} if at else {}, "output_format": {}, "memory": [], "memory_events": []}


def _accepted(before, sources):
    replies = [{"角色": row["角色"], "正文": row["正文"]} for row in before["角色回复"]
               if row["source"] in sources]
    return {"玩家说": before["玩家说"], "角色回复": replies} if replies else None


def _native_sources(staged, replaced=()):
    return {row["source"] for entry in staged.values() for row in entry["replies"]} - set(replaced)


def _memory_events(blocks):
    events = blocks.get("memory_events", [])
    return list(events) if len(events) == len(blocks["memory"]) else [None] * len(blocks["memory"])


def _remove_history(history, events, event_id):
    if event_id in events:
        index = events.index(event_id)
        del events[index]
        del history[index]


@dataclass(frozen=True)
class LiveTurn:
    save_id: str
    parts: dict
    payload: str
    response: dict | None
    result: dict


class SavePromptScheduler:
    def __init__(self, root, save_id, *, catalog=None, locale="zh_CN", model=None, allow_mock=False):
        self.save_id = save_id
        self.catalog = load_character_catalog(locale=locale) if catalog is None else catalog
        self.model = model
        self.allow_mock = allow_mock
        self.memory_epoch = 0
        self.directory = save_directory(root, save_id)
        self.custom_prompt = CustomPrompt(self.directory / "custom_prompt.json")
        self.start_session()

    def start_session(self):
        root = self.directory / "sessions"
        root.mkdir(parents=True, exist_ok=True)
        self.session_dir = Path(tempfile.mkdtemp(prefix="run-", dir=root))
        self.blocks_dir = self.session_dir / "prompt"
        self.blocks_dir.mkdir()
        self.character_memory = CharacterMemory(self.session_dir / "characters")
        for name in MODULE_ORDER:
            if name not in SESSION_BLOCKS:
                _replace_text(self.blocks_dir / f"{name}.json", '""')
        self.restore("", {})

    def bind(self, hook):
        _replace_text(self.session_dir / "bridge.json", compact_json({"events_dir": str(hook.directory.resolve())}))

    def read_blocks(self):
        return {name: _read(self.blocks_dir / f"{name}.json") for name in MODULE_ORDER}

    def _checkpoint_path(self, key):
        if not re.fullmatch(r"[0-9a-f]{64}", key):
            raise ValueError("无效的原作存档版本")
        return self.directory / "checkpoints" / f"{key}.json"

    def checkpoint(self, key):
        blocks = {name: _read(self.blocks_dir / f"{name}.json") for name in HOOK_BLOCKS}
        blocks["memory"] = self.history
        blocks["memory_events"] = self.history_events
        blocks["character_memory"] = self.character_memory.snapshot()
        _seal_checkpoint(self._checkpoint_path(key), {"version": 1, "save_key": key, "blocks": blocks})

    def _load_checkpoint(self, key, seen):
        if not key or key in seen:
            return None
        try:
            path = self._checkpoint_path(key)
            data = _read(path)
            contents = data["blocks"]
            memory = contents["memory"]
            if (data["version"] == 1 and data["save_key"] == key and
                    all(isinstance(contents[name], dict) for name in HOOK_BLOCKS) and
                    isinstance(memory, list) and all(_dialogue_row(item) for item in memory)):
                return contents
        except (OSError, ValueError, KeyError, TypeError):
            pass
        # The game can save and exit before the Python poll sees the checkpoint.
        # Recover only up to a matching native marker, never from the last live memory file.
        matches = []
        for marker in (self.directory / "sessions").glob("run-*/bridge.json"):
            try:
                records, _ = EventHookReader(Path(_read(marker)["events_dir"])).read_timeline()
                cut = next((i for i, item in enumerate(records)
                            if item.get("record_type") == "checkpoint" and item.get("key") == key), None)
                if cut is not None:
                    matches.append((marker.parent, records[:cut]))
            except (OSError, ValueError, KeyError, TypeError):
                continue
        if len(matches) != 1:
            return None
        directory, records = matches[0]
        blocks = {**_empty_blocks({}), "character_memory": {}}
        observed = {}
        for record in records:
            kind = record.get("record_type")
            if kind == "restore":
                prior = self._load_checkpoint(record["key"], seen | {key}) or _empty_blocks(record["state"])
                blocks = {**prior, "memory_events": _memory_events(prior),
                          "character_memory": prior.get("character_memory", {})}
                observed.clear()
            elif kind == "regenerate" and record["event_id"] in observed:
                event_id = record["event_id"]
                if record["attempt"] != observed[event_id][0] + 1:
                    continue
                _remove_history(blocks["memory"], blocks["memory_events"], event_id)
                list(remove_reply(blocks["character_memory"], event_id, self._character_names()))
                observed[event_id] = (record["attempt"], False)
            elif kind == "reply_applied" and observed.get(record["event_id"]) == (record.get("attempt", 0), False):
                event_id = record["event_id"]
                attempt = record.get("attempt", 0)
                observed[event_id] = (attempt, True)
                try:
                    staged = _read(_turn_file(directory, event_id, attempt))
                    row = _accepted(staged, record["sources"])
                    if row and _dialogue_row(row):
                        blocks["memory"].append(row)
                        blocks["memory_events"].append(event_id)
                        list(accept(blocks["character_memory"], staged.get("角色记忆", {}), record["sources"]))
                    native = staged.get("原作角色记忆", {})
                    list(accept(blocks["character_memory"], native, _native_sources(native, record["sources"])))
                except (OSError, ValueError, KeyError, TypeError):
                    continue
            elif not kind:
                observed[record["event_id"]] = (0, False)
                event = interpret_hook(split_event(record), self.catalog,
                                       replace_log=bool(record.get("player_input", "").strip()))
                for staged, sources in stage_background(event, record, self.catalog):
                    list(accept(blocks["character_memory"], staged, sources))
                generated = hook_blocks(event, record.get("player_input", ""))
                blocks.update({name: {**generated[name], "event_id": record["event_id"]} for name in HOOK_BLOCKS})
                if not record.get("replace_requested"):
                    original = stage(event)
                    list(accept(blocks["character_memory"], original, _native_sources(original)))
        _seal_checkpoint(self._checkpoint_path(key), {"version": 1, "save_key": key, "blocks": blocks})
        return blocks

    def restore(self, key, state):
        self.memory_epoch += 1
        self.pending = {}
        self.history = []
        self.day = int(state.get("day", 1))
        self.closed_through = self.day - 1
        self.summary_attempted = set()
        try:
            prior = self._load_checkpoint(key, set())
        except (OSError, ValueError, KeyError, TypeError):
            prior = None
        self.history = prior["memory"] if prior else []
        self.history_events = _memory_events(prior) if prior else []
        blocks = prior or _empty_blocks(state)
        self.character_memory.restore(blocks.get("character_memory", {}))
        for name in SESSION_BLOCKS:
            _replace_text(self.blocks_dir / f"{name}.json", compact_json("" if name == "input" else blocks[name]))
        for name in ("system", "character"):
            _replace_text(self.blocks_dir / f"{name}.json", '""')
        # The new session starts with no captured event.
        for name in ("latest_prompt.json", "latest_result.json"):
            _replace_text(self.session_dir / name, "null")

    def acknowledge(self, event_id, sources, attempt=0):
        turn = self.pending.get(event_id)
        if turn and turn.get("attempt", 0) == attempt:
            del self.pending[event_id]
            row = _accepted(turn, sources)
            if row:
                self.history.append(row)
                self.history_events.append(event_id)
                _replace_text(self.blocks_dir / "memory.json", compact_json(self.history))
                self.character_memory.append(turn.get("角色记忆", {}), sources)
            native = turn.get("原作角色记忆", {})
            self.character_memory.append(native, _native_sources(native, sources))

    def control(self, record):
        kind = record["record_type"]
        if kind == "checkpoint":
            self.checkpoint(record["key"])
        elif kind == "restore":
            self.restore(record["key"], record["state"])
        elif kind == "reply_applied":
            self.acknowledge(record["event_id"], record["sources"], record.get("attempt", 0))

    def completed_days(self, record=None):
        if record is None:
            return self.closed_through
        day = int(record["state_after"].get("day", self.day))
        return day if record["event"]["kind"] == "game_over" else day - 1

    def summary_due(self, record=None):
        excluded = self.summary_attempted | {item["day"] for item in self.pending.values() if "day" in item}
        return self.character_memory.due(self.completed_days(record), excluded)

    def summarize_days(self, api_client):
        failures = []
        names = self._character_names()
        for day, actors in sorted(self.summary_due().items()):
            self.summary_attempted.add(day)
            try:
                self.character_memory.summarize_day(day, actors, names, api_client.summarize_day)
            except (OSError, ValueError) as exc:
                failures.append(f"第{day}天：{exc}")
        return "\n".join(failures)

    def _character_names(self):
        return {actor: self.catalog.get(actor, {}).get("profile", {}).get("name") or name
                for actor, name in HERO_NAMES.items()}

    def custom_values(self, actor):
        if actor != "global" and actor not in HERO_NAMES:
            raise ValueError("未知的自定义配置页面")
        values = {"actor": actor, **self.custom_prompt.sections().get(actor, EMPTY_CUSTOM)}
        if actor in HERO_NAMES:
            name = self.catalog.get(actor, {}).get("profile", {}).get("name") or HERO_NAMES[actor]
            values["memory"] = self.character_memory.current(actor, name, self.day)
            values["revision"] = hashlib.sha256(compact_json([self.session_dir.name, self.memory_epoch, self.day, values["memory"]])
                                                .encode("utf-8")).hexdigest()
        return values

    def save_custom(self, request):
        actor = request["actor"]
        current = self.custom_values(actor)
        if actor in HERO_NAMES and request.get("revision") != current["revision"]:
            raise ValueError("当前记忆已更新，重新打开此页后再保存。")
        if actor in HERO_NAMES and request["memory"] != current["memory"]:
            name = self.catalog.get(actor, {}).get("profile", {}).get("name") or HERO_NAMES[actor]
            self.character_memory.edit(actor, name, self.day, request["memory"])
        self.custom_prompt.set(actor, request["prefix"], request["suffix"])
        return self.custom_values(actor)

    def capture(self, record, *, enabled=False, raw_input="", api_client=None):
        parts = split_event(record)
        self.day = int(record["state_after"].get("day", self.day))
        self.closed_through = max(self.closed_through, self.completed_days(record))
        active = enabled and bool(raw_input.strip())
        event = interpret_hook(parts, self.catalog, replace_log=active)
        event_id = event.event["event_id"]
        generated = hook_blocks(event, raw_input)
        for name in HOOK_BLOCKS:
            data = {**generated[name], "event_id": event_id}
            _replace_text(self.blocks_dir / f"{name}.json", compact_json(data))
        _replace_text(self.blocks_dir / "input.json", compact_json(generated["input"]))

        profiles = role_blocks(event, record)
        for name, text in profiles.items():
            _replace_text(self.blocks_dir / f"{name}.json", compact_json(text))
        for staged, sources in stage_background(event, record, self.catalog):
            self.character_memory.append(staged, sources)
        summary_error = self.summarize_days(api_client) if api_client else ""
        blocks = self._prompt_blocks(event, generated, profiles)
        for name in ("pre_input", "post_input"):
            _replace_text(self.blocks_dir / f"{name}.json", compact_json(blocks[name]))
        payload = build_model_prompt(event, blocks)
        return self._complete(record, parts, event, payload, raw_input.strip(), active, api_client,
                              summary_error=summary_error)

    def _prompt_blocks(self, event, generated, profiles):
        return {**self.read_blocks(), **generated, **profiles, "memory": self.character_memory.prompt(event),
                **self.custom_prompt.around(event)}

    def regenerate(self, record, previous, request, *, enabled=True, api_client=None):
        self.discard_reply(request["event_id"])
        parts = split_event(record) if isinstance(previous, dict) else previous.parts
        event = interpret_hook(parts, self.catalog, replace_log=True)
        text = record["player_input"].strip()
        if isinstance(previous, dict):
            blocks = self._prompt_blocks(event, hook_blocks(event, text), role_blocks(event, record))
            payload = build_model_prompt(event, blocks)
        else:
            payload = previous.payload
        return self._complete(record, parts, event, payload, text, enabled, api_client, attempt=request["attempt"])

    def discard_reply(self, event_id):
        _remove_history(self.history, self.history_events, event_id)
        self.character_memory.remove_reply(event_id, self._character_names())
        _replace_text(self.blocks_dir / "memory.json", compact_json(self.history))

    def _complete(self, record, parts, event, payload, text, active, api_client, *,
                  summary_error="", attempt=0):
        _replace_text(self.session_dir / "latest_prompt.json", payload)
        event_id = event.event["event_id"]
        response = None
        result = {"rendered_log": parts["event"]["log_segments"]}
        if active:
            try:
                if api_client is not None:
                    raw = api_client.reply(event, payload, ())
                elif self.model is not None:
                    raw = self.model(payload)
                elif self.allow_mock:
                    raw = compact_json(sample_response(event))
                else:
                    raise ValueError("请在「LLM API」设置中连接并选择模型")
                result = interpret_response(event, raw)
                response = parse_json(raw)
            except (OSError, ValueError) as exc:
                result["error"] = str(exc)
            segments = result["log_output"]["segments"] if response and api_client is not None else []
        else:
            segments = []
        native = stage(event, text)
        if record.get("replace_requested") or segments:
            for entry in native.values():
                entry["fallback_event_id"] = event_id
            self.pending[event_id] = {"玩家说": text, "day": int(record["state_after"].get("day", self.day)),
                                     "attempt": attempt, "角色记忆": stage(event, text, response) if segments else {},
                                     "原作角色记忆": native,
                                     "角色回复": [{"角色": row["speaker_id"], "正文": row["text"],
                                                 "source": row["source_log_id"].split("#", 1)[0]}
                                                  for row in segments]}
            _replace_text(_turn_file(self.session_dir, event_id, attempt), compact_json(self.pending[event_id]))
        else:
            self.character_memory.append(native, _native_sources(native))
        if summary_error:
            result["memory_summary_error"] = summary_error
        result = {"save_id": self.save_id, "event_id": event_id, "mod_enabled": bool(response),
                  "api": active and api_client is not None, **result}
        if attempt:
            result["attempt"] = attempt
        _replace_text(self.session_dir / "latest_result.json", compact_json(result))
        return LiveTurn(self.save_id, parts, payload, response, result)


def _dialogue_row(item):
    return (isinstance(item, dict) and set(item) == {"玩家说", "角色回复"} and
            isinstance(item["玩家说"], str) and isinstance(item["角色回复"], list) and all(
                isinstance(row, dict) and set(row) == {"角色", "正文"} and
                all(isinstance(value, str) for value in row.values()) for row in item["角色回复"]))
