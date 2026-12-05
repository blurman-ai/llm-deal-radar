"""Самонаводящееся обнаружение: плечи разведки, пробы, бандит-выбор.

IO параллельно, запись в базу последовательно в одном потоке. Каждый платный
вызов резервирует бюджет до сети; фактический расход списывается после ответа.
URL, найденный несколькими направлениями, принадлежит измерению по одному
правилу старшинства: сначала feed/page-проба самого URL, затем самый ранний
запрос в отсортированном бандитом списке; порядок параллельных ответов на
атрибуцию не влияет.
"""

import hashlib
import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

import structlog

from llm_deal_radar.domain import (
    EXPLORATION_TRIAL_MEASURED_STATES,
    ArmMeasurement,
    AssertionState,
    ExplorationArmKind,
    ExplorationArmOrigin,
    ExplorationArmState,
    ExplorationTrialState,
    FailureCode,
    SourceCheckState,
    SourceKind,
    SourceState,
    bandit_score,
)
from llm_deal_radar.domain.discovery import (
    FAMILIES,
    GENERAL,
    build_grid,
    host_of,
    norm_url,
    score_candidate,
    select_candidates,
)
from llm_deal_radar.domain.exploration import OutgoingLink
from llm_deal_radar.extraction.deepseek import (
    ExtractionError,
    ExtractionResult,
    estimate_extraction_cost_usd,
)
from llm_deal_radar.extraction.planner import PlannerResult
from llm_deal_radar.pipeline.exploration_state import (
    ExplorationArmDefinition,
    ExplorationArmRecord,
    ExplorationArmTransitionData,
    ExplorationTrialTransitionData,
    arm_from_row,
    arm_rank_key,
    create_exploration_trial,
    ensure_exploration_arm,
    exploration_measurements,
    fail_stale_exploration_trials,
    fetch_exploration_arm,
    fetch_exploration_arm_by_key,
    transition_exploration_arm,
    transition_exploration_trial,
)
from llm_deal_radar.pipeline.extraction_stage import persist_extracted_offers
from llm_deal_radar.pipeline.pages import (
    FETCH_RESERVE_USD,
    BudgetExceededError,
    Extractor,
    RunBudget,
)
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
from llm_deal_radar.storage.evidence import (
    insert_evidence,
    insert_evidence_links,
    promising_evidence_links,
)

SEARCH_SOURCE_KEY = "deepseek-search"
SEARCH_SOURCE_URL = "https://api.deepseek.com/v1/tools/search"
SEARCH_WORKERS = 8
PAGE_WORKERS = 4
FEED_QUERY_LIMIT = 6
SNOWBALL_TERM_LIMIT = 10
HALF = 2
MAX_QUERY_CHARS = 180
PLANNER_RESERVE_USD = 0.01
MEASURED_ROWS_FOR_PROMPT = 8
DIRECT_URL_CAP = 3

SearchFn = Callable[[str, str, int], list[SearchResult]]


class Planner(Protocol):
    def plan(
        self,
        *,
        families: tuple[str, ...],
        lead_hosts: tuple[str, ...],
        measured_summary: str,
        today: str,
    ) -> PlannerResult: ...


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
class QueryCandidate:
    query: str
    channel: str
    origin: ExplorationArmOrigin
    arm_id: int
    order: int


@dataclass(frozen=True)
class QuerySlot:
    candidate: QueryCandidate
    trial_id: int
    reserve_usd: float


@dataclass(frozen=True)
class QueryOutcome:
    query: str
    channel: str
    results: tuple[SearchResult, ...]
    error: FailureCode | None
    cost_usd: float
    arm_id: int
    trial_id: int


@dataclass(frozen=True)
class UrlSlot:
    url: str
    arm_id: int
    trial_id: int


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
    outgoing_links: tuple[OutgoingLink, ...]


@dataclass(frozen=True)
class PersistedPage:
    url: str
    evidence_id: int | None
    error: FailureCode | None
    skipped_seen: bool
    verified: int
    new_verified: int
    cost_usd: float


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
    pages: tuple[PersistedPage, ...]


@dataclass(frozen=True)
class PlannedHypotheses:
    queries: tuple[str, ...]
    urls: tuple[str, ...]
    cost_usd: float


def normalize_query(query: str) -> str:
    return " ".join(query.split())[:MAX_QUERY_CHARS].strip()


