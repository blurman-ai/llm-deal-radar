"""task-0004: переходы состояний — только те, что объявлены в таблице.

Тест проходит по всем парам состояний обеих сущностей: писатель обязан
пропускать ровно пары из `RUN_TRANSITIONS` и `CHECK_TRANSITIONS`
(`.agents/rules/16-clean-contour.md`, принципы 2 и 4).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from llm_deal_radar.domain.failures import FailureCode, RunRefused
from llm_deal_radar.domain.states import (
    CHECK_TRANSITIONS,
    RUN_TRANSITIONS,
    CheckState,
    RunState,
    TransitionRefused,
    Trigger,
)
from llm_deal_radar.pipeline import run_state, source_check
from llm_deal_radar.storage.db import connect, migrate, transaction

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


@dataclass
class Case:
    """Соединение и заводской прогон, на котором гоняются пары."""

    connection: sqlite3.Connection
    run_id: int
    check_id: int


def db_path(tmp_path: Path) -> Path:
    return tmp_path / "deal-radar.db"


def open_db(path: Path) -> sqlite3.Connection:
    connection = connect(path)
    migrate(connection)
    return connection


def source_row(connection: sqlite3.Connection) -> int:
    with transaction(connection):
        cursor = connection.execute(
            "INSERT INTO sources (kind, name, url, added_at) VALUES ('pricing_page', ?, ?, ?)",
            ("devin", "https://devin.ai/pricing", NOW.isoformat()),
        )
    return int(cursor.lastrowid or 0)


@pytest.fixture
def case(tmp_path: Path) -> Iterator[Case]:
    connection = open_db(db_path(tmp_path))
    run = run_state.create_run(
        connection,
        trigger=Trigger.MANUAL,
        now=NOW,
        budget_usd=0.5,
        deadline_at=NOW + timedelta(minutes=30),
    )
    check = source_check.open_check(
        connection, run_id=run.id, source_id=source_row(connection), now=NOW
    )
    yield Case(connection=connection, run_id=run.id, check_id=check.id)
    connection.close()


def drive_run(connection: sqlite3.Connection, run_id: int, target: RunState) -> None:
    """Поставить прогон в состояние по разрешённому пути, без прыжков."""
    path = {
        RunState.QUEUED: [],
        RunState.RUNNING: [RunState.RUNNING],
        RunState.SUCCEEDED: [RunState.RUNNING, RunState.SUCCEEDED],
        RunState.PARTIAL: [RunState.RUNNING, RunState.PARTIAL],
        RunState.FAILED: [RunState.RUNNING, RunState.FAILED],
    }[target]
    for state in path:
        code = FailureCode.TIMEOUT if state is RunState.FAILED else None
        run_state.transition_run(connection, run_id, state, now=NOW, failure_code=code)


def drive_check(connection: sqlite3.Connection, check_id: int, target: CheckState) -> None:
    path = {
        CheckState.PENDING: [],
        CheckState.FETCHING: [CheckState.FETCHING],
        CheckState.OK: [CheckState.FETCHING, CheckState.OK],
        CheckState.UNCHANGED: [CheckState.FETCHING, CheckState.UNCHANGED],
        CheckState.FAILED: [CheckState.FETCHING, CheckState.FAILED],
    }[target]
    for state in path:
        code = FailureCode.HTTP_ERROR if state is CheckState.FAILED else None
        source_check.transition_check(connection, check_id, state, now=NOW, failure_code=code)


@pytest.mark.parametrize("source", list(RunState))
@pytest.mark.parametrize("target", list(RunState))
def test_run_transition_pairs_task_0004(case: Case, source: RunState, target: RunState) -> None:
    drive_run(case.connection, case.run_id, source)
    allowed = target in RUN_TRANSITIONS[source]
    code = FailureCode.TIMEOUT if target is RunState.FAILED else None
    if allowed:
        moved = run_state.transition_run(
            case.connection, case.run_id, target, now=NOW, failure_code=code
        )
        assert moved.state is target
        return
    with pytest.raises(TransitionRefused):
        run_state.transition_run(case.connection, case.run_id, target, now=NOW, failure_code=code)
    assert run_state.read_run(case.connection, case.run_id).state is source


@pytest.mark.parametrize("source", list(CheckState))
@pytest.mark.parametrize("target", list(CheckState))
def test_check_transition_pairs_task_0004(
    case: Case, source: CheckState, target: CheckState
) -> None:
    drive_check(case.connection, case.check_id, source)
    allowed = target in CHECK_TRANSITIONS[source]
    code = FailureCode.TIMEOUT if target is CheckState.FAILED else None
    if allowed:
        moved = source_check.transition_check(
            case.connection, case.check_id, target, now=NOW, failure_code=code
        )
        assert moved.state is target
        return
    with pytest.raises(TransitionRefused):
        source_check.transition_check(
            case.connection, case.check_id, target, now=NOW, failure_code=code
        )


def test_failed_without_code_is_refused_task_0004(case: Case) -> None:
    drive_run(case.connection, case.run_id, RunState.RUNNING)
    with pytest.raises(RunRefused) as caught:
        run_state.transition_run(case.connection, case.run_id, RunState.FAILED, now=NOW)
    assert caught.value.code == "failure_code_mismatch"
