"""Run a captured event through the prompt files owned by one Mod save."""
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import tempfile
from threading import Lock

from .api_client import APIError
from .background_activity import background_events
from .character_memory import CharacterMemory, accept, format_journal, remove_reply, stage, stage_background
from .custom_prompt import EMPTY as EMPTY_CUSTOM, CustomPrompt
from .event_hook import EventHookReader, split_event
from .i18n import normalize_locale, t
from .json_protocol import parse_json
from .model_prompt import build_model_prompt
from .persona_store import (ACTOR_LABELS, ALL_ACTORS, PERSONA_FIELDS, PersonaStore, default_config,
                            infer_trait_preset)
from .prompt_debug import load_character_catalog
from .prompt_interpreter import interpret_hook, interpret_response, sample_response
from .prompt_scheduler import MODULE_ORDER, compact_json, hook_blocks
from .role_context import character_context, role_blocks


SAVE_ROOT = Path(__file__).resolve().parent / ".local" / "mod_saves"
DEFAULT_SAVE_ID = "debug"
HOOK_BLOCKS = ("event", "state", "output_format")
SESSION_BLOCKS = (*HOOK_BLOCKS, "memory", "input")
CHECKPOINT_LOCK = Lock()
MEMORY_TIERS = ("long_term", "summaries", "today")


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


def _update_strings(target, fields, locale="zh_CN"):
    if not isinstance(fields, dict):
        raise ValueError(t("配置字段必须按名称提供", locale))
    for key in target.keys() & fields.keys():
        if not isinstance(fields[key], str):
            raise ValueError(t("{key} 必须是文本", locale, key=key))
        target[key] = fields[key]


