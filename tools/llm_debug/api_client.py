"""Shared local settings and an OpenAI-compatible HTTP client."""
from contextvars import ContextVar
from dataclasses import asdict, dataclass, replace
from http.client import HTTPException
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .i18n import language_preference, normalize_locale, t
from .prompt_interpreter import ACTION_START, FORMAT_TAG, log_slots
from .prompt_scheduler import compact_json


_CHAT_LOCALE = ContextVar("llm_chat_locale", default=None)
API_PATH = Path(__file__).resolve().parent / ".local" / "api_settings.json"
THINK = re.compile(r"<think\b[^>]*>.*?(?:</think\s*>|\Z)", re.I | re.S)
FENCE = re.compile(r"```(?:(?:json|text|plaintext|markdown)(?=[\s\[{]))?", re.I)
QUOTE = re.compile(r'「([^」]*)」|“([^”]*)”|"([^"]*)"|『([^』]*)』')
LIST_MARK = re.compile(r"^(?:[-*+]\s+|\d+[.)、]\s*)")
ACTION_LINE = re.compile(r"^(?:(?:动作|Action)\s*[：:]\s*(.+)|[（(](.+)[）)]|\*(.+)\*)$")


def write_json(path, data):
    write_text(path, compact_json(data))


def write_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        stream.write(text.encode("utf-8"))
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


@dataclass(frozen=True)
class APISettings:
    address: str = ""
    api_key: str = ""
    model: str = ""
    call_api: bool = False
    models: tuple[str, ...] = ()
    secondary_address: str = ""
    secondary_api_key: str = ""
    secondary_model: str = ""
    secondary_models: tuple[str, ...] = ()
    ui_language: str = "auto"

    @classmethod
    def load(cls, path=API_PATH):
        if not path.is_file():
            return cls()
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(data["address"], data["api_key"], data["model"], data["call_api"], tuple(data["models"]),
                   data.get("secondary_address", ""), data.get("secondary_api_key", ""),
                   data.get("secondary_model", ""), tuple(data.get("secondary_models", ())),
                   language_preference(data.get("ui_language")))

    def save(self, path=API_PATH):
        write_json(path, asdict(self))

    def for_secondary(self) -> "APISettings":
        address = self.secondary_address.strip()
        model = self.secondary_model.strip()
        if address:
            if not model and self.model.strip() in self.secondary_models:
                model = self.model.strip()
            return replace(self, address=address, api_key=self.secondary_api_key,
                           model=model, models=self.secondary_models)
        return replace(self, model=model or self.model, models=self.secondary_models or self.models)

    def url(self, resource, locale="zh_CN"):
        address = urlsplit(self.address.strip())
        if address.scheme not in ("http", "https") or not address.hostname or address.username or address.password:
            raise ValueError(t("接口地址应为 HTTP 或 HTTPS 基址", locale))
        path = address.path.rstrip("/")
        for suffix in ("/chat/completions", "/models"):
            if path.endswith(suffix):
                path = path[:-len(suffix)]
                break
        return urlunsplit((address.scheme, address.netloc, (path or "/v1") + "/" + resource, "", ""))


