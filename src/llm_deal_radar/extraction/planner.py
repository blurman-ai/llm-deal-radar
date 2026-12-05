"""LLM-планировщик разведки: генерирует гипотезы, не факты.

Ответ модели никогда не публикуется напрямую. Каждый запрос и URL дальше идёт
через внешний поиск/загрузку, проверку цитаты и обычный бюджет прогона.
"""

import json
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from llm_deal_radar.domain import FailureCode
from llm_deal_radar.extraction.deepseek import (
    API_URL,
    ATTEMPTS,
    HTTP_OK,
    HTTP_PAYMENT_REQUIRED,
    HTTP_TOO_MANY_REQUESTS,
    HTTP_UNAUTHORIZED,
    MODEL,
    NO_CHOICES,
    RETRYABLE_STATUSES,
    TIMEOUT_SECONDS,
    ExtractionError,
    Usage,
    parse_usage,
)

PLANNER_MAX_TOKENS = 4_000
MAX_QUERY_CHARS = 180
MAX_URL_CHARS = 500
MIN_QUERY_CHARS = 4
MAX_PLANNED_ITEMS = 12
NO_ITEMS = "planner returned no usable queries or sources"


def valid_planner_url(url: str) -> bool:
    parts = urlsplit(url)
    return bool(parts.scheme in ("http", "https") and parts.netloc)


@dataclass(frozen=True)
class PlannerResult:
    queries: tuple[str, ...]
    urls: tuple[str, ...]
    usage: Usage
    model: str


def build_planner_prompt(
    *,
    families: tuple[str, ...],
    lead_hosts: tuple[str, ...],
    measured_summary: str,
    today: str,
) -> str:
    family_text = ", ".join(families)
    leads_text = ", ".join(lead_hosts) if lead_hosts else "none"
    return f"""You plan discovery for an LLM deals radar.

Mission: find free, discounted, credit-bearing, unusually generous or unlimited
LLM APIs and coding-agent subscriptions for software development. Today is
{today}; proposals must concern currently active offers, not expired campaigns.
Important families: {family_text}. Already registered aggregators: {leads_text}.

Measured yield so far:
{measured_summary}

Return one json object only:
{{"queries": ["..."], "sources": ["https://..."]}}

Rules:
- propose 8 specific web-search queries that can find current offers;
- prefer promo, credits, free tier, unlimited, included allowance, price cuts,
  student/open-source credits, new coding-agent plans;
- propose up to 5 concrete source URLs worth probing: official pricing or
  documentation pages, promo posts, changelogs, or aggregators;
- do not repeat the registered aggregators;
- these are hypotheses for external verification, not facts;
- no commentary outside json.
"""


def _text_items(raw: object, *, limit: int, max_chars: int) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    result: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            continue
        text = " ".join(item.split())[:max_chars].strip()
        if len(text) < MIN_QUERY_CHARS or text in seen:
            continue
        seen.add(text)
        result.append(text)
        if len(result) >= limit:
            break
    return tuple(result)


def parse_planner_answer(answer: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    try:
        data = json.loads(answer)
    except ValueError as exc:
        raise ExtractionError(FailureCode.MODEL_BAD_JSON, "planner answer is not json") from exc
    if not isinstance(data, dict):
        raise ExtractionError(FailureCode.MODEL_BAD_JSON, "planner answer is not object")
    queries = _text_items(
        data.get("queries"), limit=MAX_PLANNED_ITEMS, max_chars=MAX_QUERY_CHARS
    )
    raw_urls = _text_items(
        data.get("sources"), limit=MAX_PLANNED_ITEMS, max_chars=MAX_URL_CHARS
    )
    urls = tuple(url for url in raw_urls if valid_planner_url(url))
    if not queries and not urls:
        raise ExtractionError(FailureCode.MODEL_EMPTY, NO_ITEMS)
    return queries, urls


class DeepseekPlanner:
    def __init__(self, api_key: str, timeout_seconds: float = TIMEOUT_SECONDS) -> None:
        self._api_key = api_key
        self._timeout_seconds = timeout_seconds

    def plan(
        self,
        *,
        families: tuple[str, ...],
        lead_hosts: tuple[str, ...],
        measured_summary: str,
        today: str,
    ) -> PlannerResult:
        payload = {
            "model": MODEL,
            "messages": [
                {
                    "role": "user",
                    "content": build_planner_prompt(
                        families=families,
                        lead_hosts=lead_hosts,
                        measured_summary=measured_summary,
                        today=today,
                    ),
                }
            ],
            "response_format": {"type": "json_object"},
            "max_tokens": PLANNER_MAX_TOKENS,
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
        queries, urls = parse_planner_answer(answer)
        usage_raw = data.get("usage")
        usage = parse_usage(usage_raw if isinstance(usage_raw, dict) else {})
        return PlannerResult(
            queries=queries,
            urls=urls,
            usage=usage,
            model=str(data.get("model") or MODEL),
        )

    def _post(self, payload: dict[str, object]) -> httpx.Response:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        with httpx.Client(timeout=self._timeout_seconds) as client:
            return client.post(API_URL, json=payload, headers=headers)

    @staticmethod
    def _status_failure(status: int, body: str) -> ExtractionError:
        if status == HTTP_UNAUTHORIZED:
            return ExtractionError(FailureCode.MODEL_AUTH, body[:200])
        if status == HTTP_PAYMENT_REQUIRED:
            return ExtractionError(FailureCode.MODEL_NO_BALANCE, body[:200])
        if status == HTTP_TOO_MANY_REQUESTS:
            return ExtractionError(FailureCode.MODEL_RATE_LIMITED, body[:200])
        return ExtractionError(FailureCode.MODEL_ERROR, f"http {status}")

    def _call(self, payload: dict[str, object]) -> dict[str, object]:
        last_error = ""
        for attempt in range(ATTEMPTS):
            try:
                response = self._post(payload)
            except httpx.TransportError as exc:
                last_error = type(exc).__name__
            else:
                if response.status_code == HTTP_OK:
                    try:
                        data = json.loads(response.text)
                    except ValueError as exc:
                        raise ExtractionError(
                            FailureCode.MODEL_BAD_JSON, "answer is not json"
                        ) from exc
                    if not isinstance(data, dict):
                        raise ExtractionError(FailureCode.MODEL_BAD_JSON, "answer is not object")
                    return data
                if response.status_code not in RETRYABLE_STATUSES:
                    raise self._status_failure(response.status_code, response.text)
                last_error = f"http {response.status_code}"
            if attempt + 1 < ATTEMPTS:
                time.sleep(attempt + 1)
        raise ExtractionError(FailureCode.MODEL_NETWORK, last_error)
