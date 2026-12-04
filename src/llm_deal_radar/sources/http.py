from dataclasses import dataclass
from typing import Protocol

import httpx

from llm_deal_radar.domain import FailureCode

HTTP_OK = 200
HTTP_TOO_MANY_REQUESTS = 429
HTTP_SERVER_ERROR = 500
HTTP_429_MESSAGE = "source returned HTTP 429"


@dataclass(frozen=True)
class FetchedContent:
    text: str
    http_status: int
    attempts: int


class FetchFailure(RuntimeError):
    def __init__(self, failure_code: FailureCode, http_status: int | None, detail: str) -> None:
        super().__init__(detail)
        self.failure_code = failure_code
        self.http_status = http_status


class Fetcher(Protocol):
    def fetch(self, url: str) -> FetchedContent:
        pass


class HttpxFetcher:
    def __init__(self, timeout_seconds: float = 30.0, max_attempts: int = 2) -> None:
        self._timeout_seconds = timeout_seconds
        self._max_attempts = max_attempts

    def fetch(self, url: str) -> FetchedContent:
        last_timeout: httpx.TimeoutException | None = None
        with httpx.Client(timeout=self._timeout_seconds, follow_redirects=True) as client:
            for attempt in range(1, self._max_attempts + 1):
                try:
                    response = client.get(url)
                except httpx.TimeoutException as exc:
                    last_timeout = exc
                    continue
                except httpx.TransportError as exc:
                    raise FetchFailure(FailureCode.HTTP_ERROR, None, type(exc).__name__) from exc
                if response.status_code == HTTP_TOO_MANY_REQUESTS:
                    raise FetchFailure(
                        FailureCode.HTTP_429,
                        HTTP_TOO_MANY_REQUESTS,
                        HTTP_429_MESSAGE,
                    )
                if response.status_code >= HTTP_SERVER_ERROR and attempt < self._max_attempts:
                    continue
                if response.status_code != HTTP_OK:
                    raise FetchFailure(
                        FailureCode.HTTP_ERROR,
                        response.status_code,
                        f"source returned HTTP {response.status_code}",
                    )
                return FetchedContent(
                    text=response.text,
                    http_status=response.status_code,
                    attempts=attempt,
                )
        raise FetchFailure(FailureCode.TIMEOUT, None, type(last_timeout).__name__)
