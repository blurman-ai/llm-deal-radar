"""Этап тарифных страниц: слежение по хэшу, извлечение только изменившихся.

Страница уходит в LLM, только если хэш текста изменился (спека runs.md, этап 2).
Неизменная страница не тратит токены: снимки переносятся копией со статусом
`БЕЗ ИЗМЕНЕНИЙ`, проверка закрывается `unchanged`.
"""

import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

import structlog

from llm_deal_radar.domain import (
    ChangeStatus,
    FailureCode,
    SourceCheckState,
    SourceKind,
    SourceState,
)
from llm_deal_radar.extraction.deepseek import (
    ExtractionError,
    ExtractionResult,
    estimate_extraction_cost_usd,
)
from llm_deal_radar.pipeline.disappearance import mark_missing_offers
from llm_deal_radar.pipeline.extraction_stage import persist_extracted_offers
from llm_deal_radar.pipeline.offer_diff import mark_source_offers_unchecked
from llm_deal_radar.pipeline.run_state import record_run_usage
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
from llm_deal_radar.sources.deepseek_fetch import PageFetchError, fetch_page
from llm_deal_radar.sources.http import Fetcher
from llm_deal_radar.sources.pages.registry import PRICING_PAGES, PricingPage
from llm_deal_radar.storage.evidence import insert_evidence, latest_evidence
from llm_deal_radar.storage.offers import copy_observation_snapshot, latest_source_observations

FETCH_RESERVE_USD = 0.005
EXTRACTION_RESERVE_USD = 0.02
BUDGET_EXCEEDED_MESSAGE = "run budget exceeded"


class Extractor(Protocol):
    def extract(self, url: str, text: str, today: str) -> ExtractionResult: ...


class BudgetExceededError(RuntimeError):
    pass


class RunBudget:
    """Потолок стоимости прогона: резерв до сети, факт после ответа.

    Объект разделяется параллельными работниками discovery, поэтому каждая
    операция над остатком идёт под одной блокировкой. Сетевой timeout не
    доказывает отсутствие списания: такой резерв закрывается через abandon
    как консервативный расход, а не возвращается молча.
    """

    def __init__(self, limit_usd: float) -> None:
        self.limit_usd = limit_usd
        self.spent_usd = 0.0
        self.reserved_usd = 0.0
        self._lock = threading.Lock()

    def spend(self, cost_usd: float) -> None:
        with self._lock:
            self.spent_usd += cost_usd
            if self.spent_usd > self.limit_usd:
                raise BudgetExceededError(BUDGET_EXCEEDED_MESSAGE)

    def reserve(self, estimate_usd: float) -> None:
        """Резерв до платного вызова: неизвестная стоимость не считается нулём."""
        with self._lock:
            if self.spent_usd + self.reserved_usd + estimate_usd > self.limit_usd:
                raise BudgetExceededError(BUDGET_EXCEEDED_MESSAGE)
            self.reserved_usd += estimate_usd

    def release(self, estimate_usd: float) -> None:
        """Возврат резерва, когда вызов доказанно не был платным."""
        with self._lock:
            self.reserved_usd = max(0.0, self.reserved_usd - estimate_usd)

    def settle(self, estimate_usd: float, actual_usd: float) -> None:
        """Фактический расход закрывает резерв; остаток возвращается."""
        with self._lock:
            self.reserved_usd = max(0.0, self.reserved_usd - estimate_usd)
            self.spent_usd += actual_usd
            if self.spent_usd > self.limit_usd:
                raise BudgetExceededError(BUDGET_EXCEEDED_MESSAGE)

    def abandon(self, estimate_usd: float) -> None:
        """Исход вызова неизвестен: резерв считается потраченным консервативно."""
        with self._lock:
            self.reserved_usd = max(0.0, self.reserved_usd - estimate_usd)
            self.spent_usd += estimate_usd
            if self.spent_usd > self.limit_usd:
                raise BudgetExceededError(BUDGET_EXCEEDED_MESSAGE)


@dataclass(frozen=True, kw_only=True)
class PageOutcome:
    checked: bool
    unchanged: bool
    extracted: bool
    verified: int
    unverified: int
    cost_usd: float


@dataclass(frozen=True)
class PagesSummary:
    pages_total: int
    checked: int
    unchanged: int
    extracted: int
    failed: int
    verified_offers: int
    unverified_assertions: int
    cost_usd: float


