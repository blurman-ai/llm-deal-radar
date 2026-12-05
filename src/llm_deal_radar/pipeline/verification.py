"""Этап верификации лимитов: прицельный обход бесплатной витрины.

Экономика (требование владельца): верифицируем только free/unlimited-добычу,
в порядке давности последней проверки, с потолком целей на прогон.
Наблюдения пишутся с цитатами, проверенными кодом, — тот же контур
недоверия, что и у предложений.
"""

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import structlog

from llm_deal_radar.domain import LimitConfidence
from llm_deal_radar.extraction.verify import check_quote
from llm_deal_radar.storage.limits import LimitObservation, insert_limit_observation

logger = structlog.get_logger(__name__)

TARGET_TYPES = ("free_api", "trial_credits", "free_preview", "subscription")
MAX_TARGETS_PER_RUN = 8
MAX_SEARCH_RESULTS = 4

USER_REPORT_HOSTS = ("reddit.com", "github.com", "news.ycombinator.com", "x.com", "twitter.com")


@dataclass(frozen=True)
class VerificationTarget:
    offer_id: int
    provider: str
    model_id: str
    product_name: str
    offer_type: str


def select_verification_targets(
    connection: sqlite3.Connection, limit: int = MAX_TARGETS_PER_RUN
) -> list[VerificationTarget]:
    """Добыча витрины в порядке давности проверки: сначала никогда не проверенные."""
    rows = connection.execute(
        """
        SELECT o.id, o.provider, o.model_id, o.product_name, o.offer_type,
               MAX(lo.checked_at) AS last_checked
        FROM offers o
        LEFT JOIN limit_observations lo ON lo.offer_id = o.id
        WHERE o.offer_type IN ('free_api', 'trial_credits', 'free_preview')
          AND o.provider NOT IN ('Metabase')
        GROUP BY o.id
        ORDER BY last_checked IS NOT NULL, last_checked ASC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [
        VerificationTarget(
            offer_id=int(row["id"]),
            provider=str(row["provider"]),
            model_id=str(row["model_id"] or ""),
            product_name=str(row["product_name"] or ""),
            offer_type=str(row["offer_type"]),
        )
        for row in rows
    ]


def verification_queries(target: VerificationTarget) -> tuple[str, ...]:
    subject = target.model_id or target.product_name or target.provider
    return (
        f'"{subject}" "free tier" rate limits',
        f'"{subject}" requests per day quota',
        f"{target.provider} {target.product_name} free tier limits",
    )


def parse_limits_answer(answer: str) -> list[dict[str, Any]]:
    """JSON-список лимитов из ответа модели; битые элементы отбрасываются."""
    start = answer.find("{")
    end = answer.rfind("}")
    if start < 0 or end <= start:
        return []
    try:
        payload = json.loads(answer[start : end + 1])
    except json.JSONDecodeError:
        return []
    items = payload.get("limits") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict) and item.get("quote")]


def observation_from_item(
    item: dict[str, Any],
    target: VerificationTarget,
    source_url: str,
    evidence_id: int | None,
    run_id: int,
) -> LimitObservation | None:
    quote = str(item.get("quote") or "").strip()
    if not quote:
        return None
    host_kind = "declared"
    confidence = LimitConfidence.OFFICIAL
    if (
        any(host in source_url for host in USER_REPORT_HOSTS)
        or str(item.get("limit_kind")) == "observed"
    ):
        host_kind = "observed"
        confidence = LimitConfidence.REPORTED
    raw_value = item.get("value")
    try:
        value = float(raw_value) if raw_value is not None else None
    except (TypeError, ValueError):
        value = None
    return LimitObservation(
        offer_id=target.offer_id,
        metric=str(item.get("metric") or "other"),
        value=value,
        value_text=str(item.get("value_text")) if item.get("value_text") is not None else None,
        unit=str(item.get("unit")) if item.get("unit") else None,
        window=str(item.get("window")) if item.get("window") else None,
        scope=str(item.get("scope")) if item.get("scope") else None,
        plan=str(item.get("plan") or target.product_name or "") or None,
        model_id=str(item.get("model_id") or target.model_id or "") or None,
        endpoint=None,
        limit_kind=host_kind,
        confidence=confidence,
        source_url=source_url,
        source_type="user_report" if confidence is LimitConfidence.REPORTED else "official_doc",
        excerpt=quote[:500],
        evidence_id=evidence_id,
        verification_run_id=run_id,
    )


def verify_target_with_pages(
    connection: sqlite3.Connection,
    target: VerificationTarget,
    pages: list[tuple[str, str]],
    answer_for: dict[str, str],
    run_id: int,
    at: datetime,
) -> int:
    """Ядро без сети: pages = [(url, text)], answer_for: url → ответ модели.

    Цитаты проверяются кодом; неподтверждённые лимиты не пишутся.
    """
    written = 0
    for url, text in pages:
        answer = answer_for.get(url, "")
        for item in parse_limits_answer(answer):
            quote = str(item.get("quote") or "")
            if check_quote(quote, text).name != "FOUND":
                logger.info("limit_quote_rejected", url=url[:80], quote=quote[:60])
                continue
            observation = observation_from_item(item, target, url, None, run_id)
            if observation is None:
                continue
            insert_limit_observation(connection, observation, at)
            written += 1
    return written
