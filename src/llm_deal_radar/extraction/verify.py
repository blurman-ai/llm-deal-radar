"""Проверка цитаты кодом: она обязана найтись в сохранённом тексте источника.

Перенос из спайка task-0002 (`spikes/discovery/verify.py`) без изменения правила.
"""

import re
from enum import StrEnum

MIN_QUOTE_CHARS = 20


class QuoteVerdict(StrEnum):
    FOUND = "found"
    QUOTE_EMPTY = "quote_empty"
    QUOTE_TOO_SHORT = "quote_too_short"
    NOT_IN_TEXT = "not_in_text"


def squash(text: str) -> str:
    """Пробелы, кавычки и тире приводятся к одной форме: различие вёрстки — не различие цитаты."""
    text = text.replace("\u00a0", " ").replace("\u2019", "'").replace("\u2018", "'")
    text = text.replace("\u201c", '"').replace("\u201d", '"')
    text = text.replace("\u2013", "-").replace("\u2014", "-")
    return re.sub(r"\s+", " ", text).strip().lower()


def check_quote(quote: str, source_text: str) -> QuoteVerdict:
    squashed = squash(quote)
    if not squashed:
        return QuoteVerdict.QUOTE_EMPTY
    if len(squashed) < MIN_QUOTE_CHARS:
        return QuoteVerdict.QUOTE_TOO_SHORT
    if squashed in squash(source_text):
        return QuoteVerdict.FOUND
    return QuoteVerdict.NOT_IN_TEXT
