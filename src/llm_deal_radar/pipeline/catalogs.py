import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime

import structlog

from llm_deal_radar.domain import (
    CatalogParseResult,
    FailureCode,
    SourceCheckState,
    SourceKind,
    SourceState,
)
from llm_deal_radar.pipeline.offer_diff import (
    mark_missing_offers_unavailable,
    mark_source_offers_unchecked,
    observation_status,
    record_observation_change,
    source_has_successful_check_before,
)
from llm_deal_radar.pipeline.source_check import (
    SourceCheckTransitionData,
    create_source_check,
    transition_source_check,
)
from llm_deal_radar.pipeline.source_registry import (
    SourceDefinition,
    create_source,
    fetch_source_by_key,
)
from llm_deal_radar.sources.catalogs.registry import CATALOG_COLLECTORS, CatalogCollector
from llm_deal_radar.sources.http import Fetcher, FetchFailure, HttpxFetcher
from llm_deal_radar.storage.evidence import insert_evidence, latest_evidence
from llm_deal_radar.storage.offers import insert_offer_snapshot, upsert_offer

ClockValue = datetime
EMPTY_CATALOG = "empty catalog"


@dataclass(frozen=True)
class CatalogRunSummary:
    entries_seen: int
    offers_seen: int
    offers_written: int
    failed_sources: int


def ensure_catalog_source(
    connection: sqlite3.Connection,
    collector: CatalogCollector,
    at: datetime,
) -> int:
    existing = fetch_source_by_key(connection, collector.key)
    if existing is not None:
        return existing.id
    return create_source(
        connection,
        SourceDefinition(
            key=collector.key,
            kind=SourceKind.CATALOG,
            name=collector.name,
            url=collector.url,
            official=collector.official,
            initial_state=SourceState.ACTIVE,
        ),
        at,
    )


def persist_offers(
    connection: sqlite3.Connection,
    parse_result: CatalogParseResult,
    run_id: int,
    evidence_id: int,
    at: datetime,
    source_id: int,
) -> tuple[int, set[str]]:
    written = 0
    present_offer_keys: set[str] = set()
    for offer in parse_result.offers:
        if offer.offer_type is None:
            continue
        present_offer_keys.add(offer.offer_key)
        upsert = upsert_offer(connection, offer, run_id, at)
        payload_json = offer.payload()
        status, previous = observation_status(
            connection,
            upsert.offer_id,
            created=upsert.created,
            run_id=run_id,
            payload_json=payload_json,
            source_has_history=source_has_successful_check_before(connection, source_id, run_id),
        )
        insert_offer_snapshot(
            connection,
            upsert.offer_id,
            run_id,
            evidence_id,
            offer,
            at,
            status,
        )
        record_observation_change(
            connection,
            upsert.offer_id,
            run_id,
            status,
            previous,
            float(offer.input_price) if offer.input_price is not None else None,
            float(offer.output_price) if offer.output_price is not None else None,
            at,
        )
        written += 1
    return written, present_offer_keys


def transition_failed_check(
    connection: sqlite3.Connection,
    check_id: int,
    failure: FetchFailure,
    at: datetime,
) -> None:
    transition_source_check(
        connection,
        check_id,
        SourceCheckState.FAILED,
        SourceCheckTransitionData(
            at=at,
            failure_code=failure.failure_code,
            http_status=failure.http_status,
        ),
    )


def process_collector(
    connection: sqlite3.Connection,
    collector: CatalogCollector,
    run_id: int,
    fetcher: Fetcher,
    at: datetime,
) -> tuple[int, int, int, bool]:
    logger = structlog.get_logger(__name__)
    source_id = ensure_catalog_source(connection, collector, at)
    check_id = create_source_check(connection, run_id, source_id, at)
    transition_source_check(
        connection,
        check_id,
        SourceCheckState.FETCHING,
        SourceCheckTransitionData(at=at),
    )
    try:
        fetched = fetcher.fetch(collector.url)
    except FetchFailure as failure:
        mark_source_offers_unchecked(connection, source_id, run_id, at)
        transition_failed_check(connection, check_id, failure, at)
        logger.info(
            "source_check_failed",
            source=collector.key,
            failure_code=failure.failure_code.value,
            http_status=failure.http_status,
        )
        return 0, 0, 0, False
    try:
        parse_result = collector.parser(fetched.text)
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        parse_failure = FetchFailure(
            FailureCode.PARSE_ERROR,
            fetched.http_status,
            type(exc).__name__,
        )
        transition_failed_check(connection, check_id, parse_failure, at)
        return 0, 0, 0, False
    if parse_result.entries_seen == 0:
        empty_failure = FetchFailure(FailureCode.PARSE_ERROR, fetched.http_status, EMPTY_CATALOG)
        transition_failed_check(connection, check_id, empty_failure, at)
        return 0, 0, 0, False
    content_hash = hashlib.sha256(fetched.text.encode("utf-8")).hexdigest()
    previous = latest_evidence(connection, source_id)
    evidence_id = insert_evidence(
        connection,
        source_id,
        collector.url,
        at,
        content_hash,
        fetched.text,
    )
    written, present_offer_keys = persist_offers(
        connection,
        parse_result,
        run_id,
        evidence_id,
        at,
        source_id,
    )
    if collector.official:
        mark_missing_offers_unavailable(
            connection,
            source_id,
            run_id,
            evidence_id,
            present_offer_keys,
            at,
        )
    final_state = (
        SourceCheckState.UNCHANGED
        if previous is not None and previous[1] == content_hash
        else SourceCheckState.OK
    )
    transition_source_check(
        connection,
        check_id,
        final_state,
        SourceCheckTransitionData(
            at=at,
            http_status=fetched.http_status,
            evidence_id=evidence_id,
            retry_count=fetched.attempts - 1,
        ),
    )
    return parse_result.entries_seen, len(parse_result.offers), written, True


def run_catalog_stage(
    connection: sqlite3.Connection,
    run_id: int,
    clock_value: datetime,
    fetcher: Fetcher | None = None,
    collectors: tuple[CatalogCollector, ...] = CATALOG_COLLECTORS,
) -> CatalogRunSummary:
    active_fetcher = fetcher if fetcher is not None else HttpxFetcher()
    entries_seen = 0
    offers_seen = 0
    offers_written = 0
    failed_sources = 0
    for collector in collectors:
        entries, offers, written, succeeded = process_collector(
            connection,
            collector,
            run_id,
            active_fetcher,
            clock_value,
        )
        entries_seen += entries
        offers_seen += offers
        offers_written += written
        failed_sources += 0 if succeeded else 1
    return CatalogRunSummary(
        entries_seen=entries_seen,
        offers_seen=offers_seen,
        offers_written=offers_written,
        failed_sources=failed_sources,
    )
