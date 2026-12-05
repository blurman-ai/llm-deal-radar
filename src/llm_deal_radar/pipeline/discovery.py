"""Этап обнаружения: сетка запросов, ленты, снежный ком.

IO параллельно, запись в базу последовательно в одном потоке: гонок нет.
Уже виденный URL с тем же хэшем в LLM не отправляется (спека evidence.md):
карта url → хэши читается до загрузки страниц и передаётся в работники.
"""

import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime

import structlog

from llm_deal_radar.domain import FailureCode, SourceCheckState, SourceKind, SourceState
from llm_deal_radar.domain.discovery import (
    build_grid,
    host_of,
    norm_url,
    score_candidate,
    select_candidates,
)
from llm_deal_radar.extraction.deepseek import ExtractionError, ExtractionResult
from llm_deal_radar.pipeline.extraction_stage import persist_extracted_offers
from llm_deal_radar.pipeline.pages import Extractor, RunBudget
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
from llm_deal_radar.sources.deepseek_search import (
    SEARCH_PRICE_PER_QUERY,
    SearchError,
    SearchResult,
    search_deepseek,
)
from llm_deal_radar.sources.feeds import search_gnews, search_hn
from llm_deal_radar.sources.http import Fetcher
from llm_deal_radar.sources.leads import LEAD_SOURCES
from llm_deal_radar.storage.evidence import insert_evidence

SEARCH_SOURCE_KEY = "deepseek-search"
SEARCH_SOURCE_URL = "https://api.deepseek.com/v1/tools/search"
SEARCH_WORKERS = 8
PAGE_WORKERS = 4
FEED_QUERY_LIMIT = 6
SNOWBALL_TERM_LIMIT = 10
HALF = 2

SearchFn = Callable[[str, str, int], list[SearchResult]]


@dataclass(frozen=True)
class DiscoverySummary:
    queries_total: int
    queries_failed: int
    candidates: int
    pages_selected: int
    pages_fetched: int
    verified_offers: int
    unverified_assertions: int
    skipped_seen: int
    new_source_candidates: int
    failed: bool
    cost_usd: float


@dataclass(frozen=True)
class QueryOutcome:
    query: str
    channel: str
    results: tuple[SearchResult, ...]
    error: FailureCode | None


@dataclass(frozen=True, kw_only=True)
class PageWork:
    url: str
    page_text: str | None
    content_hash: str
    http_status: int
    extraction: ExtractionResult | None
    skipped_seen: bool
    error: FailureCode | None
    fetch_cost_usd: float
    extraction_cost_usd: float


def ensure_search_source(connection: sqlite3.Connection, at: datetime) -> int:
    existing = fetch_source_by_key(connection, SEARCH_SOURCE_KEY)
    if existing is not None:
        return existing.id
    return create_source(
        connection,
        SourceDefinition(
            key=SEARCH_SOURCE_KEY,
            kind=SourceKind.SEARCH,
            name="DeepSeek Search API",
            url=SEARCH_SOURCE_URL,
            official=False,
            initial_state=SourceState.ACTIVE,
        ),
        at,
    )


def ensure_lead_sources(
    connection: sqlite3.Connection, run_id: int, at: datetime
) -> dict[str, tuple[int, int]]:
    """Проверенные агрегаторы — активные feed-источники и их проверки прогона.

    Ключ результата — нормализованный URL страницы-лида; значение —
    `(source_id, check_id)`. RETIRED источник не воскрешается молча.
    """
    result: dict[str, tuple[int, int]] = {}
    for lead in LEAD_SOURCES:
        existing = fetch_source_by_key(connection, lead.key)
        if existing is None:
            source_id = create_source(
                connection,
                SourceDefinition(
                    key=lead.key,
                    kind=SourceKind.FEED,
                    name=lead.name,
                    url=lead.url,
                    official=False,
                    initial_state=SourceState.ACTIVE,
                ),
                at,
            )
        elif existing.state is SourceState.ACTIVE:
            source_id = existing.id
        else:
            continue
        check_id = create_source_check(connection, run_id, source_id, at)
        transition_source_check(
            connection, check_id, SourceCheckState.FETCHING, SourceCheckTransitionData(at=at)
        )
        result[norm_url(lead.url)] = (source_id, check_id)
    return result