def ensure_page_source(
    connection: sqlite3.Connection,
    page: PricingPage,
    at: datetime,
) -> int:
    existing = fetch_source_by_key(connection, page.key)
    if existing is not None:
        return existing.id
    return create_source(
        connection,
        SourceDefinition(
            key=page.key,
            kind=SourceKind.PRICING_PAGE,
            name=page.name,
            url=page.url,
            official=page.official,
            initial_state=SourceState.ACTIVE,
        ),
        at,
    )


def extraction_done_for_hash(
    connection: sqlite3.Connection, source_id: int, content_hash: str
) -> bool:
    """Успешное извлечение именно этой версии контента — не просто её загрузка.

    Хэш включает версию промпта, поэтому совпадение означает и применимую
    версию извлекателя. Ошибка LLM, невалидный ответ или сбой записи не
    помечают страницу обработанной — следующий прогон попробует снова.
    """
    row = connection.execute(
        """
        SELECT 1 FROM source_checks sc
        JOIN evidence e ON e.id = sc.evidence_id
        WHERE sc.source_id = ? AND sc.state IN ('ok', 'unchanged') AND e.content_hash = ?
        LIMIT 1
        """,
        (source_id, content_hash),
    ).fetchone()
    return row is not None


def copy_forward_snapshots(
    connection: sqlite3.Connection,
    source_id: int,
    run_id: int,
    evidence_id: int,
    at: datetime,
) -> int:
    """Неизменная страница: прошлые успешные наблюдения переносятся копией.

    Хэш текста совпал — вход извлечения тот же, поэтому перенос не выдумка,
    а повторное использование уже проверенных цитат того же текста.
    """
    copied = 0
    for observation in latest_source_observations(connection, source_id, run_id):
        copy_observation_snapshot(
            connection,
            observation,
            run_id,
            evidence_id,
            ChangeStatus.UNCHANGED,
            at,
        )
        copied += 1
    return copied


def fail_check(
    connection: sqlite3.Connection,
    check_id: int,
    source_id: int,
    run_id: int,
    at: datetime,
    failure_code: FailureCode,
    http_status: int | None,
    evidence_id: int | None = None,
) -> None:
    mark_source_offers_unchecked(connection, source_id, run_id, at)
    transition_source_check(
        connection,
        check_id,
        SourceCheckState.FAILED,
        SourceCheckTransitionData(
            at=at,
            failure_code=failure_code,
            http_status=http_status,
            evidence_id=evidence_id,
        ),
    )


