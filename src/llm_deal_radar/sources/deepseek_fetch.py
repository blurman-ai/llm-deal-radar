"""Загрузка страницы через Fetch API DeepSeek; при отказе — прямой загруз.

Замер спайка task-0002: Fetch API отдаёт готовый Markdown, обходит согласие
Google и JS-рендеринг; $0.75 за 1000 успешных загрузок, сбой не тарифицируется.
"""

import hashlib
import json
from dataclasses import dataclass

import httpx

from llm_deal_radar.domain import FailureCode
from llm_deal_radar.domain.exploration import (
    OutgoingLink,
    extract_html_links,
    extract_markdown_links,
)
from llm_deal_radar.domain.states import PROMPT_VERSION
from llm_deal_radar.sources.http import (
    HTTP_OK,
    HTTP_TOO_MANY_REQUESTS,
    Fetcher,
    FetchFailure,
    HttpxFetcher,
)
from llm_deal_radar.sources.pages.text import (
    MIN_TEXT_CHARS,
    TextExtractionError,
    html_to_text,
    markdown_to_text,
)

FETCH_API_URL = "https://api.deepseek.com/v1/tools/fetch"
FETCH_API_PRICE_PER_CALL = 0.00075
FETCH_API_TIMEOUT = 90.0
MAX_BYTES = 3_000_000


class PageFetchError(RuntimeError):
    def __init__(self, failure_code: FailureCode, detail: str = "") -> None:
        super().__init__(failure_code.value)
        self.failure_code = failure_code
        self.detail = detail


@dataclass(frozen=True)
class FetchedPage:
    url: str
    text: str
    content_hash: str
    via: str
    cost_usd: float
    http_status: int
    outgoing_links: tuple[OutgoingLink, ...]


def hash_text(text: str) -> str:
    payload = f"{PROMPT_VERSION}:{text}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _page(
    url: str,
    text: str,
    via: str,
    cost_usd: float,
    http_status: int,
    outgoing_links: tuple[OutgoingLink, ...],
) -> FetchedPage:
    if len(text) < MIN_TEXT_CHARS:
        raise PageFetchError(FailureCode.FETCH_EMPTY_TEXT, str(len(text)))
    return FetchedPage(
        url=url,
        text=text,
        content_hash=hash_text(text),
        via=via,
        cost_usd=cost_usd,
        http_status=http_status,
        outgoing_links=outgoing_links,
    )


def fetch_page_api(
    url: str, api_key: str, timeout_seconds: float = FETCH_API_TIMEOUT
) -> FetchedPage:
    try:
        response = httpx.post(
            FETCH_API_URL,
            json={"url": url},
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            timeout=timeout_seconds,
        )
    except httpx.TransportError as exc:
        raise PageFetchError(FailureCode.HTTP_ERROR, type(exc).__name__) from exc
    if response.status_code == HTTP_TOO_MANY_REQUESTS:
        raise PageFetchError(FailureCode.HTTP_429, response.text[:200])
    if response.status_code != HTTP_OK:
        raise PageFetchError(FailureCode.HTTP_ERROR, f"fetch api http {response.status_code}")
    try:
        data = json.loads(response.text)
    except ValueError as exc:
        raise PageFetchError(FailureCode.PARSE_ERROR, "fetch api answer is not json") from exc
    content = data.get("content")
    if not isinstance(content, str):
        raise PageFetchError(FailureCode.PARSE_ERROR, "fetch api answer has no content")
    text = markdown_to_text(content)
    return _page(
        url,
        text,
        "deepseek_fetch_api",
        FETCH_API_PRICE_PER_CALL,
        HTTP_OK,
        extract_markdown_links(content, url),
    )


def fetch_page_direct(url: str, fetcher: Fetcher | None = None) -> FetchedPage:
    active = fetcher if fetcher is not None else HttpxFetcher()
    try:
        fetched = active.fetch(url)
    except FetchFailure as failure:
        raise PageFetchError(failure.failure_code, str(failure)) from failure
    if len(fetched.text.encode("utf-8")) > MAX_BYTES:
        raise PageFetchError(FailureCode.HTTP_ERROR, "page too big")
    try:
        text = html_to_text(fetched.text)
    except TextExtractionError as exc:
        raise PageFetchError(FailureCode.PARSE_ERROR, str(exc)) from exc
    return _page(
        url,
        text,
        "direct_http",
        0.0,
        fetched.http_status,
        extract_html_links(fetched.text, url),
    )


def fetch_page(url: str, api_key: str | None, fetcher: Fetcher | None = None) -> FetchedPage:
    """Fetch API первым: рендеринг и обход согласий; при его отказе — прямой загруз."""
    api_failure: PageFetchError | None = None
    if api_key is not None:
        try:
            return fetch_page_api(url, api_key)
        except PageFetchError as failure:
            api_failure = failure
    try:
        return fetch_page_direct(url, fetcher)
    except PageFetchError as direct_failure:
        if api_failure is not None:
            raise PageFetchError(
                direct_failure.failure_code,
                f"api: {api_failure.failure_code.value}; direct: {direct_failure.detail}",
            ) from direct_failure
        raise
