"""Извлечение лимитов через DeepSeek тем же ключом и тем же контуром недоверия."""

import httpx

from llm_deal_radar.extraction.deepseek import (
    API_URL,
    MAX_CHARS,
    MAX_TOKENS,
    MODEL,
    Usage,
    parse_usage,
)
from llm_deal_radar.extraction.limit_parse import parse_limits_answer
from llm_deal_radar.extraction.limit_prompts import build_limit_extraction_prompt

TIMEOUT_SECONDS = 120.0
HTTP_OK = 200


def extract_limits_deepseek(
    api_key: str, url: str, text: str, today: str, subject: str
) -> tuple[list[dict[str, object]], Usage]:
    """Список лимитов из ответа модели и расход. Битый ответ — пустой список."""
    prompt = build_limit_extraction_prompt(url, text[:MAX_CHARS], today, subject)
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "response_format": {"type": "json_object"},
        "max_tokens": MAX_TOKENS,
        "temperature": 0,
        "stream": False,
        "thinking": {"type": "disabled"},
    }
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    with httpx.Client(timeout=TIMEOUT_SECONDS) as client:
        response = client.post(API_URL, json=payload, headers=headers)
    if response.status_code != HTTP_OK:
        return [], Usage(
            input_tokens=0, output_tokens=0, cache_hit_tokens=0, cache_miss_tokens=0, cost_usd=0.0
        )
    data = response.json()
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return [], parse_usage(data.get("usage") if isinstance(data.get("usage"), dict) else {})
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    answer = str((message or {}).get("content") or "").strip()
    usage = parse_usage(data.get("usage") if isinstance(data.get("usage"), dict) else {})
    return parse_limits_answer(answer), usage
