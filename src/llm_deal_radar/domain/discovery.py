"""Сетка запросов и отбор кандидатов — чистые функции без ввода-вывода.

Семейства и ключевые слова — из specs/evidence.md; порядок «ключевое слово
снаружи, семейство внутри» — урок спайка task-0002: при бюджете в 44 запроса
каждое слово встречается хотя бы трижды с разными семействами.
"""

from urllib.parse import urlsplit, urlunsplit

FAMILIES: tuple[str, ...] = (
    "DeepSeek",
    "GLM",
    "Kimi",
    "MiniMax",
    "Qwen",
    "SWE",
    "Devin",
    "Cursor",
    "OpenCode",
    "OpenRouter",
    "NVIDIA NIM",
    "Groq",
    "Google AI Studio",
    "Mistral",
    "SambaNova",
    "Cerebras",
    "Cloudflare Workers AI",
    "Kilo",
    "Cline",
    "Codex",
    "Claude Code",
    "Gemini CLI",
)

KEYWORDS: tuple[str, ...] = (
    "free",
    "unlimited",
    "promo",
    "free until",
    "credits",
    "coding plan",
    "price cut",
    "discount",
    "% off",
    "off-peak",
    "unlimited tokens",
    "deal",
    "included",
    "allowance",
    "включили",
)

GENERAL: tuple[str, ...] = (
    "coding agent promo credits deal included",
    "LLM API promo credits deal included",
    "free unlimited tokens coding agent",
    "LLM API free tier credits",
    "coding agent unlimited plan promo",
    "free LLM API no credit card",
    "LLM API price cut discount",
    "free tokens developer promo",
    "site:reddit.com/r/ChatGPTCoding coding agent promo credits deal",
    "site:reddit.com/r/LocalLLaMA LLM API free credits deal",
    "AI coding subscription included tokens deal",
    "кодинг агент включили токены промо",
)

OFFER_WORDS: tuple[str, ...] = (
    "free",
    "unlimited",
    "promo",
    "discount",
    "credit",
    "price",
    "% off",
    "off-peak",
    "trial",
    "no credit card",
    "included",
    "deal",
    "allowance",
    "включили",
)

KNOWN_DOMAINS: tuple[str, ...] = (
    "devin.ai",
    "cursor.com",
    "opencode.ai",
    "openrouter.ai",
    "deepseek.com",
    "groq.com",
    "mistral.ai",
    "cerebras.ai",
    "nvidia.com",
    "cloudflare.com",
    "cline.bot",
    "kilo.ai",
    "z.ai",
    "kimi.com",
    "minimax.io",
    "qwen.ai",
    "sambanova.ai",
    "google.dev",
    "anthropic.com",
    "openai.com",
)

OFFER_WORD_SCORE = 3
KNOWN_DOMAIN_SCORE = 5
PER_HOST_CAP = 3


def build_grid(limit: int, extra_terms: tuple[str, ...] = ()) -> list[tuple[str, str]]:
    """(запрос, откуда он) — сначала общие, потом снежный ком, потом сетка."""
    out: list[tuple[str, str]] = [(q, "general") for q in GENERAL]
    for term in extra_terms:
        out.append((f"{term} free", f"snowball:{term}"))
        out.append((f"{term} promo", f"snowball:{term}"))
    for keyword in KEYWORDS:
        for family in FAMILIES:
            out.append((f"{family} {keyword}", f"grid:{family}"))
    seen: set[str] = set()
    unique: list[tuple[str, str]] = []
    for query, source in out:
        if query not in seen:
            seen.add(query)
            unique.append((query, source))
    return unique[:limit]


def norm_url(url: str) -> str:
    parts = urlsplit(url)
    query = "&".join(
        pair
        for pair in parts.query.split("&")
        if pair and not pair.startswith(("utm_", "ref=", "fbclid"))
    )
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path, query, ""))


def score_candidate(url: str, title: str, snippet: str, rerank_score: float | None) -> int:
    hay = f"{title} {snippet}".lower()
    value = sum(OFFER_WORD_SCORE for word in OFFER_WORDS if word in hay)
    host = urlsplit(url).netloc.lower()
    if any(host.endswith(domain) for domain in KNOWN_DOMAINS):
        value += KNOWN_DOMAIN_SCORE
    if rerank_score is not None and rerank_score >= 1.5:  # noqa: PLR2004 — порог спайка 04.12
        value += OFFER_WORD_SCORE
    return value


def host_of(url: str) -> str:
    return urlsplit(url).netloc.lower()


def select_candidates(
    scored: list[tuple[str, int, bool]],
    max_pages: int,
    per_host_cap: int = PER_HOST_CAP,
) -> list[str]:
    """scored — (url, счёт, fetchable) по убыванию счёта; не больше cap страниц с хоста."""
    selected: list[str] = []
    per_host: dict[str, int] = {}
    for url, _score, fetchable in scored:
        if not fetchable:
            continue
        host = host_of(url)
        if per_host.get(host, 0) >= per_host_cap:
            continue
        per_host[host] = per_host.get(host, 0) + 1
        selected.append(url)
        if len(selected) >= max_pages:
            break
    return selected
