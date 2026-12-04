"""Сетка запросов спайка. Ответ не знает: названий акций здесь нет.

Семейства и продукты — из начального списка specs/evidence.md; ключевые слова —
из канала «сетка запросов» того же файла. Порядок детерминированный, чтобы прогон
повторялся.
"""

FAMILIES = [
    "DeepSeek", "GLM", "Kimi", "MiniMax", "Qwen", "SWE", "Devin", "Cursor",
    "OpenCode", "OpenRouter", "NVIDIA NIM", "Groq", "Google AI Studio",
    "Mistral", "SambaNova", "Cerebras", "Cloudflare Workers AI", "Kilo",
    "Cline", "Codex", "Claude Code", "Gemini CLI",
]

KEYWORDS = [
    "free", "unlimited", "promo", "free until", "credits", "coding plan",
    "price cut", "discount", "% off", "off-peak", "unlimited tokens",
]

# Общие запросы без названий продуктов: новый провайдер ищется так же, как известный.
GENERAL = [
    "free unlimited tokens coding agent",
    "LLM API free tier credits",
    "coding agent unlimited plan promo",
    "free LLM API no credit card",
    "LLM API price cut discount",
    "free tokens developer promo",
]


def build(limit: int) -> list[tuple[str, str]]:
    """(запрос, откуда он) — сначала общие, потом сетка.

    Порядок: ключевое слово снаружи, семейство внутри. Так при бюджете в 44
    запроса каждое ключевое слово встречается хотя бы три раза с разными
    семействами, а не два семейства со всеми ключевыми словами: в прогонах
    04.12.2026 «free until» досталось только MiniMax и Kilo.
    """
    out: list[tuple[str, str]] = [(q, "general") for q in GENERAL]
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
