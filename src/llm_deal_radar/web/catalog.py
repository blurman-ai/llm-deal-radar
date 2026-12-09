"""Чтение каталога для дашборда — только SELECT, запись остаётся в pipeline."""

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from llm_deal_radar.domain.exclusions import is_excluded
from llm_deal_radar.domain.hot import HotOfferFacts
from llm_deal_radar.domain.offers import SUBSCRIPTION_FAMILY_TYPES, ChangeStatus
from llm_deal_radar.domain.quality import quality_for
from llm_deal_radar.domain.value import (
    api_value_metric,
    blended_price_per_million,
    cost_group,
)


@dataclass(frozen=True)
class OfferRow:
    offer_key: str
    offer_id: int
    unlimited_state: str
    provider: str
    model_id: str
    product_name: str
    offer_type: str
    change_status: str
    input_price: float | None
    output_price: float | None
    subscription_price: float | None
    unlimited: bool
    ends_at: str | None
    conditions: str | None
    quote: str | None
    evidence_url: str | None
    checked_at: str
    quality: float | None
    quality_source: str | None
    blended: float | None
    value_metric: float | None
    group_key: str
    conflict: bool
    first_seen: str
    is_new: bool
    section: str
    is_dead: bool
    is_unchecked: bool
    is_stale: bool
    limits_compact: str
    limits_detail: tuple[dict[str, str], ...]
    included_value_usd_per_month: float | None
    regular_input_price_usd_per_million: float | None
    regular_output_price_usd_per_million: float | None
    access_price_usd_per_month: float | None
    evidence_official: bool
    community_limits: str = ""
    first_status: str = ""


@dataclass(frozen=True)
class RunBanner:
    state: str
    finished_at: str | None
    cost_usd: float
    age_hours: float | None
    failure_code: str | None


def _payload_float(payload: dict[str, object], key: str) -> float | None:
    if key not in payload:
        return None
    value = payload[key]
    if value is None:
        return None
    if isinstance(value, int | float | str):
        return float(str(value))
    raise ValueError(PAYLOAD_FIELD_NOT_NUMERIC, key)


def _payload_dict(raw: str | None) -> dict[str, object]:
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


CONFIDENCE_MARKS = {
    "official": "",
    "tested": "\u2713",
    "corroborated": "\u2021",
    "reported": "\u2020",
    "conflicting": "\u26a1",
    "unknown": "?",
}

METRIC_ORDER = ("rpd", "rpm", "tpd", "tpm", "credits", "context", "concurrency")
MAX_COMPACT_VALUE_CHARS = 18
PAYLOAD_FIELD_NOT_NUMERIC = "payload field is not numeric"


QUOTA_METRICS = {"rpd", "rpm", "tpd", "tpm", "credits", "concurrency"}
STRONG_CONFIDENCE = {"official", "tested", "corroborated"}


def unlimited_confidence(claimed: bool, observations: list[dict[str, str]]) -> str:  # noqa: FBT001
    """Статус заявки на безлимит: confirmed / contradicted / unverified.

    «Unlimited» со страницы — заявка, а не факт: верхняя полка витрины только
    при подтверждении сильным наблюдением, числовая квота опровергает заявку.
    """
    if not claimed:
        return "absent"
    contradicting = any(
        item["metric"] in QUOTA_METRICS
        and (item["value"] or item["value_text"])
        and item["confidence"] in STRONG_CONFIDENCE
        for item in observations
    )
    if contradicting:
        return "contradicted"
    confirming = any(
        "unlimited" in (item["value_text"] or "").lower()
        and item["confidence"] in STRONG_CONFIDENCE
        for item in observations
    )
    if confirming:
        return "confirmed"
    return "unverified"


