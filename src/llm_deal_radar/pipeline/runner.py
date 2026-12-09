import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import structlog

from llm_deal_radar.config import Settings
from llm_deal_radar.domain import FailureCode, RunState, TriggerKind
from llm_deal_radar.extraction.deepseek import DeepseekExtractor
from llm_deal_radar.extraction.planner import DeepseekPlanner
from llm_deal_radar.pipeline.catalogs import run_catalog_stage
from llm_deal_radar.pipeline.discovery import run_discovery_stage
from llm_deal_radar.pipeline.exploration_state import fail_open_exploration_trials
from llm_deal_radar.pipeline.pages import (
    BudgetExceededError,
    Extractor,
    RunBudget,
    run_pages_stage,
)
from llm_deal_radar.pipeline.run_state import (
    RunTransitionData,
    fail_expired_runs,
    fetch_run,
    request_run,
    transition_run,
)
from llm_deal_radar.sources.catalogs.registry import CATALOG_COLLECTORS, CatalogCollector
from llm_deal_radar.sources.http import Fetcher
from llm_deal_radar.sources.pages.registry import PRICING_PAGES, PricingPage
from llm_deal_radar.storage.db import connect, initialize_schema

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class RunOnceResult:
    run_id: int
    created: bool
    state: RunState


def build_extractor(settings: Settings) -> tuple[Extractor | None, str | None]:
    if settings.deepseek_api_key is None:
        return None, None
    key = settings.deepseek_api_key.get_secret_value()
    return DeepseekExtractor(key), key


def execute_run(
    connection: sqlite3.Connection,
    run_id: int,
    clock: Clock = utc_now,
    fetcher: Fetcher | None = None,
    collectors: tuple[CatalogCollector, ...] = CATALOG_COLLECTORS,
    extractor: Extractor | None = None,
    api_key: str | None = None,
    budget_limit_usd: float | None = None,
    pages: "tuple[PricingPage, ...]" = PRICING_PAGES,
    discovery_max_queries: int = 0,
    discovery_max_pages: int = 0,
    verification_max_targets: int = 0,
    provider_limits_max_pages: int = 0,
) -> RunState:
    logger = structlog.get_logger(__name__)
    transition_run(connection, run_id, RunState.RUNNING, RunTransitionData(at=clock()))
    budget = RunBudget(budget_limit_usd if budget_limit_usd is not None else 0.50)
    failed_sources = 0
    try:
        catalog_summary = run_catalog_stage(
            connection,
            run_id,
            clock(),
            fetcher=fetcher,
            collectors=collectors,
        )
        failed_sources += catalog_summary.failed_sources
        pages_summary = run_pages_stage(
            connection,
            run_id,
            clock(),
            today=clock().date().isoformat(),
            extractor=extractor,
            api_key=api_key,
            fetcher=fetcher,
            budget=budget,
            pages=pages,
        )
        failed_sources += pages_summary.failed
        if discovery_max_queries > 0:
            discovery_summary = run_discovery_stage(
                connection,
                run_id,
                clock(),
                today=clock().date().isoformat(),
                extractor=extractor,
                api_key=api_key,
                fetcher=fetcher,
                budget=budget,
                max_queries=discovery_max_queries,
                max_pages=discovery_max_pages,
                planner=DeepseekPlanner(api_key) if api_key is not None else None,
            )
            failed_sources += 1 if discovery_summary.failed else 0
        if verification_max_targets > 0:
            from llm_deal_radar.pipeline.verification import run_verification_stage

            verification_summary = run_verification_stage(
                connection,
                run_id,
                clock(),
                today=clock().date().isoformat(),
                api_key=api_key,
                budget=budget,
                max_targets=verification_max_targets,
            )
            if verification_summary.failed_targets:
                failed_sources += 1
        if provider_limits_max_pages > 0 and api_key is not None:
            from llm_deal_radar.pipeline.provider_limits import (
                ProviderLimitsRun,
                deepseek_tools,
                run_provider_limits_stage,
            )

            limits_summary = run_provider_limits_stage(
                connection,
                ProviderLimitsRun(run_id, clock(), provider_limits_max_pages, budget),
                deepseek_tools(api_key, clock().date().isoformat()),
            )
            if limits_summary.failed_pages:
                failed_sources += 1
        final_state = RunState.PARTIAL if failed_sources else RunState.SUCCEEDED
        transition_run(connection, run_id, final_state, RunTransitionData(at=clock()))
    except BudgetExceededError:
        logger.info("run_budget_exceeded", run_id=run_id, spent_usd=budget.spent_usd)
        fail_open_exploration_trials(connection, run_id, clock(), FailureCode.BUDGET_EXCEEDED)
        transition_run(
            connection,
            run_id,
            RunState.FAILED,
            RunTransitionData(at=clock(), failure_code=FailureCode.BUDGET_EXCEEDED),
        )
        return RunState.FAILED
    except Exception as exc:
        logger.exception("run_failed", run_id=run_id, failure_code=FailureCode.INTERNAL_ERROR.value)
        fail_open_exploration_trials(connection, run_id, clock(), FailureCode.INTERNAL_ERROR)
        transition_run(
            connection,
            run_id,
            RunState.FAILED,
            RunTransitionData(
                at=clock(),
                failure_code=FailureCode.INTERNAL_ERROR,
                error_detail=type(exc).__name__,
            ),
        )
        raise
    logger.info(
        "run_finished",
        run_id=run_id,
        state=final_state.value,
        failure_code=None,
    )
    return final_state


def expire_stored_runs(settings: Settings, clock: Clock = utc_now) -> tuple[int, ...]:
    connection = connect(settings.database_path)
    try:
        initialize_schema(connection)
        return fail_expired_runs(connection, clock())
    finally:
        connection.close()


def run_once(
    settings: Settings,
    trigger_kind: TriggerKind,
    clock: Clock = utc_now,
    fetcher: Fetcher | None = None,
    collectors: tuple[CatalogCollector, ...] = CATALOG_COLLECTORS,
    pages: "tuple[PricingPage, ...]" = PRICING_PAGES,
) -> RunOnceResult:
    connection = connect(settings.database_path)
    try:
        initialize_schema(connection)
        fail_expired_runs(connection, clock())
        request = request_run(
            connection,
            trigger_kind,
            clock(),
            timedelta(seconds=settings.run_timeout_seconds),
        )
        extractor, api_key = build_extractor(settings)
        state = (
            execute_run(
                connection,
                request.run_id,
                clock,
                fetcher,
                collectors,
                extractor=extractor,
                api_key=api_key,
                budget_limit_usd=settings.run_budget_usd,
                pages=pages,
                verification_max_targets=getattr(settings, "verification_max_targets", 0),
                provider_limits_max_pages=settings.provider_limits_max_pages,
                discovery_max_queries=settings.discovery_max_queries,
                discovery_max_pages=settings.discovery_max_pages,
            )
            if request.created
            else None
        )
        if state is None:
            state = fetch_run(connection, request.run_id).state
        return RunOnceResult(run_id=request.run_id, created=request.created, state=state)
    finally:
        connection.close()
