"""Разбор JSON-ответа модели со списком лимитов."""

import json
from typing import Any


def parse_limits_answer(answer: str) -> list[dict[str, Any]]:
    """JSON-список лимитов из ответа модели; битые элементы отбрасываются."""
    start = answer.find("{")
    end = answer.rfind("}")
    if start < 0 or end <= start:
        return []
    try:
        payload = json.loads(answer[start : end + 1])
    except json.JSONDecodeError:
        return []
    items = payload.get("limits") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict) and item.get("quote")]
