"""JSON decoding shared by the two pipeline versions."""
import json
from typing import Any


class ProtocolError(ValueError):
    pass


def _unique_object(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProtocolError(f"重复 JSON 字段：{key}")
        result[key] = value
    return result


def parse_json(text: str) -> Any:
    def invalid(value: str):
        raise ProtocolError(f"不允许非有限数值：{value}")
    try:
        return json.loads(text, object_pairs_hook=_unique_object, parse_constant=invalid)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ProtocolError(f"JSON 格式错误：{exc}") from exc