def query_arm_key(query: str) -> str:
    digest = hashlib.sha256(normalize_query(query).encode("utf-8")).hexdigest()[:24]
    return f"query:{digest}"


def url_arm_key(url: str, *, feed: bool = False) -> str:
    digest = hashlib.sha256(norm_url(url).encode("utf-8")).hexdigest()[:24]
    prefix = "feed" if feed else "url"
    return f"{prefix}:{digest}"


def ensure_arm(
    connection: sqlite3.Connection,
    key: str,
    kind: ExplorationArmKind,
    origin: ExplorationArmOrigin,
    value: str,
    at: datetime,
) -> int:
    return ensure_exploration_arm(
        connection,
        ExplorationArmDefinition(key=key, kind=kind, origin=origin, value=value),
        at,
    )


def ensure_query_arm(
    connection: sqlite3.Connection,
    query: str,
    origin: ExplorationArmOrigin,
    at: datetime,
) -> int:
    normalized = normalize_query(query)
    return ensure_arm(
        connection,
        query_arm_key(normalized),
        ExplorationArmKind.SEARCH_QUERY,
        origin,
        normalized,
        at,
    )


def ensure_url_arm(
    connection: sqlite3.Connection,
    url: str,
    origin: ExplorationArmOrigin,
    at: datetime,
    *,
    feed: bool = False,
) -> int:
    normalized = norm_url(url)
    return ensure_arm(
        connection,
        url_arm_key(normalized, feed=feed),
        ExplorationArmKind.FEED_LEAD if feed else ExplorationArmKind.PAGE_URL,
        origin,
        normalized,
        at,
    )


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
    """Проверенные агрегаторы — активные feed-источники и их проверки прогона."""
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


def known_source_urls(connection: sqlite3.Connection) -> set[str]:
    return {
        norm_url(str(row["url"]))
        for row in connection.execute("SELECT url FROM sources").fetchall()
    }


def register_snowball_link_arms(connection: sqlite3.Connection, at: datetime) -> int:
    """Ссылки с уже загруженных страниц становятся page_url-плечами."""
    known_urls = known_source_urls(connection)
    registered = 0
    for row in promising_evidence_links(connection):
        url = norm_url(str(row["url"]))
        if url in known_urls or host_of(url) == host_of(str(row["evidence_url"])):
            continue
        key = url_arm_key(url)
        if fetch_exploration_arm_by_key(connection, key) is not None:
            continue
        ensure_url_arm(connection, url, ExplorationArmOrigin.SNOWBALL_LINK, at)
        registered += 1
    return registered


def measured_summary(connection: sqlite3.Connection) -> str:
    measured_states = tuple(sorted(state.value for state in EXPLORATION_TRIAL_MEASURED_STATES))
    rows = connection.execute(
        """
        SELECT a.value, a.kind, t.cost_usd, t.leads_count, t.verified_count
        FROM exploration_trials t
        JOIN exploration_arms a ON a.id = t.arm_id
        WHERE t.state IN (?, ?)
        ORDER BY t.id DESC
        LIMIT ?
        """,
        (*measured_states, MEASURED_ROWS_FOR_PROMPT),
    ).fetchall()
    if not rows:
        return "no measurements yet"
    return "\n".join(
        f"- {row['kind']} {row['value']}: cost {float(row['cost_usd']):.4f}, "
        f"leads {int(row['leads_count'])}, verified {int(row['verified_count'])}"
        for row in rows
    )


def plan_hypotheses(
    connection: sqlite3.Connection,
    run_id: int,
    planner: Planner | None,
    api_key: str | None,
    budget: RunBudget,
    today: str,
) -> PlannedHypotheses:
    logger = structlog.get_logger(__name__)
    if planner is None or api_key is None:
        return PlannedHypotheses((), (), 0.0)
    try:
        budget.reserve(PLANNER_RESERVE_USD)
    except BudgetExceededError:
        logger.info("planner_skipped_budget")
        return PlannedHypotheses((), (), 0.0)
    try:
        result = planner.plan(
            families=FAMILIES,
            lead_hosts=tuple(host_of(lead.url) for lead in LEAD_SOURCES),
            measured_summary=measured_summary(connection),
            today=today,
        )
    except ExtractionError as failure:
        budget.abandon(PLANNER_RESERVE_USD)
        record_run_usage(
            connection, run_id, input_tokens=0, output_tokens=0, cost_usd=PLANNER_RESERVE_USD
        )
        logger.info("planner_failed", failure_code=failure.failure_code.value)
        return PlannedHypotheses((), (), PLANNER_RESERVE_USD)
    budget.settle(PLANNER_RESERVE_USD, result.usage.cost_usd)
    record_run_usage(
        connection,
        run_id,
        input_tokens=result.usage.input_tokens,
        output_tokens=result.usage.output_tokens,
        cost_usd=result.usage.cost_usd,
    )
    return PlannedHypotheses(result.queries, result.urls, result.usage.cost_usd)


