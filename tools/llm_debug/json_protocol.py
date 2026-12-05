"""JSON decoding shared by the two pipeline versions."""
import json
from typing import Any

from .i18n import normalize_locale


class ProtocolError(ValueError):
    pass


def _unique_object(pairs: list, locale="zh_CN") -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProtocolError(f"Duplicate JSON field: {key}" if locale == "en" else f"重复 JSON 字段：{key}")
        result[key] = value
    return result


def parse_json(text: str, locale="zh_CN") -> Any:
    locale = normalize_locale(locale)

    def invalid(value: str):
        raise ProtocolError(f"Nonfinite numbers are invalid: {value}" if locale == "en" else f"不允许非有限数值：{value}")
    try:
        return json.loads(text, object_pairs_hook=lambda pairs: _unique_object(pairs, locale), parse_constant=invalid)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ProtocolError(f"Invalid JSON: {exc}" if locale == "en" else f"JSON 格式错误：{exc}") from exc
