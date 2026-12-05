"""Платный ключ DeepSeek через HTTP API: извлечение предложений из текста страницы.

Перенос спайка task-0002 в сервис. Модель и цены — константы рядом с вызовом,
замер прайса от 04.12.2026 (api-docs.deepseek.com/quick_start/pricing):
off-peak — половина пиковых; пиковые часы 01:00–04:00 и 06:00–10:00 UTC пн–пт.
"""

import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx

from llm_deal_radar.domain import FailureCode
from llm_deal_radar.extraction.offers import (
    ExtractedOffer,
    ExtractionParseError,
    parse_extraction_answer,
)
from llm_deal_radar.extraction.prompts import build_extraction_prompt

API_URL = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-flash"
TIMEOUT_SECONDS = 180.0
MAX_CHARS = 120_000
MAX_TOKENS = 16_000
ATTEMPTS = 3

HTTP_OK = 200
HTTP_UNAUTHORIZED = 401
HTTP_PAYMENT_REQUIRED = 402
HTTP_TOO_MANY_REQUESTS = 429
RETRYABLE_STATUSES = {429, 500, 502, 503, 504}

PRICE_PEAK = {"input_hit": 0.006, "input_miss": 0.3, "output": 1.2}
PEAK_HOURS = ((1, 4), (6, 10))
WEEKEND_START_WEEKDAY = 4  # пятница — последний будний день; сб=5, вс=6 не пик

NO_CHOICES = "no choices in answer"
NOT_JSON = "answer is not json"
NO_RESPONSE = "no response"


class ExtractionError(RuntimeError):
    def __init__(self, failure_code: FailureCode, detail: str = "") -> None:
        super().__init__(failure_code.value)
        self.failure_code = failure_code
        self.detail = detail


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int
    cache_hit_tokens: int
    cache_miss_tokens: int
    cost_usd: float


@dataclass(frozen=True)
class ExtractionResult:
    offers: tuple[ExtractedOffer, ...]
    dropped_items: int
    usage: Usage
    truncated: bool
    model: str


def is_peak(now: datetime | None = None) -> bool:
    now = now or datetime.now(UTC)
    if now.weekday() > WEEKEND_START_WEEKDAY:
        return False
    return any(start <= now.hour < end for start, end in PEAK_HOURS)


def price_table(now: datetime | None = None) -> dict[str, float]:
    factor = 1.0 if is_peak(now) else 0.5
    return {key: value * factor for key, value in PRICE_PEAK.items()}


def usage_cost(usage: Usage, now: datetime | None = None) -> float:
    table = price_table(now)
    return round(
        (
            usage.cache_hit_tokens * table["input_hit"]
            + usage.cache_miss_tokens * table["input_miss"]
            + usage.output_tokens * table["output"]
        )
        / 1_000_000,
        8,
    )


def estimate_extraction_cost_usd(text: str) -> float:
    """Консервативная оценка extraction до вызова.

    Вход оценивается потокенно по байтам UTF-8: это дороже обычного текста,
    но неполная оценка здесь означает платный вызов сверх потолка, который
    система уже не может отменить. К выходу прибавляется полный max_tokens.
    """
    estimated_input = max(1, len(text.encode("utf-8")) + 2048)
    cost = (
        estimated_input * PRICE_PEAK["input_miss"] + MAX_TOKENS * PRICE_PEAK["output"]
    ) / 1_000_000
    return round(cost * 1.05, 6)


def _int(value: object) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, int | float):
        return int(value)
    return 0


def parse_usage(raw: dict[str, object], now: datetime | None = None) -> Usage:
    hit = raw.get("prompt_cache_hit_tokens")
    miss = raw.get("prompt_cache_miss_tokens")
    if hit is None and miss is None:
        hit, miss = 0, raw.get("prompt_tokens")
    usage = Usage(
        input_tokens=_int(hit) + _int(miss),
        output_tokens=_int(raw.get("completion_tokens")),
        cache_hit_tokens=_int(hit),
        cache_miss_tokens=_int(miss),
        cost_usd=0.0,
    )
    return Usage(
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_hit_tokens=usage.cache_hit_tokens,
        cache_miss_tokens=usage.cache_miss_tokens,
        cost_usd=usage_cost(usage, now),
    )


class DeepseekExtractor:
    def __init__(self, api_key: str, timeout_seconds: float = TIMEOUT_SECONDS) -> None:
        self._api_key = api_key
        self._timeout_seconds = timeout_seconds

    def extract(self, url: str, text: str, today: str) -> ExtractionResult:
        truncated = len(text) > MAX_CHARS
        prompt = build_extraction_prompt(url, text[:MAX_CHARS], today)
        payload = {
            "model": MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_object"},
            "max_tokens": MAX_TOKENS,
            "temperature": 0,
            "stream": False,
            "thinking": {"type": "disabled"},
        }
        data = self._call(payload)
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ExtractionError(FailureCode.MODEL_ERROR, NO_CHOICES)
        first = choices[0]
        message = first.get("message") if isinstance(first, dict) else None
        content = (message or {}).get("content") if isinstance(message, dict) else None
        answer = str(content or "").strip()
        if not answer:
            raise ExtractionError(FailureCode.MODEL_EMPTY)
        try:
            offers, dropped = parse_extraction_answer(answer)
        except ExtractionParseError as exc:
            raise ExtractionError(FailureCode.MODEL_BAD_JSON, str(exc)[:300]) from exc
        usage_raw = data.get("usage")
        usage = parse_usage(usage_raw if isinstance(usage_raw, dict) else {})
        return ExtractionResult(
            offers=offers,
            dropped_items=dropped,
            usage=usage,
            truncated=truncated,
            model=str(data.get("model") or MODEL),
        )

    def _post(self, payload: dict[str, object]) -> httpx.Response:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        with httpx.Client(timeout=self._timeout_seconds) as client:
            return client.post(API_URL, json=payload, headers=headers)

    def _status_failure(self, response: httpx.Response) -> ExtractionError:
        if response.status_code == HTTP_UNAUTHORIZED:
            return ExtractionError(FailureCode.MODEL_AUTH, response.text[:200])
        if response.status_code == HTTP_PAYMENT_REQUIRED:
            return ExtractionError(FailureCode.MODEL_NO_BALANCE, response.text[:200])
        if response.status_code == HTTP_TOO_MANY_REQUESTS:
            return ExtractionError(FailureCode.MODEL_RATE_LIMITED, response.text[:200])
        return ExtractionError(FailureCode.MODEL_ERROR, response.text[:300])

    def _call(self, payload: dict[str, object]) -> dict[str, object]:
        last_failure: ExtractionError | None = None
        for attempt in range(ATTEMPTS):
            try:
                response = self._post(payload)
            except httpx.TransportError as exc:
                last_failure = ExtractionError(FailureCode.MODEL_NETWORK, type(exc).__name__)
                if attempt + 1 < ATTEMPTS:
                    time.sleep(2 + 3 * attempt)
                    continue
                raise last_failure from exc
            if response.status_code == HTTP_OK:
                try:
                    data = json.loads(response.text)
                except ValueError as exc:
                    raise ExtractionError(FailureCode.MODEL_ERROR, NOT_JSON) from exc
                if not isinstance(data, dict):
                    raise ExtractionError(FailureCode.MODEL_ERROR, NOT_JSON)
                return data
            if response.status_code in RETRYABLE_STATUSES and attempt + 1 < ATTEMPTS:
                time.sleep(2 + 3 * attempt)
                continue
            raise self._status_failure(response)
        raise ExtractionError(FailureCode.MODEL_ERROR, NO_RESPONSE)