def build_query_candidates(
    connection: sqlite3.Connection,
    at: datetime,
    max_queries: int,
    planner_queries: tuple[str, ...],
) -> list[QueryCandidate]:
    candidates: dict[str, QueryCandidate] = {}
    order = 0
    for raw in planner_queries:
        query = normalize_query(raw)
        if not query or query in candidates:
            continue
        arm_id = ensure_query_arm(connection, query, ExplorationArmOrigin.LLM_PLANNER, at)
        candidates[query] = QueryCandidate(
            query, "llm_planner", ExplorationArmOrigin.LLM_PLANNER, arm_id, order
        )
        order += 1
    for raw, channel in build_grid(max_queries * 2, snowball_terms(connection)):
        query = normalize_query(raw)
        if not query or query in candidates:
            continue
        origin = (
            ExplorationArmOrigin.SNOWBALL_MODEL
            if channel.startswith("snowball:")
            else ExplorationArmOrigin.MANUAL_GRID
        )
        arm_id = ensure_query_arm(connection, query, origin, at)
        candidates[query] = QueryCandidate(query, channel, origin, arm_id, order)
        order += 1
    stored_rows = connection.execute(
        """
        SELECT * FROM exploration_arms
        WHERE kind = ? AND state != ?
        """,
        (ExplorationArmKind.SEARCH_QUERY.value, ExplorationArmState.RETIRED.value),
    ).fetchall()
    for row in stored_rows:
        arm = arm_from_row(row)
        query = normalize_query(arm.value)
        if not query or query in candidates:
            continue
        channel = "general" if query in GENERAL else f"history:{arm.origin.value}"
        candidates[query] = QueryCandidate(query, channel, arm.origin, arm.id, order)
        order += 1
    measurements = exploration_measurements(connection)
    total_trials = sum(item.trials for item in measurements.values())
    zero = ArmMeasurement(trials=0, leads=0, verified=0, cost_usd=0.0)
    return sorted(
        candidates.values(),
        key=lambda item: (
            -bandit_score(measurements.get(item.arm_id, zero), total_trials),
            item.order,
        ),
    )[:max_queries]


def prepare_query_slots(
    connection: sqlite3.Connection,
    run_id: int,
    candidates: list[QueryCandidate],
    at: datetime,
    budget: RunBudget,
) -> list[QuerySlot]:
    slots: list[QuerySlot] = []
    for candidate in candidates:
        trial_id = create_exploration_trial(connection, run_id, candidate.arm_id, at)
        try:
            budget.reserve(SEARCH_PRICE_PER_QUERY)
        except BudgetExceededError:
            transition_exploration_trial(
                connection,
                trial_id,
                ExplorationTrialState.SKIPPED_BUDGET,
                ExplorationTrialTransitionData(at=at, failure_code=FailureCode.BUDGET_EXCEEDED),
            )
            continue
        transition_exploration_trial(
            connection,
            trial_id,
            ExplorationTrialState.RUNNING,
            ExplorationTrialTransitionData(at=at),
        )
        arm = fetch_exploration_arm(connection, candidate.arm_id)
        if arm.state is not ExplorationArmState.PROBING:
            transition_exploration_arm(
                connection,
                candidate.arm_id,
                ExplorationArmState.PROBING,
                ExplorationArmTransitionData(at=at),
            )
        slots.append(QuerySlot(candidate, trial_id, SEARCH_PRICE_PER_QUERY))
    return slots