def process_page(  # noqa: PLR0911 — каждая ветка закрывает свой резерв бюджета
    connection: sqlite3.Connection,
    page: PricingPage,
    run_id: int,
    at: datetime,
    *,
    today: str,
    extractor: Extractor | None,
    api_key: str | None,
    fetcher: Fetcher | None,
    budget: RunBudget,
) -> PageOutcome:
    logger = structlog.get_logger(__name__)
    source_id = ensure_page_source(connection, page, at)
    check_id = create_source_check(connection, run_id, source_id, at)
    transition_source_check(
        connection, check_id, SourceCheckState.FETCHING, SourceCheckTransitionData(at=at)
    )
    try:
        budget.reserve(FETCH_RESERVE_USD)
    except BudgetExceededError:
        fail_check(
            connection,
            check_id,
            source_id,
            run_id,
            at,
            FailureCode.BUDGET_EXCEEDED,
            None,
        )
        return PageOutcome(
            checked=False, unchanged=False, extracted=False, verified=0, unverified=0, cost_usd=0.0
        )
    try:
        fetched_page = fetch_page(page.url, api_key, fetcher)
    except PageFetchError as failure:
        budget.abandon(FETCH_RESERVE_USD)
        record_run_usage(
            connection, run_id, input_tokens=0, output_tokens=0, cost_usd=FETCH_RESERVE_USD
        )
        fail_check(
            connection,
            check_id,
            source_id,
            run_id,
            at,
            failure.failure_code,
            None,
        )
        logger.info(
            "page_fetch_failed",
            source=page.key,
            failure_code=failure.failure_code.value,
            detail=failure.detail[:120],
        )
        return PageOutcome(
            checked=False,
            unchanged=False,
            extracted=False,
            verified=0,
            unverified=0,
            cost_usd=FETCH_RESERVE_USD,
        )

    budget.settle(FETCH_RESERVE_USD, fetched_page.cost_usd)
    previous = latest_evidence(connection, source_id)
    same_text = previous is not None and previous[1] == fetched_page.content_hash
    evidence_id = insert_evidence(
        connection, source_id, page.url, at, fetched_page.content_hash, fetched_page.text
    )
    record_run_usage(
        connection, run_id, input_tokens=0, output_tokens=0, cost_usd=fetched_page.cost_usd
    )
    extraction_done = same_text and extraction_done_for_hash(
        connection, source_id, fetched_page.content_hash
    )
    if same_text and extraction_done:
        copy_forward_snapshots(connection, source_id, run_id, evidence_id, at)
        transition_source_check(
            connection,
            check_id,
            SourceCheckState.UNCHANGED,
            SourceCheckTransitionData(
                at=at, http_status=fetched_page.http_status, evidence_id=evidence_id
            ),
        )
        return PageOutcome(
            checked=True,
            unchanged=True,
            extracted=False,
            verified=0,
            unverified=0,
            cost_usd=fetched_page.cost_usd,
        )

    if extractor is None:
        fail_check(
            connection,
            check_id,
            source_id,
            run_id,
            at,
            FailureCode.MODEL_AUTH,
            fetched_page.http_status,
            evidence_id,
        )
        return PageOutcome(
            checked=False,
            unchanged=False,
            extracted=False,
            verified=0,
            unverified=0,
            cost_usd=fetched_page.cost_usd,
        )

    extraction_reserve = estimate_extraction_cost_usd(fetched_page.text)
    try:
        budget.reserve(extraction_reserve)
    except BudgetExceededError:
        fail_check(
            connection,
            check_id,
            source_id,
            run_id,
            at,
            FailureCode.BUDGET_EXCEEDED,
            fetched_page.http_status,
            evidence_id,
        )
        return PageOutcome(
            checked=False,
            unchanged=False,
            extracted=False,
            verified=0,
            unverified=0,
            cost_usd=fetched_page.cost_usd,
        )
    try:
        extraction = extractor.extract(page.url, fetched_page.text, today)
    except ExtractionError as failure:
        budget.abandon(extraction_reserve)
        record_run_usage(
            connection, run_id, input_tokens=0, output_tokens=0, cost_usd=extraction_reserve
        )
        fail_check(
            connection,
            check_id,
            source_id,
            run_id,
            at,
            failure.failure_code,
            fetched_page.http_status,
            evidence_id,
        )
        logger.info(
            "page_extraction_failed",
            source=page.key,
            failure_code=failure.failure_code.value,
        )
        return PageOutcome(
            checked=False,
            unchanged=False,
            extracted=False,
            verified=0,
            unverified=0,
            cost_usd=fetched_page.cost_usd + extraction_reserve,
        )

    usage = extraction.usage
    budget.settle(extraction_reserve, usage.cost_usd)
    record_run_usage(
        connection,
        run_id,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cost_usd=usage.cost_usd,
    )
    write_summary = persist_extracted_offers(
        connection,
        run_id,
        evidence_id,
        check_id,
        source_id,
        extraction.offers,
        fetched_page.text,
        at,
    )
    if extraction.offers and not extraction.truncated:
        from llm_deal_radar.pipeline.extraction_stage import extracted_offer_key

        found_keys = frozenset(extracted_offer_key(o) for o in extraction.offers)
        mark_missing_offers(connection, run_id, source_id, evidence_id, found_keys, at)
    transition_source_check(
        connection,
        check_id,
        SourceCheckState.OK,
        SourceCheckTransitionData(
            at=at, http_status=fetched_page.http_status, evidence_id=evidence_id
        ),
    )
    logger.info(
        "page_extracted",
        source=page.key,
        verified=write_summary.verified,
        unverified=write_summary.unverified,
    )
    return PageOutcome(
        checked=True,
        unchanged=False,
        extracted=True,
        verified=write_summary.verified,
        unverified=write_summary.unverified,
        cost_usd=fetched_page.cost_usd + usage.cost_usd,
    )


def run_pages_stage(
    connection: sqlite3.Connection,
    run_id: int,
    at: datetime,
    *,
    today: str,
    extractor: Extractor | None,
    api_key: str | None,
    fetcher: Fetcher | None = None,
    budget: RunBudget,
    pages: tuple[PricingPage, ...] = PRICING_PAGES,
) -> PagesSummary:
    outcomes = [
        process_page(
            connection,
            page,
            run_id,
            at,
            today=today,
            extractor=extractor,
            api_key=api_key,
            fetcher=fetcher,
            budget=budget,
        )
        for page in pages
    ]
    return PagesSummary(
        pages_total=len(pages),
        checked=sum(1 for o in outcomes if o.checked),
        unchanged=sum(1 for o in outcomes if o.unchanged),
        extracted=sum(1 for o in outcomes if o.extracted),
        failed=sum(1 for o in outcomes if not o.checked),
        verified_offers=sum(o.verified for o in outcomes),
        unverified_assertions=sum(o.unverified for o in outcomes),
        cost_usd=sum(o.cost_usd for o in outcomes),
    )