class APIError(ValueError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class APIClient:
    def __init__(self, settings, *, role="primary", on_usage=None, locale="zh_CN"):
        self.settings = settings
        self.role = role
        self.locale = normalize_locale(locale)
        self.on_usage = on_usage
        self.last_usage = None

    def secondary_client(self) -> "APIClient":
        return APIClient(self.settings.for_secondary(), role="secondary", on_usage=self.on_usage, locale=self.locale)

    @property
    def _request_locale(self):
        return _CHAT_LOCALE.get() or self.locale

    def _chat_in_locale(self, locale, messages, response_format=None):
        token = _CHAT_LOCALE.set(normalize_locale(locale))
        try:
            return self.chat(messages, response_format) if response_format else self.chat(messages)
        finally:
            _CHAT_LOCALE.reset(token)

    def _request(self, resource, data=None):
        headers = {"Accept": "application/json"}
        if self.settings.api_key:
            if any(mark in self.settings.api_key for mark in "\r\n"):
                raise APIError(t("API Key 应为单行文本", self._request_locale))
            headers["Authorization"] = "Bearer " + self.settings.api_key
        body = None
        if data is not None:
            headers["Content-Type"] = "application/json"
            body = compact_json(data).encode("utf-8")
        try:
            request = Request(self.settings.url(resource, self._request_locale), data=body, headers=headers)
            with build_opener(_NoRedirect()).open(request, timeout=18) as response:
                return json.load(response)
        except HTTPError as exc:
            raise APIError(t("接口返回 HTTP {code}", self._request_locale, code=exc.code), exc.code) from None
        except (OSError, HTTPException) as exc:
            raise APIError(t("无法连接 API 或等待回复超时", self._request_locale)) from exc
        except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
            raise APIError(t("API 返回的内容不是有效 JSON", self._request_locale)) from exc

    def connect(self):
        data = self._request("models")
        if not isinstance(data, dict):
            raise APIError(t("接口未返回可用模型", self._request_locale))
        models = tuple(sorted({item["id"] for item in data.get("data", ())
                               if isinstance(item, dict) and isinstance(item.get("id"), str)}))
        if not models:
            raise APIError(t("接口未返回可用模型", self._request_locale))
        return replace(self.settings, models=models,
                       model=self.settings.model if self.settings.model in models else models[0])

    def _validate_chat_settings(self):
        if self.role == "secondary" and self.settings.secondary_address.strip() and not self.settings.model.strip():
            raise APIError(t("请在 LLM API 设置中为次要接口选择模型", self._request_locale))
        if not self.settings.address.strip() or not self.settings.model.strip():
            raise APIError(t("请在「LLM API」设置中连接并选择模型", self._request_locale))

    def chat(self, messages, response_format=None):
        self.last_usage = None
        self._validate_chat_settings()
        body = {"model": self.settings.model, "messages": messages}
        if response_format:
            body["response_format"] = response_format
        reply = self._request("chat/completions", body)
        usage = reply.get("usage") if isinstance(reply, dict) else None
        if isinstance(usage, dict):
            counts = {key: usage[key] if type(usage.get(key)) is int else None
                      for key in ("prompt_tokens", "completion_tokens", "total_tokens")}
            if counts["total_tokens"] is None and None not in (counts["prompt_tokens"], counts["completion_tokens"]):
                counts["total_tokens"] = counts["prompt_tokens"] + counts["completion_tokens"]
            self.last_usage = {"role": self.role, "model": self.settings.model, **counts}
            if self.on_usage is not None:
                self.on_usage(self.last_usage)
        try:
            content = reply["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise APIError(t("API 未返回对话正文", self._request_locale)) from None
        if isinstance(content, list):
            content = "\n".join(part["text"] for part in content
                                if isinstance(part, dict) and isinstance(part.get("text"), str))
        if not isinstance(content, str) or not content.strip():
            raise APIError(t("API 返回了空回复", self._request_locale))
        return content.strip()

    def reply(self, event, payload, recent, locale="zh_CN"):
        english = normalize_locale(locale) == "en"
        messages = [*recent, {"role": "user", "content": payload}]
        slots = log_slots(event)
        fields = {"action": {"type": "string", "description": "Your action in the log." if english else "你在日志中呈现的动作。"},
                  "dialogue": {"type": "string", "description": "What you say to the player." if english else "你对玩家说的话。"}}
        row_schema = {"type": "object", "properties": fields, "required": list(fields),
                      "additionalProperties": False}
        schema = {"type": "object", "properties": {"log_output": {"type": "array", "items": row_schema}},
                  "required": ["log_output"], "additionalProperties": False}
        content = self._structured_chat(messages, "roleplay_log", schema, locale)
        rows = _reply_rows(content, slots, locale)
        return compact_json({"log_output": rows, "system_dispatch": {}})

    def summarize_day(self, day, memory, instruction, locale="zh_CN"):
        if not memory:
            return {}
        aliases = {actor: (notes.strip().splitlines()[0].rstrip("：:"),) if notes.strip() else ()
                   for actor, notes in memory.items()}
        heading = t("第{day}天", locale, day=day)
        text = f"{heading}\n{compact_json(memory)}\n\n{instruction}"
        result = self._named_reply("daily_memory", text, aliases, locale=locale)
        for actor in [actor for actor in memory if actor not in result]:
            # An unattributed group response cannot go into an individual journal.
            individual = f"{heading}\n{compact_json({actor: memory[actor]})}\n\n{instruction}"
            result.update(self._named_reply("daily_memory", individual, {actor: aliases[actor]}, locale=locale))
        return result

    def merge_long_term(self, actor_name, day, existing_long_term, day_summary, instruction, locale="zh_CN") -> str:
        english = normalize_locale(locale) == "en"
        if english:
            context = (f"Character: {actor_name}\nDay {day}\n"
                       f"[Existing Long-Term Memory]\n{existing_long_term}\n\n[Daily Summary]\n{day_summary}")
            aliases = ("Long-Term Memory", "Updated Long-Term Memory", "[Long-Term Memory]")
        else:
            context = (f"角色：{actor_name}\n第{day}天\n"
                       f"【原有长期记忆】\n{existing_long_term}\n\n【当日摘要】\n{day_summary}")
            aliases = ("长期记忆", "更新后的长期记忆")
        text = self._chat_in_locale(locale, [{"role": "user", "content": f"{instruction or ''}\n\n{context}"}])
        result = _named_fields(clean_model_text(text), {"long_term": aliases})
        return result.get("long_term", "").removeprefix(t("【长期记忆】", locale)).strip()

    def enrich_background(self, description, actors_context, instruction, locale="zh_CN") -> dict[str, str]:
        aliases = {actor: (context.get("name", ""),) if isinstance(context, dict) else ()
                   for actor, context in actors_context.items()}
        if not aliases:
            return {}
        if normalize_locale(locale) == "en":
            text = (f"{instruction}\n\nOff-screen interaction: {description}\nParticipants: {compact_json(actors_context)}\n"
                    "Write one or two first-person sentences in English for each participant.")
        else:
            text = (f"{instruction}\n\n幕后互动：{description}\n参与者：{compact_json(actors_context)}\n"
                    "每位参与者用第一人称写一到两句记忆。")
        return self._named_reply("background_memory", text, aliases, locale=locale)

    def generate_rival_persona(self, rival_context, locale="zh_CN") -> dict:
        if normalize_locale(locale) == "en":
            from .role_context import character_context
            rival_context = character_context(rival_context, locale)
            aliases = {"bio": ("Biography", "Bio"), "speech_style": ("Speech Style", "Voice"),
                       "relationship_guide": ("Relationship Guide",)}
            instruction = ("Using the rival's in-game personality and current circumstances, write a brief biography, "
                           "speech style, and relationship guide in natural English.")
        else:
            aliases = {"bio": ("人物简介", "简介"), "speech_style": ("说话风格", "口吻"),
                       "relationship_guide": ("关系阶段行为指引", "关系指引")}
            instruction = "依据以下对手的原作性格和当前状态，生成简短的人物简介、说话风格和关系阶段行为指引。"
        result = self._named_reply("rival_persona", f"{instruction}\n{compact_json(rival_context)}",
                                   aliases, plain_key="bio", locale=locale)
        return {key: result.get(key, "") for key in aliases}

    def _named_reply(self, name, text, aliases, *, plain_key=None, locale="zh_CN"):
        if normalize_locale(locale) == "en":
            keys = ", ".join(aliases)
            instruction = (f"Return a JSON object with these keys: {keys}. Each value must be a string. "
                           "For a plain-text answer, start each section with its key followed by a colon.")
        else:
            keys = "、".join(aliases)
            instruction = (f"请返回 JSON 对象，键为 {keys}，值为正文字符串。"
                           "若以纯文本回复，请逐段使用「键：正文」的格式。")
        messages = [{"role": "user", "content": f"{text}\n\n{instruction}"}]
        schema = {"type": "object", "properties": {key: {"type": "string"} for key in aliases},
                  "required": list(aliases), "additionalProperties": False}
        content = self._structured_chat(messages, name, schema, locale)
        return _named_fields(content, aliases, plain_key=plain_key)

    def _structured_chat(self, messages, name, schema, locale="zh_CN"):
        response_format = {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}}
        try:
            text = self._chat_in_locale(locale, messages, response_format)
        except APIError as exc:
            invalid_json = exc.status is None and str(exc) == t("API 返回的内容不是有效 JSON", locale)
            if exc.status not in (400, 404, 422, 501) and not invalid_json:
                raise
            text = self._chat_in_locale(locale, messages)
        content = clean_model_text(text)
        if not content:
            raise APIError(t("API 返回了空回复", locale))
        return content


def clean_model_text(text):
    """Keep the visible answer from reasoning models and fenced responses."""
    return FENCE.sub("", THINK.sub("", text)).strip(" \t\r\n\ufeff")


def _json_value(text):
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        decoder = json.JSONDecoder()
        for start in re.finditer(r"(?m)^[ \t]*(?=[\[{])", text):
            try:
                return decoder.raw_decode(text, start.end())[0]
            except (ValueError, RecursionError):
                continue
        return None


def _named_fields(text, aliases, *, plain_key=None):
    keys = {alias: key for key, names in aliases.items() for alias in (key, *names) if alias}
    value = _json_value(text)
    if isinstance(value, dict):
        return {keys[key]: content for key, raw in value.items() if key in keys
                and isinstance(raw, str) and (content := clean_model_text(raw))}
    if len(aliases) == 1:
        plain_key = next(iter(aliases))
    if isinstance(value, str):
        text = clean_model_text(value)
    sections = {}
    current = None
    labels = "|".join(re.escape(key) for key in sorted(keys, key=len, reverse=True))
    header = re.compile(rf"^(?:#+\s*)?[【「\"']?(?P<key>{labels})[】」\"']?(?:\s*[：:]\s*(?P<body>.*))?$")
    for line in text.splitlines():
        line = LIST_MARK.sub("", line.strip()).replace("**", "")
        if match := header.fullmatch(line):
            current = keys[match["key"]]
            body = match["body"] or ""
            if line.startswith("「"):
                body = body.removesuffix("」")
            sections.setdefault(current, []).append(body)
        elif current is not None:
            sections[current].append(line)
    if sections:
        return {key: content for key, lines in sections.items() if (content := "\n".join(lines).strip())}
    return {plain_key: text} if plain_key and text else {}


def _log_text(value):
    return FORMAT_TAG.sub("", clean_model_text(value)).strip() if isinstance(value, str) else ""


def _reply_rows(content, slots, locale="zh_CN"):
    value = _json_value(content)
    if isinstance(value, dict) and "error" in value and not any(key in value for key in ("log_output", "dialogue", "action")):
        err = value["error"]
        message = err.get("message", str(err)) if isinstance(err, dict) else str(err)
        raise APIError(t("API 返回错误：{message}", locale, message=message))
    structured = isinstance(value, list) or (
        isinstance(value, dict) and any(key in value for key in ("log_output", "dialogue", "action"))
    )
    if isinstance(value, dict):
        value = value.get("log_output", value)
    candidates = value if isinstance(value, list) else [value]
    rows = []
    for row in candidates:
        if isinstance(row, dict):
            dialogue, action = (_log_text(row.get(key)) for key in ("dialogue", "action"))
            if dialogue or action:
                entry = {"dialogue": dialogue, "action": action}
                if isinstance(row.get("speaker"), str) and row["speaker"].strip():
                    entry["_speaker"] = row["speaker"].strip()
                rows.append(entry)
        elif isinstance(row, str):
            rows.extend(_plain_rows(_log_text(row), slots))
    if not slots:
        return []
    if not rows and not structured:
        rows = _plain_rows(_log_text(content), slots)
    if not rows:
        raise APIError(t("API 返回了空回复", locale))
    distinct_speakers = {slot.name for slot in slots if slot.name}
    if len(distinct_speakers) > 1 and any("_speaker" in row for row in rows):
        by_speaker = {}
        unnamed = []
        for row in rows:
            clean = {"dialogue": row["dialogue"], "action": row["action"]}
            speaker = row.get("_speaker")
            if speaker:
                by_speaker.setdefault(speaker, []).append(clean)
            else:
                unnamed.append(clean)
        aligned = []
        for slot in slots:
            bucket = by_speaker.get(slot.name)
            if bucket:
                aligned.append(bucket.pop(0))
            elif unnamed:
                aligned.append(unnamed.pop(0))
            else:
                raise APIError(t("API 回复缺少「{name}」的对白", locale, name=slot.name))
        leftovers = [*unnamed, *(item for items in by_speaker.values() for item in items)]
        if leftovers:
            tail = aligned[-1]
            for key in ("dialogue", "action"):
                tail[key] = "\n".join(part for part in (tail[key], *(row[key] for row in leftovers)) if part)
        return aligned
    clean_rows = [{"dialogue": row["dialogue"], "action": row["action"]} for row in rows]
    count = len(slots)
    if len(clean_rows) > count:
        tail = {key: "\n".join(row[key] for row in clean_rows[count - 1:] if row[key])
                for key in ("dialogue", "action")}
        return [*clean_rows[:count - 1], tail]
    return clean_rows + [clean_rows[-1]] * (count - len(clean_rows))


def _plain_rows(text, slots):
    names = "|".join(re.escape(name) for name in sorted({slot.name for slot in slots if slot.name},
                                                         key=len, reverse=True))
    prefix = re.compile(rf"^(?P<speaker>{names})(?:\s*[：:]\s*|\s+|(?=[「“\"『]))") if names else None
    before_quote = re.compile(rf"(?P<speaker>{names})\s*[：:]?\s*$") if names else None
    text = QUOTE.sub(lambda match: " ".join(match[0].splitlines()), text)
    rows = []
    explicit = False
    for line in text.splitlines():
        line = LIST_MARK.sub("", line.strip())
        if not line:
            continue
        named = prefix.match(line) if prefix else None
        speaker = named["speaker"] if named else ""
        if named:
            line = line[named.end():].strip()
        quotes = list(QUOTE.finditer(line))
        if quotes:
            leading = line[:quotes[0].start()].strip()
            quote_speaker = speaker
            for index, match in enumerate(quotes):
                dialogue = next(part for part in match.groups() if part is not None).strip().strip("'")
                following = line[match.end():quotes[index + 1].start()] if index + 1 < len(quotes) else line[match.end():]
                next_speaker = ""
                if before_quote and index + 1 < len(quotes):
                    found = before_quote.search(following)
                    if found:
                        next_speaker = found["speaker"]
                        following = following[:found.start()]
                action = " ".join(part for part in (leading, following.strip()) if part)
                if dialogue or action:
                    item = {"dialogue": dialogue, "action": action}
                    if quote_speaker:
                        item["_speaker"] = quote_speaker
                    rows.append(item)
                    explicit = True
                leading = ""
                quote_speaker = next_speaker
        elif line:
            marked_action = ACTION_LINE.fullmatch(line)
            action = bool(marked_action or ACTION_START.match(line))
            if marked_action:
                line = next(part for part in marked_action.groups() if part is not None).strip()
            if rows and not named and (explicit or action):
                key = "action" if action else "dialogue"
                rows[-1][key] = "\n".join(part for part in (rows[-1][key], line) if part)
            else:
                action_only = marked_action or (action and named)
                item = {"dialogue": "" if action_only else line, "action": line if action_only else ""}
                if speaker:
                    item["_speaker"] = speaker
                rows.append(item)
                explicit = bool(named)
    return rows