def run_queries(
    slots: list[QuerySlot],
    api_key: str | None,
    per_query: int,
    search_fn: SearchFn,
    budget: RunBudget,
) -> list[QueryOutcome]:
    def one(slot: QuerySlot) -> QueryOutcome:
        candidate = slot.candidate
        if api_key is None:
            budget.release(slot.reserve_usd)
            return QueryOutcome(
                candidate.query,
                candidate.channel,
                (),
                FailureCode.MODEL_AUTH,
                0.0,
                candidate.arm_id,
                slot.trial_id,
            )
        try:
            results = search_fn(candidate.query, api_key, per_query)
        except SearchError as failure:
            if failure.failure_code is FailureCode.SEARCH_NETWORK:
                budget.abandon(slot.reserve_usd)
                cost = slot.reserve_usd
            else:
                budget.release(slot.reserve_usd)
                cost = 0.0
            return QueryOutcome(
                candidate.query,
                candidate.channel,
                (),
                failure.failure_code,
                cost,
                candidate.arm_id,
                slot.trial_id,
            )
        budget.settle(slot.reserve_usd, SEARCH_PRICE_PER_QUERY)
        return QueryOutcome(
            candidate.query,
            candidate.channel,
            tuple(results),
            None,
            SEARCH_PRICE_PER_QUERY,
            candidate.arm_id,
            slot.trial_id,
        )

    with ThreadPoolExecutor(max_workers=SEARCH_WORKERS) as pool:
        return list(pool.map(one, slots))


def run_feeds(slots: list[QuerySlot]) -> list[QueryOutcome]:
    """Ленты бесплатны: первые общие запросы прогоняются через HN и Google News."""
    outcomes: list[QueryOutcome] = []
    general = [slot for slot in slots if slot.candidate.channel == "general"][:FEED_QUERY_LIMIT]
    readers: tuple[tuple[str, Callable[[str], list[SearchResult]]], ...] = (
        ("hn", search_hn),
        ("gnews", search_gnews),
    )
    for slot in general:
        for channel, reader in readers:
            try:
                results = reader(slot.candidate.query)
            except SearchError as failure:
                outcomes.append(
                    QueryOutcome(
                        slot.candidate.query,
                        channel,
                        (),
                        failure.failure_code,
                        0.0,
                        slot.candidate.arm_id,
                        slot.trial_id,
                    )
                )
                continue
            outcomes.append(
                QueryOutcome(
                    slot.candidate.query,
                    channel,
                    tuple(results),
                    None,
                    0.0,
                    slot.candidate.arm_id,
                    slot.trial_id,
                )
            )
    return outcomes


def evidence_hash_map(connection: sqlite3.Connection) -> dict[str, set[str]]:
    rows = connection.execute("SELECT url, content_hash FROM evidence").fetchall()
    result: dict[str, set[str]] = {}
    for row in rows:
        result.setdefault(norm_url(str(row["url"])), set()).add(str(row["content_hash"]))
    return result


def fetch_and_extract(  # noqa: PLR0911 — каждая ветка закрывает свой резерв бюджета
    url: str,
    api_key: str | None,
    extractor: Extractor | None,
    today: str,
    fetcher: Fetcher | None,
    seen_hashes: frozenset[str],
    budget: RunBudget,
) -> PageWork:
    """Чистый IO одной страницы без записи в базу; бюджет резервируется до сети."""
    try:
        budget.reserve(FETCH_RESERVE_USD)
    except BudgetExceededError:
        return PageWork(
            url=url,
            page_text=None,
            content_hash="",
            http_status=0,
            extraction=None,
            skipped_seen=False,
            error=FailureCode.BUDGET_EXCEEDED,
            fetch_cost_usd=0.0,
            extraction_cost_usd=0.0,
            outgoing_links=(),
        )
    try:
        page = fetch_page(url, api_key, fetcher)
    except PageFetchError as failure:
        budget.abandon(FETCH_RESERVE_USD)
        return PageWork(
            url=url,
            page_text=None,
            content_hash="",
            http_status=0,
            extraction=None,
            skipped_seen=False,
            error=failure.failure_code,
            fetch_cost_usd=FETCH_RESERVE_USD,
            extraction_cost_usd=0.0,
            outgoing_links=(),
        )
    budget.settle(FETCH_RESERVE_USD, page.cost_usd)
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
            outgoing_links=page.outgoing_links,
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
            outgoing_links=page.outgoing_links,
        )
    extraction_reserve = estimate_extraction_cost_usd(page.text)
    try:
        budget.reserve(extraction_reserve)
    except BudgetExceededError:
        return PageWork(
            url=url,
            page_text=page.text,
            content_hash=page.content_hash,
            http_status=page.http_status,
            extraction=None,
            skipped_seen=False,
            error=FailureCode.BUDGET_EXCEEDED,
            fetch_cost_usd=page.cost_usd,
            extraction_cost_usd=0.0,
            outgoing_links=page.outgoing_links,
        )
    try:
        extraction = extractor.extract(url, page.text, today)
    except ExtractionError as failure:
        budget.abandon(extraction_reserve)
        return PageWork(
            url=url,
            page_text=page.text,
            content_hash=page.content_hash,
            http_status=page.http_status,
            extraction=None,
            skipped_seen=False,
            error=failure.failure_code,
            fetch_cost_usd=page.cost_usd,
            extraction_cost_usd=extraction_reserve,
            outgoing_links=page.outgoing_links,
        )
    budget.settle(extraction_reserve, extraction.usage.cost_usd)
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
        outgoing_links=page.outgoing_links,
    )


