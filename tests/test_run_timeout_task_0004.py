"""task-0004: зависший прогон уходит в `failed` по сроку, с кодом `timeout`.

Выход из ожидания объявлен переходом, а не оставлен на «когда-нибудь»
(`.agents/rules/16-clean-contour.md`, принцип 3).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from llm_deal_radar.domain.failures import FailureCode
from llm_deal_radar.domain.states import RunState, Trigger
from llm_deal_radar.pipeline import run_state
from llm_deal_radar.storage.db import connect, migrate

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    opened = connect(tmp_path / "deal-radar.db")
    migrate(opened)
    yield opened
    opened.close()


def running_run(connection: sqlite3.Connection, deadline_minutes: int) -> int:
    run = run_state.create_run(
        connection,
        trigger=Trigger.SCHEDULE,
        now=NOW,
        budget_usd=0.5,
        deadline_at=NOW + timedelta(minutes=deadline_minutes),
    )
    return run_state.transition_run(connection, run.id, RunState.RUNNING, now=NOW).id


def test_overdue_run_fails_with_timeout_task_0004(connection: sqlite3.Connection) -> None:
    run_id = running_run(connection, deadline_minutes=30)
    closed = run_state.fail_overdue(connection, now=NOW + timedelta(minutes=31))
    assert [run.id for run in closed] == [run_id]
    measured = run_state.read_run(connection, run_id)
    assert measured.state is RunState.FAILED
    assert measured.failure_code is FailureCode.TIMEOUT
    assert measured.finished_at == NOW + timedelta(minutes=31)
    assert measured.failure_detail is not None


def test_run_in_time_is_left_running_task_0004(connection: sqlite3.Connection) -> None:
    run_id = running_run(connection, deadline_minutes=30)
    assert run_state.fail_overdue(connection, now=NOW + timedelta(minutes=1)) == []
    assert run_state.read_run(connection, run_id).state is RunState.RUNNING


def test_second_pass_changes_nothing_task_0004(connection: sqlite3.Connection) -> None:
    running_run(connection, deadline_minutes=30)
    assert run_state.fail_overdue(connection, now=NOW + timedelta(minutes=31))
    assert run_state.fail_overdue(connection, now=NOW + timedelta(minutes=60)) == []


def test_place_is_free_after_timeout_task_0004(connection: sqlite3.Connection) -> None:
    running_run(connection, deadline_minutes=30)
    run_state.fail_overdue(connection, now=NOW + timedelta(minutes=31))
    later = run_state.create_run(
        connection,
        trigger=Trigger.SCHEDULE,
        now=NOW + timedelta(minutes=32),
        budget_usd=0.5,
        deadline_at=NOW + timedelta(minutes=90),
    )
    assert later.is_active