def load_limits_index(connection: sqlite3.Connection) -> dict[str, list[dict[str, str]]]:
    """Активные наблюдения лимитов по offer_key — чтение витрины, не запись."""
    rows = connection.execute(
        """
        SELECT o.offer_key, lo.metric, lo.value, lo.value_text, lo.unit, lo.window,
               lo.confidence, lo.source_url, lo.excerpt, lo.checked_at, lo.limit_kind
        FROM limit_observations lo
        JOIN offers o ON o.id = lo.offer_id
        WHERE lo.state = 'active'
        ORDER BY o.offer_key, lo.metric
        """
    ).fetchall()
    index: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        index.setdefault(str(row["offer_key"]), []).append(
            {
                "metric": str(row["metric"]),
                "value": str(row["value"]) if row["value"] is not None else "",
                "value_text": str(row["value_text"] or ""),
                "unit": str(row["unit"] or ""),
                "window": str(row["window"] or ""),
                "confidence": str(row["confidence"]),
                "source_url": str(row["source_url"] or ""),
                "excerpt": str(row["excerpt"] or ""),
                "checked_at": str(row["checked_at"] or "")[:10],
                "limit_kind": str(row["limit_kind"] or ""),
            }
        )
    return index


def _compact_value(text: str, number: str) -> str:
    """Короткий текст как есть; длинный — числом («50 requests per day…» → 50)."""
    if text and len(text) <= MAX_COMPACT_VALUE_CHARS:
        return text
    try:
        value = float(number)
    except ValueError:
        value = None
    if value is not None:
        return f"{value:,.0f}" if value.is_integer() else f"{value:g}"
    if not text:
        return "?"
    return text[: MAX_COMPACT_VALUE_CHARS - 2] + "…"


def compact_limits(observations: list[dict[str, str]]) -> str:
    """Компактная ячейка: rpd 20 — знак достоверности у каждого значения."""
    if not observations:
        return ""
    by_metric: dict[str, dict[str, str]] = {}
    for item in observations:
        metric = item["metric"]
        if metric not in by_metric or item["confidence"] in {"official", "tested"}:
            by_metric[metric] = item
    parts: list[str] = []
    for metric in METRIC_ORDER:
        found = by_metric.get(metric)
        if found is None:
            continue
        obs: dict[str, str] = found
        value = _compact_value(obs["value_text"], obs["value"])
        mark = CONFIDENCE_MARKS.get(obs["confidence"], "?")
        parts.append(f"{metric} {value}{mark}")
    return " · ".join(parts[:4])


def community_limits(payload: dict[str, object]) -> str:
    """Лимит из каталога сообщества (cheahjs, Free LLM API Hub) — не наблюдение."""
    extra = payload.get("extra")
    limits = extra.get("limits") if isinstance(extra, dict) else None
    return " ".join(str(limits).split()) if limits else ""


