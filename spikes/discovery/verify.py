"""Проверка цитаты кодом: она обязана найтись в сохранённом тексте источника."""

import re


def squash(text: str) -> str:
    """Пробелы, кавычки и тире приводятся к одной форме: различие вёрстки — не различие цитаты."""
    text = text.replace("\u00a0", " ").replace("\u2019", "'").replace("\u2018", "'")
    text = text.replace("\u201c", '"').replace("\u201d", '"')
    text = text.replace("\u2013", "-").replace("\u2014", "-")
    return re.sub(r"\s+", " ", text).strip().lower()


def check(quote: str, source_text: str) -> dict:
    q = squash(quote)
    if not q:
        return {"verified": False, "reason": "quote_empty"}
    if len(q) < 20:
        return {"verified": False, "reason": "quote_too_short"}
    if q in squash(source_text):
        return {"verified": True, "reason": "found"}
    return {"verified": False, "reason": "not_in_text"}