def count_new_verified(connection: sqlite3.Connection, evidence_id: int, run_id: int) -> int:
    row = connection.execute(
        """
        SELECT COUNT(DISTINCT offers.id) AS count
        FROM assertions
        JOIN offers ON offers.id = assertions.offer_id
        WHERE assertions.evidence_id = ?
          AND assertions.state = ?
          AND offers.first_seen_run_id = ?
        """,
        (evidence_id, AssertionState.VERIFIED.value, run_id),
    ).fetchone()
    return int(row["count"]) if row is not None else 0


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
    pages: list[PersistedPage] = []
    for work in works:
        normalized = norm_url(work.url)
        cost = work.fetch_cost_usd + work.extraction_cost_usd
        if work.page_text is None:
            pages.append(
                PersistedPage(
                    url=normalized,
                    evidence_id=None,
                    error=work.error,
                    skipped_seen=False,
                    verified=0,
                    new_verified=0,
                    cost_usd=cost,
                )
            )
            continue
        fetched_count += 1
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
        insert_evidence_links(connection, evidence_id, work.outgoing_links, at)
        verified = 0
        unverified = 0
        new_verified = 0
        if work.skipped_seen:
            skipped_seen += 1
        elif work.extraction is not None:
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
            verified = write_summary.verified
            unverified = write_summary.unverified
            new_verified = count_new_verified(connection, evidence_id, run_id)
            verified_total += verified
            unverified_total += unverified
            if verified:
                candidate_hosts.add(host_of(work.url))
        pages.append(
            PersistedPage(
                normalized,
                evidence_id,
                work.error,
                work.skipped_seen,
                verified,
                new_verified,
                cost,
            )
        )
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
        pages=tuple(pages),
    )


def register_candidate_sources(
    connection: sqlite3.Connection, hosts: frozenset[str], at: datetime
) -> int:
    """Домен с подтверждённой находкой — кандидат в источники."""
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


def prepare_url_slot(
    connection: sqlite3.Connection,
    run_id: int,
    url: str,
    arm_id: int,
    at: datetime,
) -> UrlSlot:
    trial_id = create_exploration_trial(connection, run_id, arm_id, at)
    transition_exploration_trial(
        connection,
        trial_id,
        ExplorationTrialState.RUNNING,
        ExplorationTrialTransitionData(at=at),
    )
    arm = fetch_exploration_arm(connection, arm_id)
    if arm.state is not ExplorationArmState.PROBING:
        transition_exploration_arm(
            connection, arm_id, ExplorationArmState.PROBING, ExplorationArmTransitionData(at=at)
        )
    return UrlSlot(norm_url(url), arm_id, trial_id)


def select_direct_url_arms(
    connection: sqlite3.Connection,
    lead_urls: set[str],
    limit: int,
    known_urls: set[str],
) -> list[ExplorationArmRecord]:
    rows = connection.execute(
        """
        SELECT * FROM exploration_arms
        WHERE kind = ? AND state != ?
        """,
        (ExplorationArmKind.PAGE_URL.value, ExplorationArmState.RETIRED.value),
    ).fetchall()
    arms: list[ExplorationArmRecord] = []
    for row in rows:
        arm = arm_from_row(row)
        if norm_url(arm.value) not in lead_urls and norm_url(arm.value) not in known_urls:
            arms.append(arm)
    measurements = exploration_measurements(connection)
    total_trials = sum(item.trials for item in measurements.values())
    arms.sort(key=lambda arm: arm_rank_key(arm, measurements, total_trials))
    return arms[:limit]


