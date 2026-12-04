import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from llm_deal_radar.config import Settings
from llm_deal_radar.domain import (
    RUN_TRANSITIONS,
    SOURCE_CHECK_TRANSITIONS,
    SOURCE_TRANSITIONS,
    FailureCode,
    RunState,
    SourceCheckState,
    SourceKind,
    SourceState,
    TriggerKind,
)
from llm_deal_radar.pipeline.run_state import (
    InvalidTransitionError,
    RunTransitionData,
    create_run,
    fail_expired_runs,
    fetch_run,
    request_run,
    transition_run,
)
from llm_deal_radar.pipeline.runner import run_once
from llm_deal_radar.pipeline.scheduler import create_scheduler
from llm_deal_radar.pipeline.source_check import (
    SourceCheckTransitionData,
    fetch_source_check,
    transition_source_check,
)
from llm_deal_radar.pipeline.source_registry import (
    SourceDefinition,
    SourceTransitionData,
    create_source,
    fetch_source,
    transition_source,
)
from llm_deal_radar.storage.db import connect, initialize_schema
from llm_deal_radar.storage.records import format_time

AT = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


def open_db(tmp_path: Path) -> sqlite3.Connection:
    connection = connect(tmp_path / "radar.db")
    initialize_schema(connection)
    return connection


def seed_run(connection: sqlite3.Connection, state: RunState) -> int:
    cursor = connection.execute(
        """
        INSERT INTO runs (
            state, trigger_kind, created_at, started_at, finished_at, deadline_at,
            failure_code, input_tokens, output_tokens, cost_usd, error_detail
        ) VALUES (?, ?, ?, ?, ?, ?, NULL, 0, 0, 0.0, NULL)
        """,
        (
            state.value,
            TriggerKind.MANUAL.value,
            format_time(AT),
            format_time(AT) if state is not RunState.QUEUED else None,
            format_time(AT)
            if state in {RunState.SUCCEEDED, RunState.PARTIAL, RunState.FAILED}
            else None,
            format_time(AT + timedelta(minutes=30)),
        ),
    )
    run_id = cursor.lastrowid
    assert isinstance(run_id, int)
    return run_id


@pytest.mark.parametrize(
    ("current", "target"),
    [(current, target) for current in RunState for target in RunState],
)
def test_task_0004_run_transition_matrix(
    tmp_path: Path,
    current: RunState,
    target: RunState,
) -> None:
    connection = open_db(tmp_path)
    run_id = seed_run(connection, current)
    data = RunTransitionData(
        at=AT + timedelta(minutes=1),
        failure_code=FailureCode.TIMEOUT if target is RunState.FAILED else None,
    )

    try:
        transition_run(connection, run_id, target, data)
    except InvalidTransitionError:
        assert target not in RUN_TRANSITIONS[current]
    else:
        assert target in RUN_TRANSITIONS[current]
        assert fetch_run(connection, run_id).state is target
    connection.close()


def seed_source(connection: sqlite3.Connection) -> int:
    cursor = connection.execute(
        """
        INSERT INTO sources (key, kind, state, name, url, official, created_at)
        VALUES ('openrouter', ?, ?, 'OpenRouter', 'https://openrouter.ai/api/v1/models', 1, ?)
        """,
        (SourceKind.CATALOG.value, SourceState.ACTIVE.value, format_time(AT)),
    )
    source_id = cursor.lastrowid
    assert isinstance(source_id, int)
    return source_id


def seed_source_check(connection: sqlite3.Connection, state: SourceCheckState) -> int:
    run_id = seed_run(connection, RunState.SUCCEEDED)
    source_id = seed_source(connection)
    cursor = connection.execute(
        """
        INSERT INTO source_checks (
            run_id, source_id, state, created_at, started_at, finished_at,
            failure_code, retry_count, evidence_id
        ) VALUES (?, ?, ?, ?, ?, ?, NULL, 0, NULL)
        """,
        (
            run_id,
            source_id,
            state.value,
            format_time(AT),
            format_time(AT) if state is not SourceCheckState.PENDING else None,
            format_time(AT)
            if state in {SourceCheckState.OK, SourceCheckState.UNCHANGED, SourceCheckState.FAILED}
            else None,
        ),
    )
    check_id = cursor.lastrowid
    assert isinstance(check_id, int)
    return check_id


