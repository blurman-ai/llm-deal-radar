"""DeepSeek Search API — перенос спайка task-0002.

Свой индекс, операторы site: и кавычки; фильтра по дате нет, свежесть входит
в rerank_score (0–3). $0.75 за 1000 успешных запросов; пустой ответ и сбой не
тарифицируются.
"""

import json
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from llm_deal_radar.domain import FailureCode

SEARCH_API_URL = "https://api.deepseek.com/v1/tools/search"
SEARCH_PRICE_PER_QUERY = 0.00075
SEARCH_TIMEOUT = 60.0
MAX_COUNT = 50

NO_RESULTS_FIELD = "no results field in answer"


class SearchError(RuntimeError):
    def __init__(self, failure_code: FailureCode, detail: str = "") -> None:
        super().__init__(failure_code.value)
        self.failure_code = failure_code
        self.detail = detail


@dataclass(frozen=True)
class SearchResult:
    url: str
    title: str
    snippet: str
    engine: str
    published: str
    rerank_score: float | None
    fetchable: bool


def valid_url(url: str) -> bool:
    parts = urlsplit(url)
    return bool(parts.scheme in ("http", "https") and parts.netloc)


def search_deepseek(query: str, api_key: str, limit: int = 10) -> list[SearchResult]:
    count = max(1, min(limit, MAX_COUNT))
    try:
        response = httpx.post(
            SEARCH_API_URL,
            json={"query": query, "count": count, "need_content": False},
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            timeout=SEARCH_TIMEOUT,
        )
    except httpx.TransportError as exc:
        raise SearchError(FailureCode.SEARCH_NETWORK, type(exc).__name__) from exc
    if response.status_code == 429:  # noqa: PLR2004 — член перечня есть, см. http
        raise SearchError(FailureCode.SEARCH_RATE_LIMITED, response.text[:200])
    if response.status_code != 200:  # noqa: PLR2004
        raise SearchError(FailureCode.SEARCH_ERROR, f"http {response.status_code}")
    try:
        data = json.loads(response.text)
    except ValueError as exc:
        raise SearchError(FailureCode.SEARCH_ERROR, "answer is not json") from exc
    items = data.get("results")
    if not isinstance(items, list):
        raise SearchError(FailureCode.SEARCH_ERROR, NO_RESULTS_FIELD)
    out: list[SearchResult] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        if not isinstance(url, str) or not valid_url(url):
            continue
        rerank = item.get("rerank_score")
        out.append(
            SearchResult(
                url=url,
                title=str(item.get("title") or ""),
                snippet=str(item.get("summary") or item.get("snippet") or ""),
                engine="deepseek",
                published="",
                rerank_score=float(rerank) if isinstance(rerank, int | float) else None,
                fetchable=True,
            )
        )
    return out
