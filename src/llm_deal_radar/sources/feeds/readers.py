"""Ленты: Hacker News Algolia с адресами, Google News — сигнал с датой.

Перенос спайка task-0002. Google News отдаёт редирект на себя: страницу за ним
не загрузить, поэтому такие находки — `fetchable=False`, в извлечение не идут.
"""

import json
import time
import xml.etree.ElementTree as ET
from urllib.parse import urlencode

import httpx

from llm_deal_radar.domain import FailureCode
from llm_deal_radar.sources.deepseek_search import SearchError, SearchResult, valid_url

FRESH_DAYS = 30
HN_URL = "https://hn.algolia.com/api/v1/search_by_date"
GNEWS_URL = "https://news.google.com/rss/search"
FEED_TIMEOUT = 20.0
UA = "llm-deal-radar/0.1 (+research)"
HTTP_OK = 200
MAX_HITS = 50


def _get(url: str, params: dict[str, str | int]) -> httpx.Response:
    try:
        return httpx.get(
            f"{url}?{urlencode(params)}",
            headers={"User-Agent": UA},
            timeout=FEED_TIMEOUT,
            follow_redirects=True,
        )
    except httpx.TransportError as exc:
        raise SearchError(FailureCode.SEARCH_NETWORK, type(exc).__name__) from exc


def search_hn(query: str, limit: int = 10) -> list[SearchResult]:
    since = int(time.time() - FRESH_DAYS * 86400)
    response = _get(
        HN_URL,
        {
            "query": query,
            "tags": "story",
            "hitsPerPage": min(limit, MAX_HITS),
            "numericFilters": f"created_at_i>{since}",
        },
    )
    if response.status_code != HTTP_OK:
        raise SearchError(FailureCode.SEARCH_ERROR, f"hn http {response.status_code}")
    try:
        data = json.loads(response.text)
    except ValueError as exc:
        raise SearchError(FailureCode.SEARCH_ERROR, "hn answer is not json") from exc
    hits = data.get("hits")
    if not isinstance(hits, list):
        raise SearchError(FailureCode.SEARCH_ERROR, "hn answer has no hits")
    out: list[SearchResult] = []
    for item in hits[:limit]:
        url = item.get("url")
        if not isinstance(url, str) or not valid_url(url):
            continue
        out.append(
            SearchResult(
                url=url,
                title=str(item.get("title") or ""),
                snippet=str(item.get("story_text") or "")[:400],
                engine="hn",
                published=str(item.get("created_at") or "")[:10],
                rerank_score=None,
                fetchable=True,
            )
        )
    return out


def search_gnews(query: str, limit: int = 10) -> list[SearchResult]:
    response = _get(GNEWS_URL, {"q": query, "hl": "en-US", "gl": "US", "ceid": "US:en"})
    if response.status_code != HTTP_OK:
        raise SearchError(FailureCode.SEARCH_ERROR, f"gnews http {response.status_code}")
    try:
        root = ET.fromstring(response.content)  # noqa: S314 — RSS Google, без внешних сущностей
    except ET.ParseError as exc:
        raise SearchError(FailureCode.SEARCH_ERROR, "gnews answer is not xml") from exc
    out: list[SearchResult] = []
    for item in root.findall(".//item")[:limit]:
        link = item.findtext("link") or ""
        if not valid_url(link):
            continue
        out.append(
            SearchResult(
                url=link,
                title=item.findtext("title") or "",
                snippet="",
                engine="gnews",
                published=item.findtext("pubDate") or "",
                rerank_score=None,
                fetchable=False,
            )
        )
    return out
