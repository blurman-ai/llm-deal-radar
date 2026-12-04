"""Текст страницы для хэша и для LLM — один и тот же текст (инвариант task-0007)."""

import re

import trafilatura

MIN_TEXT_CHARS = 400
NO_TEXT_EXTRACTED = "trafilatura returned no text"


class TextExtractionError(ValueError):
    pass


def markdown_to_text(markdown: str) -> str:
    """Разметку убираем до строк: цитата ищется в том же тексте, что ушёл в LLM."""
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", markdown)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"`{1,3}", "", text)
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*>\s?", "", text, flags=re.MULTILINE)
    lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def html_to_text(html: str) -> str:
    extracted = trafilatura.extract(
        html,
        include_comments=False,
        include_tables=True,
        favor_recall=True,
    )
    if extracted is None:
        raise TextExtractionError(NO_TEXT_EXTRACTED)
    lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in extracted.splitlines()]
    return "\n".join(line for line in lines if line)
