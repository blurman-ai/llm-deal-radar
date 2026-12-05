"""Общий хвост этапов страниц и обнаружения: проверка цитат, запись предложений.

Извлечённое предложение становится строкой каталога только с цитатой,
найденной кодом в сохранённом тексте (спека evidence.md, инвариант 1).
"""

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from llm_deal_radar.domain import AssertionState
from llm_deal_radar.domain.exclusions import is_excluded
from llm_deal_radar.extraction.offers import ExtractedOffer
from llm_deal_radar.extraction.verify import QuoteVerdict, check_quote
from llm_deal_radar.pipeline.assertions import create_assertion, transition_assertion
from llm_deal_radar.pipeline.offer_diff import (
    observation_status,
    record_observation_change,
    source_has_successful_check_before,
)
from llm_deal_radar.storage.offers import insert_snapshot_values, upsert_offer_by_key

SLUG_RE = re.compile(r"[^a-z0-9]+")


NOISE_KEY_TOKENS = ("-plan", "-tier", "-pricing")


def slug(text: str) -> str:
    return SLUG_RE.sub("-", text.lower()).strip("-")[:60] or "unnamed"


@dataclass(frozen=True)
class ExtractionWriteSummary:
    assertions_total: int
    verified: int
    unverified: int
    offers_written: int


def extracted_offer_key(offer: ExtractedOffer) -> str:
    """Ключ из продукта и типа: акция и тариф одной модели — разные предложения.

    Две цены одной модели — два предложения (спека offers.md); бесплатный период
    и платный тариф одного продукта различаются типом. Одномодельная строка
    получает модель в ключ: квоты разных моделей одного API не склеиваются.
    """
    product_slug = slug(offer.product)
    for noise in NOISE_KEY_TOKENS:
        if product_slug.endswith(noise):
            product_slug = product_slug[: -len(noise)]
    if len(offer.models) == 1:
        model_slug = slug(offer.models[0])
        if model_slug and model_slug not in product_slug:
            product_slug = f"{product_slug}:{model_slug}"
    return f"llm:{slug(offer.provider)}:{product_slug}:{offer.offer_type.value}"


def canonical_payload(offer: ExtractedOffer) -> str:
    return json.dumps(offer.payload(), ensure_ascii=False, sort_keys=True)


def persist_extracted_offers(
    connection: sqlite3.Connection,
    run_id: int,
    evidence_id: int,
    source_check_id: int | None,
    source_id: int,
    offers: tuple[ExtractedOffer, ...],
    page_text: str,
    at: datetime,
) -> ExtractionWriteSummary:
    """Проверка цитат и запись предложений одним проходом.

    Ключ предложения не включает источник: одно и то же предложение, найденное
    на странице и в выдаче поиска, — одна строка каталога (спека offers.md).
    """
    verified_count = 0
    unverified_count = 0
    offers_written = 0
    seen_keys: set[str] = set()
    for offer in offers:
        if is_excluded(offer.provider, offer.product):
            continue
        key = extracted_offer_key(offer)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        assertion_id = create_assertion(connection, run_id, evidence_id, source_check_id, offer, at)
        verdict = check_quote(offer.quote, page_text)
        if verdict is not QuoteVerdict.FOUND:
            transition_assertion(
                connection,
                assertion_id,
                AssertionState.UNVERIFIED,
                at=at,
                verdict=verdict,
            )
            unverified_count += 1
            continue
        offer_id = upsert_extracted_offer(connection, offer, run_id, at)
        transition_assertion(
            connection,
            assertion_id,
            AssertionState.VERIFIED,
            at=at,
            verdict=verdict,
            offer_id=offer_id,
        )
        verified_count += 1
        payload_json = canonical_payload(offer)
        created = offer_created_in_run(connection, offer_id, run_id)
        status, previous = observation_status(
            connection,
            offer_id,
            created=created,
            run_id=run_id,
            payload_json=payload_json,
            source_has_history=source_has_successful_check_before(connection, source_id, run_id),
        )
        insert_snapshot_values(
            connection=connection,
            offer_id=offer_id,
            run_id=run_id,
            evidence_id=evidence_id,
            change_status=status,
            payload_json=payload_json,
            at=at,
            input_price=offer.input_price_usd_per_million,
            output_price=offer.output_price_usd_per_million,
            source_price_unit="usd_per_million_tokens",
            source_input_price=offer.input_price_usd_per_million,
            source_output_price=offer.output_price_usd_per_million,
        )
        record_observation_change(
            connection,
            offer_id,
            run_id,
            status,
            previous,
            offer.input_price_usd_per_million,
            offer.output_price_usd_per_million,
            at,
        )
        offers_written += 1
    return ExtractionWriteSummary(
        assertions_total=len(offers),
        verified=verified_count,
        unverified=unverified_count,
        offers_written=offers_written,
    )


def offer_created_in_run(connection: sqlite3.Connection, offer_id: int, run_id: int) -> bool:
    row = connection.execute(
        "SELECT first_seen_run_id FROM offers WHERE id = ?", (offer_id,)
    ).fetchone()
    if row is None:
        return True
    first_seen = row["first_seen_run_id"]
    return isinstance(first_seen, int) and first_seen == run_id


def upsert_extracted_offer(
    connection: sqlite3.Connection,
    offer: ExtractedOffer,
    run_id: int,
    at: datetime,
) -> int:
    label = offer.models[0] if offer.models else offer.product
    upsert = upsert_offer_by_key(
        connection,
        extracted_offer_key(offer),
        offer.provider,
        label,
        offer.product,
        offer.offer_type,
        "",
        run_id,
        at,
    )
    return upsert.offer_id


def decimal_or_none(value: float | None) -> Decimal | None:
    return Decimal(str(value)) if value is not None else None
