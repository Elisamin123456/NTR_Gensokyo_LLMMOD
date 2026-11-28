"""Shared local settings and an OpenAI-compatible HTTP client."""
from dataclasses import asdict, dataclass, replace
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .prompt_interpreter import log_slots
from .prompt_scheduler import compact_json


API_PATH = Path(__file__).resolve().parent / ".local" / "api_settings.json"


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

    @classmethod
    def load(cls, path=API_PATH):
        if not path.is_file():
            return cls()
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(data["address"], data["api_key"], data["model"], data["call_api"], tuple(data["models"]))

    def save(self, path=API_PATH):
        write_json(path, asdict(self))

    def url(self, resource):
        address = urlsplit(self.address.strip())
        if address.scheme not in ("http", "https") or not address.hostname or address.username or address.password:
            raise ValueError("接口地址应为 HTTP 或 HTTPS 基址")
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
    def __init__(self, settings):
        self.settings = settings

    def _request(self, resource, data=None):
        headers = {"Accept": "application/json"}
        if self.settings.api_key:
            if any(mark in self.settings.api_key for mark in "\r\n"):
                raise APIError("API Key 应为单行文本")
            headers["Authorization"] = "Bearer " + self.settings.api_key
        body = None
        if data is not None:
            headers["Content-Type"] = "application/json"
            body = compact_json(data).encode("utf-8")
        try:
            request = Request(self.settings.url(resource), data=body, headers=headers)
            with build_opener(_NoRedirect()).open(request, timeout=18) as response:
                return json.load(response)
        except HTTPError as exc:
            raise APIError(f"接口返回 HTTP {exc.code}", exc.code) from None
        except (OSError, URLError) as exc:
            raise APIError("无法连接 API 或等待回复超时") from exc
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise APIError("API 返回的内容不是有效 JSON") from exc

    def connect(self):
        data = self._request("models")
        models = tuple(sorted({item["id"] for item in data.get("data", ())
                               if isinstance(item, dict) and isinstance(item.get("id"), str)}))
        if not models:
            raise APIError("接口未返回可用模型")
        return replace(self.settings, models=models,
                       model=self.settings.model if self.settings.model in models else models[0])

    def chat(self, messages, response_format=None):
        if not self.settings.address.strip() or not self.settings.model.strip():
            raise APIError("请在「LLM API」设置中连接并选择模型")
        body = {"model": self.settings.model, "messages": messages}
        if response_format:
            body["response_format"] = response_format
        reply = self._request("chat/completions", body)
        try:
            content = reply["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise APIError("API 未返回对话正文") from None
        if not isinstance(content, str) or not content.strip():
            raise APIError("API 返回了空回复")
        return content.strip()

    def reply(self, event, payload, recent):
        messages = [*recent, {"role": "user", "content": payload}]
        slots = log_slots(event)
        fields = {"action": {"type": "string", "description": "你在日志中呈现的动作。"},
                  "dialogue": {"type": "string", "description": "你说的话。该行只写动作时留空。"}}
        row_schema = {"type": "object", "properties": fields, "required": list(fields),
                      "additionalProperties": False}
        schema = {"type": "object", "properties": {"log_output": {"type": "array", "items": row_schema}},
                  "required": ["log_output"], "additionalProperties": False}
        response_format = {"type": "json_schema", "json_schema": {"name": "roleplay_log", "strict": True,
                                                                "schema": schema}}
        try:
            content = self.chat(messages, response_format)
        except APIError as exc:
            if exc.status not in (400, 422):
                raise
            content = self.chat(messages)
        try:
            rows = json.loads(content)["log_output"]
        except (ValueError, TypeError, KeyError):
            rows = _plain_rows(content, slots)
        if not isinstance(rows, list) or len(rows) != len(slots) or any(not isinstance(row, dict) for row in rows):
            raise APIError("API 回复的行数与当前日志不符")
        rows = [{key: row.get(key) for key in (("dialogue", "action") if slot.has_dialogue else ("action",))}
                for slot, row in zip(slots, rows)]
        return compact_json({"log_output": rows, "system_dispatch": {}})

    def summarize_day(self, day, memory, instruction):
        schema = {"type": "object", "properties": {actor: {"type": "string"} for actor in memory},
                  "required": list(memory), "additionalProperties": False}
        response_format = {"type": "json_schema", "json_schema": {"name": "daily_memory", "strict": True,
                                                                "schema": schema}}
        messages = [{"role": "user", "content": f"第{day}天\n{compact_json(memory)}\n\n{instruction}"}]
        try:
            text = self.chat(messages, response_format)
        except APIError as exc:
            if exc.status not in (400, 422):
                raise
            keys = "、".join(memory)
            text = self.chat([{"role": "system", "content": f"以 JSON 对象返回。键是{keys}，值是各自的总结字符串。"},
                              *messages])
        result = json.loads(text)
        if not isinstance(result, dict):
            raise APIError("API 未返回按角色区分的每日总结")
        return result


def _plain_rows(text, slots):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) != len(slots):
        raise APIError("API 回复的行数与当前日志不符")
    rows = []
    for slot, line in zip(slots, lines):
        body = line.removeprefix(slot.name).strip()
        if slot.has_dialogue:
            match = re.fullmatch(r"「(.+?)」(.+)", body)
            if not match:
                raise APIError("API 回复缺少对应的对白和动作")
            rows.append({"dialogue": match[1].strip("'"), "action": match[2].strip()})
        else:
            rows.append({"action": body})
    return rows