def snowball_terms(connection: sqlite3.Connection) -> tuple[str, ...]:
    """Новые названия из прошлых находок — в запросы следующего прогона."""
    rows = connection.execute(
        """
        SELECT DISTINCT offers.model_id FROM offers
        WHERE offers.offer_key LIKE 'llm:%'
        ORDER BY offers.id DESC
        LIMIT ?
        """,
        (SNOWBALL_TERM_LIMIT,),
    ).fetchall()
    return tuple(str(row["model_id"]) for row in rows if row["model_id"])


def run_queries(
    grid: list[tuple[str, str]],
    api_key: str | None,
    per_query: int,
    search_fn: SearchFn,
) -> list[QueryOutcome]:
    def one(query: str, channel: str) -> QueryOutcome:
        if api_key is None:
            return QueryOutcome(query, channel, (), FailureCode.MODEL_AUTH)
        try:
            results = search_fn(query, api_key, per_query)
        except SearchError as failure:
            return QueryOutcome(query, channel, (), failure.failure_code)
        return QueryOutcome(query, channel, tuple(results), None)

    with ThreadPoolExecutor(max_workers=SEARCH_WORKERS) as pool:
        return list(pool.map(lambda pair: one(pair[0], pair[1]), grid))


def run_feeds(grid: list[tuple[str, str]]) -> list[QueryOutcome]:
    """Ленты бесплатны: общие запросы прогоняются через HN и Google News."""
    outcomes: list[QueryOutcome] = []
    general = [query for query, channel in grid if channel == "general"][:FEED_QUERY_LIMIT]
    readers: tuple[tuple[str, Callable[[str], list[SearchResult]]], ...] = (
        ("hn", search_hn),
        ("gnews", search_gnews),
    )
    for query in general:
        for channel, reader in readers:
            try:
                results = reader(query)
            except SearchError as failure:
                outcomes.append(QueryOutcome(query, channel, (), failure.failure_code))
                continue
            outcomes.append(QueryOutcome(query, channel, tuple(results), None))
    return outcomes


def evidence_hash_map(connection: sqlite3.Connection) -> dict[str, set[str]]:
    rows = connection.execute("SELECT url, content_hash FROM evidence").fetchall()
    result: dict[str, set[str]] = {}
    for row in rows:
        result.setdefault(norm_url(str(row["url"])), set()).add(str(row["content_hash"]))
    return result


def fetch_and_extract(
    url: str,
    api_key: str | None,
    extractor: Extractor | None,
    today: str,
    fetcher: Fetcher | None,
    seen_hashes: frozenset[str],
) -> PageWork:
    """Чистый IO одной страницы без записи в базу."""
    try:
        page = fetch_page(url, api_key, fetcher)
    except PageFetchError as failure:
        return PageWork(
            url=url,
            page_text=None,
            content_hash="",
            http_status=0,
            extraction=None,
            skipped_seen=False,
            error=failure.failure_code,
            fetch_cost_usd=0.0,
            extraction_cost_usd=0.0,
        )
    if page.content_hash in seen_hashes:
        return PageWork(
            url=url,
            page_text=page.text,
            content_hash=page.content_hash,
            http_status=page.http_status,
            extraction=None,
            skipped_seen=True,
            error=None,
            fetch_cost_usd=page.cost_usd,
            extraction_cost_usd=0.0,
        )
    if extractor is None:
        return PageWork(
            url=url,
            page_text=page.text,
            content_hash=page.content_hash,
            http_status=page.http_status,
            extraction=None,
            skipped_seen=False,
            error=FailureCode.MODEL_AUTH,
            fetch_cost_usd=page.cost_usd,
            extraction_cost_usd=0.0,
        )
    try:
        extraction = extractor.extract(url, page.text, today)
    except ExtractionError as failure:
        return PageWork(
            url=url,
            page_text=page.text,
            content_hash=page.content_hash,
            http_status=page.http_status,
            extraction=None,
            skipped_seen=False,
            error=failure.failure_code,
            fetch_cost_usd=page.cost_usd,
            extraction_cost_usd=0.0,
        )
    return PageWork(
        url=url,
        page_text=page.text,
        content_hash=page.content_hash,
        http_status=page.http_status,
        extraction=extraction,
        skipped_seen=False,
        error=None,
        fetch_cost_usd=page.cost_usd,
        extraction_cost_usd=extraction.usage.cost_usd,
    )


