"""Загрузка страницы и текст для цитат: хэш считается по тому же тексту, что уходит в LLM."""

import hashlib
import os
import pathlib
import re

import requests
from bs4 import BeautifulSoup

UA = "Mozilla/5.0 (X11; Linux x86_64) llm-deal-radar-spike/0.1"
MAX_BYTES = 3_000_000
FETCH_URL = "https://api.deepseek.com/v1/tools/fetch"
# $ за 1000 успешных загрузок; ошибка и таймаут не тарифицируются.
FETCH_PRICE = 0.00075


class PageError(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


def fetch(url: str) -> dict:
    try:
        r = requests.get(
            url,
            headers={"User-Agent": UA, "Accept-Language": "en"},
            timeout=30,
            allow_redirects=True,
        )
    except requests.RequestException as e:
        raise PageError("fetch_network", str(e)[:200]) from e

    if r.status_code != 200:
        raise PageError(f"fetch_http_{r.status_code}")

    ctype = (r.headers.get("content-type") or "").lower()
    if "html" not in ctype and "text/plain" not in ctype:
        raise PageError("fetch_not_html", ctype[:80])

    if len(r.content) > MAX_BYTES:
        raise PageError("fetch_too_big", str(len(r.content)))

    html = r.text
    text = html_to_text(html)
    if len(text) < 400:
        raise PageError("fetch_empty_text", str(len(text)))

    return {
        "url": r.url,
        "status": r.status_code,
        "html": html,
        "text": text,
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "via": "http",
        "cost": 0.0,
    }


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
    raise PageError("fetch_no_key", name)


def fetch_api(url: str) -> dict:
    """Загрузка через Fetch API DeepSeek: страница приходит готовым Markdown."""
    try:
        r = requests.post(
            FETCH_URL,
            json={"url": url},
            headers={"Authorization": f"Bearer {api_key('DEEPSEEK_API_KEY')}", "Content-Type": "application/json"},
            timeout=90,
        )
    except requests.RequestException as e:
        raise PageError("fetch_api_network", str(e)[:200]) from e
    if r.status_code == 429:
        raise PageError("fetch_api_rate_limited", r.text[:200])
    if r.status_code != 200:
        raise PageError(f"fetch_api_http_{r.status_code}", r.text[:200])
    try:
        data = r.json()
    except ValueError as e:
        raise PageError("fetch_api_not_json", str(e)[:200]) from e
    text = markdown_to_text(data.get("content") or "")
    if len(text) < 400:
        raise PageError("fetch_api_empty_text", str(len(text)))
    return {
        "url": url,
        "status": 200,
        "html": "",
        "text": text,
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "title": data.get("title") or "",
        "via": "deepseek",
        "cost": FETCH_PRICE,
    }


def markdown_to_text(md: str) -> str:
    """Разметку убираем до строк: цитата ищется в том же тексте, что ушёл в LLM."""
    md = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", md)
    md = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", md)
    md = re.sub(r"`{1,3}", "", md)
    md = re.sub(r"^\s{0,3}#{1,6}\s*", "", md, flags=re.MULTILINE)
    md = re.sub(r"^\s*[-*+]\s+", "", md, flags=re.MULTILINE)
    md = re.sub(r"^\s*>\s?", "", md, flags=re.MULTILINE)
    lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in md.splitlines()]
    return "\n".join(line for line in lines if line)


def html_to_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "iframe", "form"]):
        tag.decompose()
    raw = soup.get_text("\n")
    lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in raw.splitlines()]
    return "\n".join(line for line in lines if line)