def latest_offer_rows(connection: sqlite3.Connection) -> list[OfferRow]:
    rows = connection.execute(
        """
        SELECT offers.id AS offer_id, offers.offer_key, offers.provider,
               offers.model_id, offers.product_name,
               offers.created_at AS first_seen,
               (SELECT s3.change_status FROM offer_snapshots s3
                WHERE s3.offer_id = offers.id ORDER BY s3.id LIMIT 1) AS first_status,
               offers.offer_type, s.change_status, s.payload_json, s.checked_at,
               s.input_price_usd_per_million, s.output_price_usd_per_million,
               s.evidence_id,
               e.url AS evidence_url, e.quote AS evidence_quote,
               CASE WHEN evidence_source.official = 1 THEN 1 ELSE 0 END AS evidence_official
        FROM offers
        JOIN offer_snapshots s ON s.offer_id = offers.id
        LEFT JOIN evidence e ON e.id = s.evidence_id
        LEFT JOIN sources evidence_source ON evidence_source.id = e.source_id
        WHERE s.id = (SELECT MAX(s2.id) FROM offer_snapshots s2 WHERE s2.offer_id = offers.id)
        ORDER BY offers.provider, offers.model_id
        """
    ).fetchall()
    limits_index = load_limits_index(connection)
    out: list[OfferRow] = []
    for row in rows:
        payload = _payload_dict(row["payload_json"])
        model_id = str(row["model_id"])
        rating = quality_for(model_id)
        quality = rating.score if rating else None
        input_price = row["input_price_usd_per_million"]
        output_price = row["output_price_usd_per_million"]
        blended = blended_price_per_million(input_price, output_price)
        unlimited = bool(payload.get("unlimited"))
        subscription_raw_for_group = payload.get("subscription_price_usd_per_month")
        subscription_for_group = (
            float(str(subscription_raw_for_group))
            if isinstance(subscription_raw_for_group, int | float | str)
            else None
        )
        observations = limits_index.get(str(row["offer_key"]), [])
        unlimited_state = unlimited_confidence(unlimited, observations)
        unlimited_for_group = unlimited and unlimited_state == "confirmed"
        group = cost_group(
            unlimited_for_group, blended, subscription_for_group, str(row["offer_type"])
        )
        subscription_raw = payload.get("subscription_price_usd_per_month")
        subscription_price = (
            float(str(subscription_raw))
            if isinstance(subscription_raw, int | float | str)
            else None
        )
        ends_at = payload.get("ends_at")
        conditions = payload.get("conditions")
        payload_quote = payload.get("quote")
        out.append(
            OfferRow(
                offer_key=str(row["offer_key"]),
                offer_id=int(row["offer_id"]),
                unlimited_state=unlimited_state,
                provider=str(row["provider"]),
                model_id=model_id,
                product_name=str(row["product_name"]),
                offer_type=str(row["offer_type"]),
                change_status=str(row["change_status"]),
                input_price=input_price,
                output_price=output_price,
                subscription_price=subscription_price,
                unlimited=unlimited,
                ends_at=str(ends_at) if ends_at else None,
                conditions=str(conditions) if conditions else None,
                quote=str(row["evidence_quote"] or payload_quote or "") or None,
                evidence_url=row["evidence_url"],
                checked_at=str(row["checked_at"]),
                quality=quality,
                quality_source=rating.source if rating else None,
                blended=blended,
                value_metric=api_value_metric(blended, quality),
                group_key=group.key,
                conflict=False,
                first_seen=str(row["first_seen"] or ""),
                is_new=False,
                section=section_of(str(row["offer_type"])),
                is_dead=str(row["change_status"]) == "НЕДОСТУПНА",
                is_unchecked=str(row["change_status"]) == "НЕ ПРОВЕРЕНА",
                is_stale=False,
                limits_compact=compact_limits(limits_index.get(str(row["offer_key"]), [])),
                limits_detail=tuple(limits_index.get(str(row["offer_key"]), [])),
                included_value_usd_per_month=_payload_float(
                    payload, "included_value_usd_per_month"
                ),
                regular_input_price_usd_per_million=_payload_float(
                    payload, "regular_input_price_usd_per_million"
                ),
                regular_output_price_usd_per_million=_payload_float(
                    payload, "regular_output_price_usd_per_million"
                ),
                access_price_usd_per_month=_payload_float(payload, "access_price_usd_per_month"),
                evidence_official=bool(row["evidence_official"]),
                community_limits=community_limits(payload),
                first_status=str(row["first_status"] or ""),
            )
        )
    out = [row for row in out if not is_excluded(row.provider, row.product_name)]
    return _mark_conflicts(out)


def _mark_conflicts(rows: list[OfferRow]) -> list[OfferRow]:
    """Противоречие: у одного предложения в живых утверждениях разные цены."""
    return rows


def mark_conflicts_from_assertions(
    connection: sqlite3.Connection, rows: list[OfferRow]
) -> list[OfferRow]:
    """Разные подтверждённые цены одной модели — показываем как противоречие."""
    verified = connection.execute(
        """
        SELECT offer_id, payload_json FROM assertions
        WHERE state = 'verified'
        """
    ).fetchall()
    prices_by_offer: dict[int, set[tuple[object, ...]]] = {}
    for row in verified:
        payload = _payload_dict(row["payload_json"])
        price = (
            payload.get("input_price_usd_per_million"),
            payload.get("output_price_usd_per_million"),
            payload.get("subscription_price_usd_per_month"),
        )
        prices_by_offer.setdefault(row["offer_id"], set()).add(price)
    conflicted_keys: set[str] = set()
    key_rows = connection.execute("SELECT id, offer_key FROM offers").fetchall()
    for key_row in key_rows:
        prices = prices_by_offer.get(key_row["id"], set())
        if len(prices) > 1:
            conflicted_keys.add(key_row["offer_key"])
    return [
        OfferRow(**{**row.__dict__, "conflict": row.offer_key in conflicted_keys}) for row in rows
    ]