def finish_url_trials(
    connection: sqlite3.Connection,
    slots: list[UrlSlot],
    page_by_url: dict[str, PersistedPage],
    at: datetime,
) -> None:
    for slot in slots:
        page = page_by_url.get(slot.url)
        if page is None:
            transition_exploration_trial(
                connection,
                slot.trial_id,
                ExplorationTrialState.FAILED,
                ExplorationTrialTransitionData(
                    at=at, failure_code=FailureCode.INTERNAL_ERROR, leads_count=1
                ),
            )
            transition_exploration_arm(
                connection,
                slot.arm_id,
                ExplorationArmState.FAILED,
                ExplorationArmTransitionData(at=at),
            )
            continue
        if page.error is not None:
            transition_exploration_trial(
                connection,
                slot.trial_id,
                ExplorationTrialState.FAILED,
                ExplorationTrialTransitionData(
                    at=at,
                    failure_code=page.error,
                    cost_usd=page.cost_usd,
                    leads_count=1,
                    verified_count=0,
                ),
            )
            transition_exploration_arm(
                connection,
                slot.arm_id,
                ExplorationArmState.FAILED,
                ExplorationArmTransitionData(at=at),
            )
            continue
        transition_exploration_trial(
            connection,
            slot.trial_id,
            ExplorationTrialState.SUCCEEDED,
            ExplorationTrialTransitionData(
                at=at,
                cost_usd=page.cost_usd,
                leads_count=1,
                verified_count=page.new_verified,
            ),
        )
        transition_exploration_arm(
            connection,
            slot.arm_id,
            ExplorationArmState.MEASURED,
            ExplorationArmTransitionData(at=at),
        )


def finish_query_trials(
    connection: sqlite3.Connection,
    slots: list[QuerySlot],
    outcomes: list[QueryOutcome],
    page_by_url: dict[str, PersistedPage],
    page_query_arm: dict[str, int],
    at: datetime,
) -> None:
    outcomes_by_arm: dict[int, list[QueryOutcome]] = {}
    for outcome in outcomes:
        outcomes_by_arm.setdefault(outcome.arm_id, []).append(outcome)
    for slot in slots:
        arm_outcomes = outcomes_by_arm.get(slot.candidate.arm_id, [])
        primary = next(
            (item for item in arm_outcomes if item.channel not in ("hn", "gnews")), None
        )
        if primary is None or primary.error is not None:
            failure = primary.error if primary is not None else FailureCode.INTERNAL_ERROR
            cost = primary.cost_usd if primary is not None else 0.0
            transition_exploration_trial(
                connection,
                slot.trial_id,
                ExplorationTrialState.FAILED,
                ExplorationTrialTransitionData(
                    at=at, failure_code=failure, cost_usd=cost
                ),
            )
            transition_exploration_arm(
                connection,
                slot.candidate.arm_id,
                ExplorationArmState.FAILED,
                ExplorationArmTransitionData(at=at),
            )
            continue
        lead_urls: set[str] = set()
        for outcome in arm_outcomes:
            if outcome.error is None:
                lead_urls.update(norm_url(item.url) for item in outcome.results)
        attributed = [
            page
            for url, arm_id in page_query_arm.items()
            if arm_id == slot.candidate.arm_id and (page := page_by_url.get(url)) is not None
        ]
        cost = primary.cost_usd + sum(page.cost_usd for page in attributed)
        verified = sum(page.new_verified for page in attributed)
        transition_exploration_trial(
            connection,
            slot.trial_id,
            ExplorationTrialState.SUCCEEDED,
            ExplorationTrialTransitionData(
                at=at,
                cost_usd=cost,
                leads_count=len(lead_urls),
                verified_count=verified,
            ),
        )
        transition_exploration_arm(
            connection,
            slot.candidate.arm_id,
            ExplorationArmState.MEASURED,
            ExplorationArmTransitionData(at=at),
        )