@dataclass(frozen=True)
class PersistResult:
    verified: int
    unverified: int
    fetched: int
    skipped_seen: int
    input_tokens: int
    output_tokens: int
    extraction_cost_usd: float
    fetch_cost_usd: float
    candidate_hosts: frozenset[str]


def persist_works(
    connection: sqlite3.Connection,
    run_id: int,
    source_id: int,
    check_id: int,
    works: list[PageWork],
    at: datetime,
    source_by_url: dict[str, int],
    check_by_url: dict[str, int],
) -> PersistResult:
    verified_total = 0
    unverified_total = 0
    fetched_count = 0
    skipped_seen = 0
    input_tokens = 0
    output_tokens = 0
    candidate_hosts: set[str] = set()
    for work in works:
        if work.page_text is None:
            continue
        fetched_count += 1
        normalized = norm_url(work.url)
        try:
            work_source_id = source_by_url[normalized]
        except KeyError:
            work_source_id = source_id
        try:
            work_check_id = check_by_url[normalized]
        except KeyError:
            work_check_id = check_id
        evidence_id = insert_evidence(
            connection, work_source_id, work.url, at, work.content_hash, work.page_text
        )
        if work.skipped_seen:
            skipped_seen += 1
            continue
        if work.extraction is None:
            continue
        usage = work.extraction.usage
        input_tokens += usage.input_tokens
        output_tokens += usage.output_tokens
        write_summary = persist_extracted_offers(
            connection,
            run_id,
            evidence_id,
            work_check_id,
            work_source_id,
            work.extraction.offers,
            work.page_text,
            at,
        )
        verified_total += write_summary.verified
        unverified_total += write_summary.unverified
        if write_summary.verified:
            candidate_hosts.add(host_of(work.url))
    return PersistResult(
        verified=verified_total,
        unverified=unverified_total,
        fetched=fetched_count,
        skipped_seen=skipped_seen,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        extraction_cost_usd=sum(work.extraction_cost_usd for work in works),
        fetch_cost_usd=sum(work.fetch_cost_usd for work in works),
        candidate_hosts=frozenset(candidate_hosts),
    )


def register_candidate_sources(
    connection: sqlite3.Connection, hosts: frozenset[str], at: datetime
) -> int:
    """Снежный ком: домен с подтверждённой находкой — кандидат в источники."""
    new_candidates = 0
    for host in sorted(hosts):
        key = f"candidate:{host}"
        if fetch_source_by_key(connection, key) is not None:
            continue
        create_source(
            connection,
            SourceDefinition(
                key=key,
                kind=SourceKind.SEARCH,
                name=f"candidate {host}",
                url=f"https://{host}",
                official=False,
                initial_state=SourceState.CANDIDATE,
            ),
            at,
        )
        new_candidates += 1
    return new_candidates