AGENT_TYPES = SUBSCRIPTION_FAMILY_TYPES
NEW_DAYS = 7
NEW_STATUS = ChangeStatus.NEW.value
STALE_DAYS = 14


def section_of(offer_type: str) -> str:
    return "agents" if offer_type in AGENT_TYPES else "api"


def mark_new(rows: list[OfferRow], now: datetime) -> list[OfferRow]:
    from datetime import timedelta

    edge = now - timedelta(days=NEW_DAYS)
    stale_edge = now - timedelta(days=STALE_DAYS)
    out: list[OfferRow] = []
    for row in rows:
        is_new = False
        is_stale = False
        try:
            seen_dt = datetime.fromisoformat(str(row.first_seen).replace("Z", "+00:00"))
            if seen_dt.tzinfo is None:
                seen_dt = seen_dt.replace(tzinfo=edge.tzinfo)
            is_new = seen_dt >= edge and row.first_status == NEW_STATUS
        except ValueError:
            is_new = False
        try:
            checked_dt = datetime.fromisoformat(str(row.checked_at).replace("Z", "+00:00"))
            if checked_dt.tzinfo is None:
                checked_dt = checked_dt.replace(tzinfo=edge.tzinfo)
            is_stale = checked_dt < stale_edge
        except ValueError:
            is_stale = False
        out.append(OfferRow(**{**row.__dict__, "is_new": is_new, "is_stale": is_stale}))
    return out


def hot_facts_from_rows(rows: list[OfferRow]) -> list[HotOfferFacts]:
    return [
        HotOfferFacts(
            offer_key=row.offer_key,
            provider=row.provider,
            model_id=row.model_id,
            product_name=row.product_name,
            offer_type=row.offer_type,
            subscription_price=row.subscription_price,
            input_price=row.input_price,
            output_price=row.output_price,
            included_value_usd_per_month=row.included_value_usd_per_month,
            regular_input_price_usd_per_million=row.regular_input_price_usd_per_million,
            regular_output_price_usd_per_million=row.regular_output_price_usd_per_million,
            access_price_usd_per_month=row.access_price_usd_per_month,
            quality=row.quality,
            unlimited=row.unlimited,
            ends_at=row.ends_at,
            conditions=row.conditions,
            quote=row.quote,
            evidence_url=row.evidence_url,
            evidence_official=row.evidence_official,
        )
        for row in rows
    ]


def catalog_rows(connection: sqlite3.Connection, now: datetime) -> list[OfferRow]:
    rows = mark_conflicts_from_assertions(connection, latest_offer_rows(connection))
    return mark_new(rows, now)


def last_run_banner(connection: sqlite3.Connection, now: datetime) -> RunBanner | None:
    row = connection.execute(
        """
        SELECT state, finished_at, cost_usd, failure_code FROM runs
        WHERE finished_at IS NOT NULL ORDER BY id DESC LIMIT 1
        """
    ).fetchone()
    if row is None:
        return None
    age_hours: float | None = None
    finished = row["finished_at"]
    if finished:
        try:
            finished_dt = datetime.fromisoformat(str(finished))
            age_hours = round((now - finished_dt).total_seconds() / 3600, 1)
        except ValueError:
            age_hours = None
    return RunBanner(
        state=str(row["state"]),
        finished_at=str(finished) if finished else None,
        cost_usd=float(row["cost_usd"] or 0),
        age_hours=age_hours,
        failure_code=row["failure_code"],
    )
