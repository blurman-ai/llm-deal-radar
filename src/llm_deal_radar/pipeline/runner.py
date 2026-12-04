import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import structlog

from llm_deal_radar.config import Settings
from llm_deal_radar.domain import FailureCode, RunState, TriggerKind
from llm_deal_radar.pipeline.catalogs import run_catalog_stage
from llm_deal_radar.pipeline.run_state import (
    RunTransitionData,
    fail_expired_runs,
    fetch_run,
    request_run,
    transition_run,
)
from llm_deal_radar.sources.catalogs.registry import CATALOG_COLLECTORS, CatalogCollector
from llm_deal_radar.sources.http import Fetcher
from llm_deal_radar.storage.db import connect, initialize_schema

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class RunOnceResult:
    run_id: int
    created: bool
    state: RunState


def execute_run(
    connection: sqlite3.Connection,
    run_id: int,
    clock: Clock = utc_now,
    fetcher: Fetcher | None = None,
    collectors: tuple[CatalogCollector, ...] = CATALOG_COLLECTORS,
) -> RunState:
    logger = structlog.get_logger(__name__)
    transition_run(connection, run_id, RunState.RUNNING, RunTransitionData(at=clock()))
    try:
        summary = run_catalog_stage(
            connection,
            run_id,
            clock(),
            fetcher=fetcher,
            collectors=collectors,
        )
        final_state = RunState.PARTIAL if summary.failed_sources else RunState.SUCCEEDED
        transition_run(connection, run_id, final_state, RunTransitionData(at=clock()))
    except Exception as exc:
        logger.exception("run_failed", run_id=run_id, failure_code=FailureCode.INTERNAL_ERROR.value)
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
        state = (
            execute_run(connection, request.run_id, clock, fetcher, collectors)
            if request.created
            else None
        )
        if state is None:
            state = fetch_run(connection, request.run_id).state
        return RunOnceResult(run_id=request.run_id, created=request.created, state=state)
    finally:
        connection.close()