def run_discovery_stage(
    connection: sqlite3.Connection,
    run_id: int,
    at: datetime,
    *,
    today: str,
    extractor: Extractor | None,
    api_key: str | None,
    fetcher: Fetcher | None,
    budget: RunBudget,
    max_queries: int,
    max_pages: int,
    per_query: int = 10,
    search_fn: SearchFn = search_deepseek,
    with_feeds: bool = True,
) -> DiscoverySummary:
    logger = structlog.get_logger(__name__)
    source_id = ensure_search_source(connection, at)
    check_id = create_source_check(connection, run_id, source_id, at)
    transition_source_check(
        connection, check_id, SourceCheckState.FETCHING, SourceCheckTransitionData(at=at)
    )

    lead_context = ensure_lead_sources(connection, run_id, at)
    lead_source_by_url = {url: ids[0] for url, ids in lead_context.items()}
    lead_check_by_url = {url: ids[1] for url, ids in lead_context.items()}

    grid = build_grid(max_queries, snowball_terms(connection))
    outcomes = run_queries(grid, api_key, per_query, search_fn)
    if with_feeds:
        outcomes.extend(run_feeds(grid))

    queries_total = len(outcomes)
    queries_failed = sum(1 for outcome in outcomes if outcome.error is not None)
    paid_queries = sum(
        1
        for outcome in outcomes
        if outcome.channel not in ("hn", "gnews") and outcome.error is None
    )
    search_cost = round(paid_queries * SEARCH_PRICE_PER_QUERY, 6)
    budget.spend(search_cost)

    candidates: dict[str, SearchResult] = {}
    for outcome in outcomes:
        for item in outcome.results:
            url = norm_url(item.url)
            if url not in candidates:
                candidates[url] = item
    scored = sorted(
        (
            (url, score_candidate(url, item.title, item.snippet, item.rerank_score), item.fetchable)
            for url, item in candidates.items()
        ),
        key=lambda row: row[1],
        reverse=True,
    )
    discovered = select_candidates(scored, max_pages)
    lead_urls = list(lead_context)
    selected = lead_urls + [url for url in discovered if url not in lead_context]

    seen_map = evidence_hash_map(connection)
    works: list[PageWork] = []
    if selected:
        with ThreadPoolExecutor(max_workers=PAGE_WORKERS) as pool:
            futures = [
                pool.submit(
                    fetch_and_extract,
                    url,
                    api_key,
                    extractor,
                    today,
                    fetcher,
                    frozenset(seen_map.get(url, ())),
                )
                for url in selected
            ]
            works = [future.result() for future in futures]

    persisted = persist_works(
        connection,
        run_id,
        source_id,
        check_id,
        works,
        at,
        lead_source_by_url,
        lead_check_by_url,
    )
    for lead_url, (_lead_source_id, lead_check_id) in lead_context.items():
        lead_work = next((work for work in works if norm_url(work.url) == lead_url), None)
        if lead_work is None:
            transition_source_check(
                connection,
                lead_check_id,
                SourceCheckState.FAILED,
                SourceCheckTransitionData(at=at, failure_code=FailureCode.INTERNAL_ERROR),
            )
        elif lead_work.error is not None:
            transition_source_check(
                connection,
                lead_check_id,
                SourceCheckState.FAILED,
                SourceCheckTransitionData(
                    at=at, failure_code=lead_work.error, http_status=lead_work.http_status
                ),
            )
        elif lead_work.skipped_seen:
            transition_source_check(
                connection,
                lead_check_id,
                SourceCheckState.UNCHANGED,
                SourceCheckTransitionData(at=at, http_status=lead_work.http_status),
            )
        else:
            transition_source_check(
                connection,
                lead_check_id,
                SourceCheckState.OK,
                SourceCheckTransitionData(at=at, http_status=lead_work.http_status),
            )
    fetch_cost = persisted.fetch_cost_usd
    extraction_cost = persisted.extraction_cost_usd
    total_cost = search_cost + fetch_cost + extraction_cost
    budget.spend(fetch_cost + extraction_cost)
    record_run_usage(
        connection,
        run_id,
        input_tokens=persisted.input_tokens,
        output_tokens=persisted.output_tokens,
        cost_usd=total_cost,
    )

    new_candidates = register_candidate_sources(connection, persisted.candidate_hosts, at)

    most_queries_failed = queries_total > 0 and queries_failed * HALF > queries_total
    transition_source_check(
        connection,
        check_id,
        SourceCheckState.FAILED if most_queries_failed else SourceCheckState.OK,
        SourceCheckTransitionData(
            at=at,
            failure_code=FailureCode.SEARCH_ERROR if most_queries_failed else None,
        ),
    )
    logger.info(
        "discovery_done",
        queries=queries_total,
        queries_failed=queries_failed,
        candidates=len(candidates),
        selected=len(selected),
        verified=persisted.verified,
        unverified=persisted.unverified,
        skipped_seen=persisted.skipped_seen,
        new_candidates=new_candidates,
    )
    return DiscoverySummary(
        queries_total=queries_total,
        queries_failed=queries_failed,
        candidates=len(candidates),
        pages_selected=len(selected),
        pages_fetched=persisted.fetched,
        verified_offers=persisted.verified,
        unverified_assertions=persisted.unverified,
        skipped_seen=persisted.skipped_seen,
        new_source_candidates=new_candidates,
        failed=most_queries_failed,
        cost_usd=total_cost,
    )
