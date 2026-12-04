"""Поиск: один и тот же запрос через SearXNG, Brave или Tavily.

Провайдер задаётся SPIKE_SEARCH или `--engine`. Пустой список — ответ, сбой — код.
У SearXNG пустая выдача при выключенных движках — сбой `search_engines_down`,
а не «ничего не нашлось»: 04.12.2026 на 44 запросах подряд Google CSE ушёл в
`Suspended: too many requests`, DuckDuckGo — в `timeout`, и выдача молча
опустела.

Ключи Brave и Tavily берутся из окружения, иначе из `.env` в корне репозитория.
"""

import os
import pathlib
import time
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit

import requests

DEFAULT_BASE = "http://127.0.0.1:8080"
UA = "llm-deal-radar-spike/0.1 (+research; contact owner)"
ENGINE = os.environ.get("SPIKE_SEARCH") or "deepseek"
RETRIES = 2
FRESH_DAYS = 30


class SearchError(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


def base_url() -> str:
    return os.environ.get("SEARXNG_URL") or DEFAULT_BASE


def api_key(name: str) -> str:
    value = os.environ.get(name)
    if value:
        return value.strip()
    env_file = pathlib.Path(__file__).resolve().parents[2] / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith(f"{name}="):
                return line.split("=", 1)[1].strip().strip("'\"")
    raise SearchError("search_no_key", name)


def valid_url(url: str) -> bool:
    """У wiby ссылки — редиректы `/go/v1/...` без хоста; такие в выдаче не годятся."""
    parts = urlsplit(url)
    return bool(parts.scheme in ("http", "https") and parts.netloc)


def search(query: str, time_range: str = "month", limit: int = 10) -> list[dict]:
    if ENGINE == "deepseek":
        return deepseek(query, limit)
    if ENGINE == "feeds":
        return feeds(query, limit)
    if ENGINE == "brave":
        return brave(query, limit)
    if ENGINE == "tavily":
        return tavily(query, limit)
    return searxng(query, time_range=time_range, limit=limit)


def searxng(query: str, time_range: str = "month", limit: int = 10) -> list[dict]:
    for attempt in range(RETRIES + 1):
        params = {"q": query, "format": "json", "language": "en"}
        # Пустой time_range — без фильтра по дате: у bing и wiby его нет, и с ним
        # SearXNG выбрасывает всю выдачу без publishedDate.
        if time_range:
            params["time_range"] = time_range
        try:
            r = requests.get(
                f"{base_url()}/search",
                params=params,
                headers={"User-Agent": UA},
                timeout=25,
            )
        except requests.RequestException as e:
            raise SearchError("search_network", str(e)[:200]) from e

        if r.status_code != 200:
            raise SearchError(f"search_http_{r.status_code}")

        try:
            data = r.json()
        except ValueError as e:
            raise SearchError("search_not_json", str(e)[:200]) from e

        results = data.get("results")
        if not isinstance(results, list):
            raise SearchError("search_shape", "нет поля results")

        if results:
            break

        down = data.get("unresponsive_engines") or []
        if not down:
            return []
        if attempt == RETRIES:
            raise SearchError("search_engines_down", str(down)[:300])
        time.sleep(5 + 10 * attempt)

    out: list[dict] = []
    for item in results[:limit]:
        url = item.get("url")
        if not url or not valid_url(url):
            continue
        out.append(
            {
                "url": url,
                "title": item.get("title") or "",
                "snippet": item.get("content") or "",
                "engine": item.get("engine") or "",
                "published": item.get("publishedDate") or "",
            }
        )
    return out


SEARCH_URL = "https://api.deepseek.com/v1/tools/search"
# $ за 1000 успешных запросов; неудачный и пустой ответ не тарифицируются.
SEARCH_PRICE = 0.00075


def deepseek(query: str, limit: int = 10) -> list[dict]:
    """Поиск DeepSeek: свой индекс, операторы site:, -site:, кавычки.

    Фильтра по дате в запросе нет: свежесть входит в `rerank_score` (0–3), она же
    задаёт порядок. Страницу отдаёт Fetch API — он обходит согласие Google и
    рендеринг, где прямой загрузке не хватает.
    """
    try:
        r = requests.post(
            SEARCH_URL,
            json={"query": query, "count": max(1, min(limit, 50)), "need_content": False},
            headers={"Authorization": f"Bearer {api_key('DEEPSEEK_API_KEY')}", "Content-Type": "application/json"},
            timeout=60,
        )
    except requests.RequestException as e:
        raise SearchError("search_network", str(e)[:200]) from e
    if r.status_code == 429:
        raise SearchError("search_rate_limited", r.text[:200])
    if r.status_code != 200:
        raise SearchError(f"search_http_{r.status_code}", r.text[:200])
    try:
        data = r.json()
    except ValueError as e:
        raise SearchError("search_not_json", str(e)[:200]) from e
    items = data.get("results")
    if not isinstance(items, list):
        raise SearchError("search_shape", "нет поля results")
    out: list[dict] = []
    for item in items:
        url = item.get("url")
        if not url or not valid_url(url):
            continue
        out.append(
            {
                "url": url,
                "title": item.get("title") or "",
                # Длинная сводка — то, что читает модель; короткая — для отчёта.
                "snippet": item.get("summary") or item.get("snippet") or "",
                "engine": "deepseek",
                "published": "",
                "rerank": item.get("rerank_score"),
            }
        )
    return out


def feeds(query: str, limit: int = 10) -> list[dict]:
    """Ленты: Hacker News с настоящими адресами и Google News — только сигнал с датой.

    Google News отдаёт ссылку на собственный редирект, который за согласием
    Google и JS: страницу за ним не загрузить. Поэтому такие находки идут в
    отчёт как `signal` — заголовок, дата, издание, — и в извлечение не попадают.
    """
    return hn(query, limit) + gnews(query, limit)


def hn(query: str, limit: int = 10) -> list[dict]:
    since = int(time.time() - FRESH_DAYS * 86400)
    try:
        r = requests.get(
            "https://hn.algolia.com/api/v1/search_by_date",
            params={
                "query": query,
                "tags": "story",
                "hitsPerPage": min(limit, 50),
                "numericFilters": f"created_at_i>{since}",
            },
            timeout=20,
        )
    except requests.RequestException as e:
        raise SearchError("search_network", str(e)[:200]) from e
    if r.status_code != 200:
        raise SearchError(f"search_http_{r.status_code}", r.text[:200])
    try:
        data = r.json()
    except ValueError as e:
        raise SearchError("search_not_json", str(e)[:200]) from e
    hits = data.get("hits")
    if not isinstance(hits, list):
        raise SearchError("search_shape", "нет поля hits")
    out: list[dict] = []
    for item in hits[:limit]:
        url = item.get("url")
        if not url or not valid_url(url):
            continue
        out.append(
            {
                "url": url,
                "title": item.get("title") or "",
                "snippet": (item.get("story_text") or "")[:400],
                "engine": "hn",
                "published": (item.get("created_at") or "")[:10],
            }
        )
    return out


def gnews(query: str, limit: int = 10) -> list[dict]:
    try:
        r = requests.get(
            "https://news.google.com/rss/search",
            params={"q": query, "hl": "en-US", "gl": "US", "ceid": "US:en"},
            headers={"User-Agent": UA},
            timeout=20,
        )
    except requests.RequestException as e:
        raise SearchError("search_network", str(e)[:200]) from e
    if r.status_code != 200:
        raise SearchError(f"search_http_{r.status_code}", r.text[:200])
    try:
        root = ET.fromstring(r.content)
    except ET.ParseError as e:
        raise SearchError("search_not_xml", str(e)[:200]) from e
    out: list[dict] = []
    for item in root.findall(".//item")[:limit]:
        link = item.findtext("link") or ""
        if not valid_url(link):
            continue
        source = item.find("source")
        out.append(
            {
                "url": link,
                "title": item.findtext("title") or "",
                "snippet": "",
                "engine": "gnews",
                "publisher": (source.get("url") if source is not None else "") or "",
                "published": item.findtext("pubDate") or "",
                "fetchable": False,
            }
        )
    return out


def brave(query: str, limit: int = 10) -> list[dict]:
    """Brave Web Search API: free tier 2000 запросов/месяц, 1 запрос/сек."""
    try:
        r = requests.get(
            "https://api.search.brave.com/res/v1/web/search",
            params={"q": query, "count": min(limit, 20), "freshness": "pm", "country": "us"},
            headers={
                "Accept": "application/json",
                "X-Subscription-Token": api_key("BRAVE_API_KEY"),
                "User-Agent": UA,
            },
            timeout=40,
        )
    except requests.RequestException as e:
        raise SearchError("search_network", str(e)[:200]) from e
    if r.status_code == 429:
        raise SearchError("search_rate_limited", r.text[:200])
    if r.status_code != 200:
        raise SearchError(f"search_http_{r.status_code}", r.text[:200])
    try:
        data = r.json()
    except ValueError as e:
        raise SearchError("search_not_json", str(e)[:200]) from e
    items = ((data.get("web") or {}).get("results")) or []
    out: list[dict] = []
    for item in items[:limit]:
        url = item.get("url")
        if not url or not valid_url(url):
            continue
        out.append(
            {
                "url": url,
                "title": item.get("title") or "",
                "snippet": item.get("description") or "",
                "engine": "brave",
                "published": item.get("age") or "",
            }
        )
    return out


def tavily(query: str, limit: int = 10) -> list[dict]:
    """Tavily Search API: free tier 1000 кредитов/месяц."""
    start = time.strftime("%Y-%m-%d", time.gmtime(time.time() - FRESH_DAYS * 86400))
    try:
        r = requests.post(
            "https://api.tavily.com/search",
            json={
                "api_key": api_key("TAVILY_API_KEY"),
                "query": query,
                "max_results": min(limit, 20),
                "search_depth": "basic",
                "topic": "general",
                "start_date": start,
                "include_raw_content": False,
            },
            headers={"User-Agent": UA},
            timeout=40,
        )
    except requests.RequestException as e:
        raise SearchError("search_network", str(e)[:200]) from e
    if r.status_code == 429:
        raise SearchError("search_rate_limited", r.text[:200])
    if r.status_code != 200:
        raise SearchError(f"search_http_{r.status_code}", r.text[:200])
    try:
        data = r.json()
    except ValueError as e:
        raise SearchError("search_not_json", str(e)[:200]) from e
    items = data.get("results")
    if not isinstance(items, list):
        raise SearchError("search_shape", "нет поля results")
    out: list[dict] = []
    for item in items[:limit]:
        url = item.get("url")
        if not url or not valid_url(url):
            continue
        out.append(
            {
                "url": url,
                "title": item.get("title") or "",
                "snippet": item.get("content") or "",
                "engine": "tavily",
                "published": item.get("published_date") or "",
            }
        )
    return out