@pytest.mark.parametrize(
    ("current", "target"),
    [(current, target) for current in SourceCheckState for target in SourceCheckState],
)
def test_task_0004_source_check_transition_matrix(
    tmp_path: Path,
    current: SourceCheckState,
    target: SourceCheckState,
) -> None:
    connection = open_db(tmp_path)
    check_id = seed_source_check(connection, current)
    data = SourceCheckTransitionData(
        at=AT + timedelta(minutes=1),
        failure_code=FailureCode.HTTP_429 if target is SourceCheckState.FAILED else None,
    )

    try:
        transition_source_check(connection, check_id, target, data)
    except InvalidTransitionError:
        assert target not in SOURCE_CHECK_TRANSITIONS[current]
    else:
        assert target in SOURCE_CHECK_TRANSITIONS[current]
        assert fetch_source_check(connection, check_id).state is target
    connection.close()


def test_task_0004_two_simultaneous_run_requests_create_one_run(tmp_path: Path) -> None:
    path = tmp_path / "radar.db"

    def worker() -> bool:
        connection = connect(path)
        initialize_schema(connection)
        try:
            return request_run(
                connection,
                TriggerKind.MANUAL,
                AT,
                timedelta(minutes=30),
            ).created
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        created = list(pool.map(lambda _index: worker(), range(2)))

    assert created.count(True) == 1
    connection = connect(path)
    count = connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    connection.close()
    assert count == 1


def test_task_0004_expired_running_run_fails_with_timeout(tmp_path: Path) -> None:
    connection = open_db(tmp_path)
    run_id = create_run(connection, TriggerKind.SCHEDULED, AT, timedelta(seconds=1))
    transition_run(connection, run_id, RunState.RUNNING, RunTransitionData(at=AT))

    expired = fail_expired_runs(connection, AT + timedelta(seconds=2))

    assert expired == (run_id,)
    run = fetch_run(connection, run_id)
    assert run.state is RunState.FAILED
    assert run.failure_code is FailureCode.TIMEOUT
    connection.close()


def test_task_0004_manual_empty_run_completes(tmp_path: Path) -> None:
    settings = Settings(database_path=tmp_path / "radar.db", schedule_enabled=False)

    result = run_once(settings, TriggerKind.MANUAL, clock=lambda: AT, collectors=(), pages=())

    assert result.created is True
    assert result.state is RunState.SUCCEEDED


def test_task_0004_scheduler_has_daily_run_and_timeout_maintenance(tmp_path: Path) -> None:
    settings = Settings(database_path=tmp_path / "radar.db", schedule_enabled=True, schedule_hour=6)
    scheduler = create_scheduler(settings, lambda: None, lambda: None)

    job_ids = {job.id for job in scheduler.get_jobs()}

    assert "daily-llm-deal-radar-run" in job_ids
    assert "llm-deal-radar-expired-runs" in job_ids


def test_task_0004_schema_constraints_come_from_state_enums(tmp_path: Path) -> None:
    connection = open_db(tmp_path)
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'runs'"
    ).fetchone()

    assert row is not None
    schema = row[0]
    for state in RunState:
        assert f"'{state.value}'" in schema
    for code in FailureCode:
        assert f"'{code.value}'" in schema
    connection.close()


def test_task_0004_sqlite_rejects_state_outside_enum(tmp_path: Path) -> None:
    connection = open_db(tmp_path)

    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            """
            INSERT INTO runs (
                state, trigger_kind, created_at, deadline_at,
                input_tokens, output_tokens, cost_usd
            ) VALUES ('not-a-state', ?, ?, ?, 0, 0, 0.0)
            """,
            (TriggerKind.MANUAL.value, format_time(AT), format_time(AT)),
        )
    connection.close()


@pytest.mark.parametrize(
    ("current", "target"),
    [(current, target) for current in SourceState for target in SourceState],
)
def test_task_0004_source_transition_matrix(
    tmp_path: Path,
    current: SourceState,
    target: SourceState,
) -> None:
    connection = open_db(tmp_path)
    source_id = create_source(
        connection,
        SourceDefinition(
            key="openrouter",
            kind=SourceKind.CATALOG,
            name="OpenRouter",
            url="https://openrouter.ai/api/v1/models",
            official=True,
            initial_state=current,
        ),
        AT,
    )

    try:
        transition_source(connection, source_id, target, SourceTransitionData(at=AT))
    except InvalidTransitionError:
        assert target not in SOURCE_TRANSITIONS[current]
    else:
        assert target in SOURCE_TRANSITIONS[current]
        assert fetch_source(connection, source_id).state is target
    connection.close()