def _seal_checkpoint(path, data):
    """Publish only a complete snapshot, and never replace a prior revision."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(compact_json(data).encode("utf-8"))
        stream.flush()
        os.fsync(stream.fileno())
    try:
        with CHECKPOINT_LOCK:
            try:
                os.link(temporary, path)
            except FileExistsError:
                pass
            except PermissionError:
                if not path.exists():
                    temporary.replace(path)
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


def _localized_call(method, locale, *args):
    return method(*args, locale="en") if locale == "en" else method(*args)


def _secondary_client(api_client):
    # A bare Mock creates arbitrary attributes on access.
    factory = getattr(api_client, "secondary_client", None) if "secondary_client" in dir(api_client) else None
    return factory() if callable(factory) else api_client


class SavePromptScheduler:
    def __init__(self, root, save_id, *, catalog=None, locale="zh_CN", model=None, allow_mock=False):
        self.save_id = save_id
        self._catalog_override = catalog
        self.locale = None
        self._raw_traits = {}
        self.model = model
        self.allow_mock = allow_mock
        self.memory_epoch = 0
        self.directory = save_directory(root, save_id)
        self.pending_background = []
        self._background_lock = Lock()
        self._token_lock = Lock()
        self._token_path = self.directory / "token_usage.json"
        self.token_stats = self._load_token_stats()
        self.active_presets: dict[str, str] = {}
        self.set_locale(locale)
        self.start_session()

    def set_locale(self, locale):
        locale = normalize_locale(locale)
        if locale == self.locale:
            return
        self.locale = locale
        self.catalog = self._catalog(locale)
        self.persona_store = PersonaStore(self.directory / "debug_config.json", locale)
        custom_name = "custom_prompt.en.json" if locale == "en" else "custom_prompt.json"
        self.custom_prompt = CustomPrompt(self.directory / custom_name)
        if hasattr(self, "character_memory"):
            self.character_memory.locale = locale
        self._update_active_presets({"heroines": self._raw_traits})

    def _catalog(self, locale):
        return self._catalog_override if self._catalog_override is not None else load_character_catalog(locale=locale)

    def _load_token_stats(self) -> dict:
        defaults = {"last_action_tokens": None, "total_tokens": 0, "primary_tokens": 0,
                    "secondary_tokens": 0, "last_background_tokens": None}
        if not self._token_path.is_file():
            return defaults
        try:
            saved = _read(self._token_path)
        except (OSError, ValueError):
            return defaults
        if not isinstance(saved, dict):
            return defaults
        for key in ("total_tokens", "primary_tokens", "secondary_tokens"):
            if type(saved.get(key)) is int and saved[key] >= 0:
                defaults[key] = saved[key]
        for key in ("last_action_tokens", "last_background_tokens"):
            if type(saved.get(key)) is int and saved[key] >= 0:
                defaults[key] = saved[key]
        return defaults

    def _save_token_stats(self):
        try:
            self._token_path.parent.mkdir(parents=True, exist_ok=True)
            _replace_text(self._token_path, compact_json(self.token_stats))
        except OSError:
            pass

    def _begin_action(self):
        with self._token_lock:
            self.token_stats["last_action_tokens"] = None

    def record_usage(self, usage: dict, *, action_scope: str = "background"):
        total = usage.get("total_tokens")
        if type(total) is not int:
            return
        with self._token_lock:
            disk = self._load_token_stats()
            for key in ("total_tokens", "primary_tokens", "secondary_tokens"):
                self.token_stats[key] = max(self.token_stats[key], disk[key])
            self.token_stats["total_tokens"] += total
            role = "secondary" if usage.get("role") == "secondary" else "primary"
            self.token_stats[f"{role}_tokens"] += total
            if action_scope == "background":
                self.token_stats["last_background_tokens"] = total
            else:
                self.token_stats["last_action_tokens"] = (self.token_stats["last_action_tokens"] or 0) + total
            self._save_token_stats()

    def token_usage(self) -> dict:
        with self._token_lock:
            return dict(self.token_stats)

    def start_session(self):
        self._hook = None
        root = self.directory / "sessions"
        root.mkdir(parents=True, exist_ok=True)
        self.session_dir = Path(tempfile.mkdtemp(prefix="run-", dir=root))
        self.blocks_dir = self.session_dir / "prompt"
        self.blocks_dir.mkdir()
        self.character_memory = CharacterMemory(self.session_dir / "characters", self.locale)
        for name in MODULE_ORDER:
            if name not in SESSION_BLOCKS:
                _replace_text(self.blocks_dir / f"{name}.json", '""')
        self.restore("", {})

    def bind(self, hook):
        self._hook = hook
        _replace_text(self.session_dir / "bridge.json", compact_json({"events_dir": str(hook.directory.resolve())}))
        self.sync_active_presets()

    def _update_active_presets(self, state):
        self._raw_traits = state.get("heroines", {})
        self.active_presets = {actor: infer_trait_preset(hero.get("traits"), self.locale) for actor, hero in self._raw_traits.items()
                               if actor in ALL_ACTORS and actor != "rival"}

    def sync_active_presets(self, hook=None):
        hook = self._hook if hook is None else hook
        if hook is None:
            return
        try:
            snapshot = hook.state()
            state = snapshot["state"]
        except (OSError, ValueError, KeyError):
            return
        if isinstance(state, dict):
            with self._background_lock:
                if snapshot.get("language"):
                    self.set_locale(snapshot["language"])
                self._update_active_presets(state)

    def active_preset(self, actor) -> str:
        return self.active_presets.get(actor) or t("默认", self.locale)

    def effective_character(self, actor) -> dict:
        return self.persona_store.effective_character(actor, self.active_preset(actor))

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
                locale = normalize_locale(record.get("language"))
                catalog = self._catalog(locale)
                event = interpret_hook(split_event(record), catalog, locale=locale,
                                       replace_log=bool(record.get("player_input", "").strip()))
                for staged, sources in stage_background(event, record, catalog, locale):
                    list(accept(blocks["character_memory"], staged, sources))
                generated = hook_blocks(event, record.get("player_input", ""), locale)
                blocks.update({name: {**generated[name], "event_id": record["event_id"]} for name in HOOK_BLOCKS})
                if not record.get("replace_requested"):
                    original = stage(event, state=record.get("state_after"), locale=locale)
                    list(accept(blocks["character_memory"], original, _native_sources(original)))
        _seal_checkpoint(self._checkpoint_path(key), {"version": 1, "save_key": key, "blocks": blocks})
        return blocks

    def restore(self, key, state):
        with self._background_lock:
            self.memory_epoch += 1
            self.pending_background.clear()
            self._update_active_presets(state)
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
        if record.get("language"):
            self.set_locale(record["language"])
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
        api_client = _secondary_client(api_client)
        failures = []
        locale = self.locale
        names = self._character_names()
        prompts = self.persona_store.load()["system_prompts"]

        def merge(_actor, name, day, existing, summary, instruction):
            return _localized_call(api_client.merge_long_term, locale, name, day, existing, summary, instruction)

        def summarize(day, notes, instruction):
            return _localized_call(api_client.summarize_day, locale, day, notes, instruction)

        for day, actors in sorted(self.summary_due().items()):
            self.summary_attempted.add(day)
            try:
                self.character_memory.summarize_day(day, actors, names, summarize,
                                                    prompts["daily_summary"], merge, prompts["long_term_merge"])
            except (OSError, ValueError) as exc:
                if "选择模型" in str(exc) or "select a model" in str(exc).casefold():
                    self.summary_attempted.discard(day)
                failures.append(f"Day {day}: {exc}" if locale == "en" else f"第{day}天：{exc}")
        return "\n".join(failures)

    def _character_names(self, locale=None):
        locale = locale or self.locale
        catalog = self.catalog if locale == self.locale else self._catalog(locale)
        return {actor: catalog.get(actor, {}).get("profile", {}).get("name") or t(name, locale)
                for actor, name in ACTOR_LABELS.items()}

    def custom_values(self, actor):
        if actor != "global" and actor not in ALL_ACTORS:
            raise ValueError(t("未知的自定义配置页面", self.locale))
        values = {"actor": actor, **self.custom_prompt.sections().get(actor, EMPTY_CUSTOM)}
        if actor == "global":
            config = self.persona_store.load()
            return {**values, **{key: config[key] for key in
                                ("background_api_mode", "auto_retry_on_error", "system_prompts")}}
        persona = self.effective_character(actor)
        values.update({key: persona[key] for key in PERSONA_FIELDS})
        if actor == "rival":
            values["personality_presets"] = persona["personality_presets"]
        values["active_preset"] = self.active_preset(actor)
        name = self._character_names()[actor]
        with self.character_memory._lock:
            day = self.day
            journal = self.character_memory.get(actor)
            values.update(self.character_memory.get_tiers(actor, name, day))
            values["memory"] = format_journal({**journal, "long_term": ""}, name, day=day, locale=self.locale)
            scope = [self.session_dir.name, self.memory_epoch]

        def revision(*parts):
            return hashlib.sha256(compact_json([*scope, *parts]).encode("utf-8")).hexdigest()

        values["revision"] = revision(day, values["memory"], values["long_term"])
        values["memory_revisions"] = {key: revision(values[key]) if key == "long_term" else revision(day, values[key])
                                      for key in MEMORY_TIERS}
        return values

    def save_custom(self, request):
        with self._background_lock, self.character_memory._lock:
            actor = request["actor"]
            current = self.custom_values(actor)
            before = self.persona_store.load()
            config = deepcopy(before)
            prefix, suffix = (request.get(key, current[key]) for key in ("prefix", "suffix"))
            if not isinstance(prefix, str) or not isinstance(suffix, str):
                raise ValueError(t("前后置词必须是文本", self.locale))
            if actor == "global":
                for key in ("background_api_mode", "auto_retry_on_error"):
                    if key in request:
                        config[key] = request[key]
                _update_strings(config["system_prompts"], request.get("system_prompts", {}), self.locale)
            else:
                # Start with the displayed persona when the first custom edit locks it.
                persona = dict(self.effective_character(actor))
                _update_strings(persona, {key: request[key] for key in PERSONA_FIELDS if key in request}, self.locale)
                if actor == "rival":
                    persona["personality_presets"] = dict(persona["personality_presets"])
                    _update_strings(persona["personality_presets"], request.get("personality_presets", {}), self.locale)
                if any(persona[key] != current[key] for key in persona.keys() & current.keys()):
                    config["characters"][actor] = persona
                    config["custom_overrides"][actor] = True
                self._save_custom_memory(actor, request, current)
            if (prefix, suffix) != (current["prefix"], current["suffix"]):
                self.custom_prompt.set(actor, prefix, suffix)
            if config != before:
                self.persona_store.save(config)
            return self.custom_values(actor)

    def _save_custom_memory(self, actor, request, current):
        tiers = {key: request[key] for key in MEMORY_TIERS if key in request and request[key] != current[key]}
        legacy = request.get("memory", current["memory"])
        edit_legacy = legacy != current["memory"] and not ("summaries" in tiers or "today" in tiers)
        if not isinstance(legacy, str) or any(not isinstance(value, str) for value in tiers.values()):
            raise ValueError(t("记忆字段必须是文本", self.locale))
        revisions = request.get("memory_revisions")
        if isinstance(revisions, dict) and not edit_legacy:
            valid = all(revisions.get(key) == current["memory_revisions"][key] for key in tiers)
        elif "revision" not in request and not (tiers or edit_legacy):
            valid = True
        else:
            valid = request.get("revision") == current["revision"]
        if not valid:
            raise ValueError(t("当前记忆已更新，重新打开此页后再保存。", self.locale))
        if edit_legacy:
            self.character_memory.edit(actor, self._character_names()[actor], self.day, legacy)
        if tiers:
            self.save_memory_tiers(actor, *(tiers.get(key) for key in MEMORY_TIERS))

    def reset_custom(self, request):
        with self._background_lock:
            actor = request["actor"]
            self.custom_values(actor)
            if actor == "global":
                config = self.persona_store.load()
                for key in ("background_api_mode", "auto_retry_on_error", "system_prompts"):
                    config[key] = default_config(self.locale)[key]
                self.persona_store.save(config)
            else:
                self.persona_store.reset(section="character", actor=actor)
            self.custom_prompt.set(actor, "", "")
            return self.custom_values(actor)

    def memory_tiers(self, actor) -> dict:
        if actor not in ALL_ACTORS:
            raise ValueError(t("未知的记忆角色", self.locale))
        return self.character_memory.get_tiers(actor, self._character_names()[actor], self.day)

    def save_memory_tiers(self, actor, long_term, summaries_text, today_text) -> None:
        if actor not in ALL_ACTORS:
            raise ValueError(t("未知的记忆角色", self.locale))
        self.character_memory.save_tiers(actor, self._character_names()[actor], self.day,
                                        long_term, summaries_text, today_text)

    def capture(self, record, *, enabled=False, raw_input="", api_client=None):
        active = enabled and bool(raw_input.strip())
        if active or record.get("replace_requested") or record.get("action_parameters", {}).get("source") in (
                "CommandBar.command_pressed", "SexScene"):
            self._begin_action()
        parts = split_event(record)
        with self._background_lock:
            if record.get("language"):
                self.set_locale(record["language"])
            self._update_active_presets(record["state_after"])
            presets = self.active_presets
            self.day = int(record["state_after"].get("day", self.day))
        self.closed_through = max(self.closed_through, self.completed_days(record))
        event = interpret_hook(parts, self.catalog, replace_log=active, locale=self.locale)
        event_id = event.event["event_id"]
        generated = hook_blocks(event, raw_input, self.locale)
        for name in HOOK_BLOCKS:
            data = {**generated[name], "event_id": event_id}
            _replace_text(self.blocks_dir / f"{name}.json", compact_json(data))
        _replace_text(self.blocks_dir / "input.json", compact_json(generated["input"]))

        for staged, sources in stage_background(event, record, self.catalog, self.locale):
            self.character_memory.append(staged, sources)
        mode = self.persona_store.load()["background_api_mode"]
        if mode != "template_only":
            activities = background_events(record, event.names, self.catalog, self.locale)
            with self._background_lock:
                self.pending_background.extend(
                    {**activity, "epoch": self.memory_epoch, "source": f"{event_id}:background-api:{index}",
                     "names": event.names, "character_context": record.get("character_context", {}),
                     "active_presets": presets, "locale": self.locale}
                    for index, activity in enumerate(activities) if mode == "all" or activity["important"]
                )
        profiles = role_blocks(event, record, self.persona_store, self.locale)
        for name, text in profiles.items():
            _replace_text(self.blocks_dir / f"{name}.json", compact_json(text))
        summary_error = self.summarize_days(api_client) if api_client is not None and not active else ""
        blocks = self._prompt_blocks(event, generated, profiles)
        for name in ("pre_input", "post_input"):
            _replace_text(self.blocks_dir / f"{name}.json", compact_json(blocks[name]))
        payload = build_model_prompt(event, blocks, self.locale)
        return self._complete(record, parts, event, payload, raw_input.strip(), active, api_client,
                              summary_error=summary_error)

    def drain_background_queue(self) -> list[dict]:
        with self._background_lock:
            events, self.pending_background = self.pending_background, []
            return events

    def enrich_background_batch(self, events, api_client) -> str:
        api_client = _secondary_client(api_client)
        failures = []
        batch_epoch = self.memory_epoch
        for activity in events:
            locale = activity.get("locale", self.locale)
            try:
                with self._background_lock:
                    epoch = activity.get("epoch", batch_epoch)
                    if epoch != self.memory_epoch:
                        continue
                    store = PersonaStore(self.directory / "debug_config.json", locale)
                    config = store.load()
                    mode = config.get("background_api_mode", "important_only")
                    if mode == "template_only" or (mode == "important_only" and not activity.get("important")):
                        continue
                    names = {**self._character_names(locale), **activity.get("names", {})}
                    snapshot = activity.get("character_context", {})
                    context = {}
                    for actor in activity["actors"]:
                        preset = activity.get("active_presets", self.active_presets).get(actor, "")
                        persona = store.effective_character(actor, preset)
                        native = character_context(snapshot.get(actor, {}), locale)
                        if actor == "rival":
                            presets = persona.pop("personality_presets", {})
                            persona["personality_guide"] = presets.get(native.get(t("性格", locale)), "")
                        elif preset:
                            native.pop(t("性格类型", locale), None)
                        context[actor] = {"name": names[actor], "persona": persona, "state": native,
                                          "long_term": self.character_memory.get_long_term(actor)}
                where = activity["time"] + activity["place"]
                description = f'第{activity["day"]}天{where}，{activity["summary"]}'
                if locale == "en":
                    setting = ", ".join(filter(None, (activity["time"], activity["place"])))
                    description = f'Day {activity["day"]}' + (f", {setting}" if setting else "") + f': {activity["summary"]}'
                replies = _localized_call(api_client.enrich_background, locale, description, context,
                                          config["system_prompts"]["background"])
                if not isinstance(replies, dict):
                    raise ValueError(t("API 未返回按角色区分的后台记忆", locale))
                source = activity.get("source") or "background-api:" + hashlib.sha256(
                    compact_json(activity).encode("utf-8")).hexdigest()
                staged = {}
                missing = []
                for actor in context:
                    text = replies.get(actor)
                    if not isinstance(text, str) or not text.strip():
                        missing.append(actor)
                        continue
                    staged[actor] = {"day": activity["day"], "time": activity["time"], "place": activity["place"],
                                     "user": names.get("pc") or t("玩家", locale), "event": "", "input": "", "locale": locale,
                                     "background_enrichment_id": source,
                                     "replies": [{"source": source, "action": text.strip(), "dialogue": ""}]}
                with self._background_lock:
                    if epoch != self.memory_epoch:
                        continue
                    self.character_memory.append(staged, (source,))
                if missing and locale == "en":
                    failures.append(f"Day {activity['day']} ({activity['kind']}): Missing background memories for {', '.join(missing)}.")
                elif missing:
                    failures.append(f"第{activity['day']}天 {activity['kind']}：缺少 {'、'.join(missing)} 的后台记忆")
            except Exception as exc:
                if locale == "en":
                    failures.append(f"Day {activity.get('day', '?')}: {exc or type(exc).__name__}")
                    continue
                failures.append(f"第{activity.get('day', '?')}天 {activity.get('kind', '后台互动')}：{exc or type(exc).__name__}")
        return "\n".join(failures)

    def _prompt_blocks(self, event, generated, profiles):
        return {**self.read_blocks(), **generated, **profiles, "memory": self.character_memory.prompt(event),
                **self.custom_prompt.around(event)}

    def regenerate(self, record, previous, request, *, enabled=True, api_client=None):
        language = request.get("language") or record.get("language")
        if language:
            self.set_locale(language)
        self._begin_action()
        self.discard_reply(request["event_id"])
        parts = previous.parts if isinstance(previous, LiveTurn) else split_event(record)
        event = interpret_hook(parts, self.catalog, replace_log=True, locale=self.locale)
        text = record["player_input"].strip()
        blocks = self._prompt_blocks(event, hook_blocks(event, text, self.locale), role_blocks(event, record, self.persona_store, self.locale))
        payload = build_model_prompt(event, blocks, self.locale)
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
                    try:
                        raw = _localized_call(api_client.reply, self.locale, event, payload, ())
                    except APIError:
                        if not self.persona_store.load()["auto_retry_on_error"]:
                            raise
                        raw = _localized_call(api_client.reply, self.locale, event, payload, ())
                elif self.model is not None:
                    raw = self.model(payload)
                elif self.allow_mock:
                    raw = compact_json(sample_response(event))
                else:
                    raise ValueError(t("请在「LLM API」设置中连接并选择模型", self.locale))
                result = interpret_response(event, raw, self.locale)
                response = parse_json(raw, self.locale)
            except Exception as exc:
                result["error"] = str(exc) or type(exc).__name__
            segments = result["log_output"]["segments"] if response and api_client is not None else []
        else:
            segments = []
        native = stage(event, text, state=record.get("state_after"), locale=self.locale)
        if record.get("replace_requested") or segments or (active and api_client is not None and "error" in result):
            for entry in native.values():
                entry["fallback_event_id"] = event_id
            self.pending[event_id] = {"玩家说": text, "day": int(record["state_after"].get("day", self.day)),
                                     "attempt": attempt,
                                     "角色记忆": stage(event, text, response, state=record.get("state_after"), locale=self.locale) if segments else {},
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
                  "api": active and api_client is not None, **result, "token_usage": self.token_usage()}
        if attempt:
            result["attempt"] = attempt
        _replace_text(self.session_dir / "latest_result.json", compact_json(result))
        return LiveTurn(self.save_id, parts, payload, response, result)


def _dialogue_row(item):
    return (isinstance(item, dict) and set(item) == {"玩家说", "角色回复"} and
            isinstance(item["玩家说"], str) and isinstance(item["角色回复"], list) and all(
                isinstance(row, dict) and set(row) == {"角色", "正文"} and
                all(isinstance(value, str) for value in row.values()) for row in item["角色回复"]))