def run_discovery_stage(  # noqa: C901, PLR0912, PLR0915 — линейный сценарий этапа со стражами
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
    planner: Planner | None = None,
) -> DiscoverySummary:
    logger = structlog.get_logger(__name__)
    stage_start_cost_usd = budget.spent_usd
    fail_stale_exploration_trials(connection, at, FailureCode.INTERNAL_ERROR)
    source_id = ensure_search_source(connection, at)
    check_id = create_source_check(connection, run_id, source_id, at)
    transition_source_check(
        connection, check_id, SourceCheckState.FETCHING, SourceCheckTransitionData(at=at)
    )

    lead_context = ensure_lead_sources(connection, run_id, at)
    lead_source_by_url = {url: ids[0] for url, ids in lead_context.items()}
    lead_check_by_url = {url: ids[1] for url, ids in lead_context.items()}
    lead_arm_by_url = {
        url: ensure_url_arm(connection, url, ExplorationArmOrigin.LEAD_REGISTRY, at, feed=True)
        for url in lead_context
    }
    snowball_registered = register_snowball_link_arms(connection, at)

    planned = plan_hypotheses(connection, run_id, planner, api_key, budget, today)
    known_urls = known_source_urls(connection)
    for url in planned.urls:
        if norm_url(url) not in lead_context and norm_url(url) not in known_urls:
            ensure_url_arm(connection, url, ExplorationArmOrigin.LLM_PLANNER, at)
    query_candidates = build_query_candidates(
        connection, at, max_queries, planned.queries
    )
    query_slots = prepare_query_slots(connection, run_id, query_candidates, at, budget)

    outcomes = run_queries(query_slots, api_key, per_query, search_fn, budget)
    if with_feeds:
        outcomes.extend(run_feeds(query_slots))

    queries_total = len(outcomes)
    queries_failed = sum(1 for outcome in outcomes if outcome.error is not None)

    candidates: dict[str, SearchResult] = {}
    candidate_query_arm: dict[str, int] = {}
    for outcome in outcomes:
        for item in outcome.results:
            url = norm_url(item.url)
            if url not in candidates:
                candidates[url] = item
                candidate_query_arm[url] = outcome.arm_id
    scored = sorted(
        (
            (url, score_candidate(url, item.title, item.snippet, item.rerank_score), item.fetchable)
            for url, item in candidates.items()
        ),
        key=lambda row: row[1],
        reverse=True,
    )

    lead_urls = set(lead_context)
    direct_arms = select_direct_url_arms(
        connection, lead_urls, min(DIRECT_URL_CAP, max_pages), known_urls
    )
    direct_slots: list[UrlSlot] = []
    for arm in direct_arms:
        try:
            direct_slots.append(prepare_url_slot(connection, run_id, arm.value, arm.id, at))
        except sqlite3.IntegrityError:
            logger.info("exploration_url_trial_exists", url=arm.value)
    direct_urls = [slot.url for slot in direct_slots]

    remaining = max(0, max_pages - len(direct_urls))
    discovered_all = select_candidates(scored, max_pages + len(direct_urls))
    discovered: list[str] = []
    for url in discovered_all:
        if url in lead_context or url in direct_urls:
            continue
        discovered.append(url)
        if len(discovered) >= remaining:
            break

    lead_order = list(lead_context)
    selected = lead_order + direct_urls + discovered

    url_slots: list[UrlSlot] = []
    for url in lead_order:
        try:
            url_slots.append(prepare_url_slot(connection, run_id, url, lead_arm_by_url[url], at))
        except sqlite3.IntegrityError:
            logger.info("exploration_lead_trial_exists", url=url)
    url_slots.extend(direct_slots)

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
                    budget,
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
    page_by_url = {page.url: page for page in persisted.pages}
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

    page_query_arm = {
        url: arm_id
        for url, arm_id in candidate_query_arm.items()
        if url in discovered and url not in {slot.url for slot in url_slots}
    }
    finish_url_trials(connection, url_slots, page_by_url, at)
    finish_query_trials(connection, query_slots, outcomes, page_by_url, page_query_arm, at)

    total_cost = budget.spent_usd - stage_start_cost_usd
    unrecorded_cost = max(0.0, total_cost - planned.cost_usd)
    record_run_usage(
        connection,
        run_id,
        input_tokens=persisted.input_tokens,
        output_tokens=persisted.output_tokens,
        cost_usd=unrecorded_cost,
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
        snowball_registered=snowball_registered,
        planner_queries=len(planned.queries),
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
