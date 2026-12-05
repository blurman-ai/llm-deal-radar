"""Сверка наблюдений лимита одного предмета: достоверность группы.

Правила канона: перепечатка одного отчёта — не второе подтверждение;
CORROBORATED — минимум два независимых первичных наблюдения с сопоставимыми
условиями; несовместимые значения при сопоставимых условиях — CONFLICTING.
"""

from typing import Any
from urllib.parse import urlparse

from llm_deal_radar.domain import LimitConfidence

MIN_CORROBORATING = 2


def source_identity(url: str | None, excerpt: str) -> str:
    """Идентичность источника: домен+авторская часть пути, не полный URL.

    Один и тот же тред reddit по разным ссылкам — один источник. Совпадение
    дословной цитаты у разных URL — перепечатка, считается одним наблюдением.
    """
    if not url:
        return "no-url:" + excerpt[:80]
    host = urlparse(url).netloc.lower().removeprefix("www.")
    path = urlparse(url).path.rstrip("/")
    if "reddit.com" in host and "/comments/" in path:
        return host + path.split("/comments/")[1].split("/")[0]
    if "github.com" in host:
        parts = [p for p in path.split("/") if p]
        return host + "/" + "/".join(parts[:2])
    return host + path


def dedupe_reprints(observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Перепечатки сливаются: одинаковая цитата или один источник — одно наблюдение."""
    seen_sources: set[str] = set()
    seen_excerpts: set[str] = set()
    unique: list[dict[str, Any]] = []
    for obs in observations:
        identity = source_identity(obs.get("source_url"), str(obs.get("excerpt", "")))
        excerpt_key = str(obs.get("excerpt", "")).strip().lower()[:120]
        if identity in seen_sources or (excerpt_key and excerpt_key in seen_excerpts):
            continue
        seen_sources.add(identity)
        if excerpt_key:
            seen_excerpts.add(excerpt_key)
        unique.append(obs)
    return unique


def group_confidence(observations: list[dict[str, Any]]) -> LimitConfidence:
    """Итоговая достоверность группы сопоставимых наблюдений одного предмета."""
    result = LimitConfidence.UNKNOWN
    if observations:
        kinds = {str(o.get("confidence")) for o in observations}
        unique = dedupe_reprints(
            [o for o in observations if str(o.get("confidence")) in {"reported", "official"}]
        )
        values = {str(o.get("value")) for o in unique if o.get("value") is not None}
        comparable = [o for o in unique if str(o.get("confidence")) == "reported"]
        if "tested" in kinds:
            result = LimitConfidence.TESTED
        elif len(comparable) >= MIN_CORROBORATING:
            reported_values = {str(o.get("value")) for o in comparable}
            result = (
                LimitConfidence.CORROBORATED
                if len(reported_values) == 1
                else LimitConfidence.CONFLICTING
            )
        elif len(values) > 1 and len(unique) > 1:
            result = LimitConfidence.CONFLICTING
        elif "official" in kinds:
            result = LimitConfidence.OFFICIAL
        elif "reported" in kinds:
            result = LimitConfidence.REPORTED
    return result
