"""task-0004: второй прогон при идущем не создаётся — замок в базе, не в памяти.

`specs/runs.md`, инвариант 1. Замок — уникальный индекс по сгенерированной
колонке `active`, поэтому его видит и второй процесс, и второй поток.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from llm_deal_radar.domain.failures import RunActive
from llm_deal_radar.domain.runs import Run
from llm_deal_radar.domain.states import RunState, Trigger
from llm_deal_radar.pipeline import run_state
from llm_deal_radar.pipeline.runner import Limits, run_once
from llm_deal_radar.storage.db import connect, migrate

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


def start(connection: sqlite3.Connection, now: datetime = NOW) -> Run:
    return run_state.create_run(
        connection,
        trigger=Trigger.MANUAL,
        now=now,
        budget_usd=0.5,
        deadline_at=now + timedelta(minutes=30),
    )


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    opened = connect(tmp_path / "deal-radar.db")
    migrate(opened)
    yield opened
    opened.close()


def test_second_run_is_refused_task_0004(connection: sqlite3.Connection) -> None:
    first = start(connection)
    with pytest.raises(RunActive) as caught:
        start(connection)
    assert caught.value.run_id == first.id
    assert run_state.active_run(connection) is not None


def test_place_is_free_after_finish_task_0004(connection: sqlite3.Connection) -> None:
    first = start(connection)
    run_state.transition_run(connection, first.id, RunState.RUNNING, now=NOW)
    run_state.transition_run(connection, first.id, RunState.SUCCEEDED, now=NOW)
    second = start(connection)
    assert second.id != first.id
    assert run_state.active_run(connection) is not None


def test_two_threads_create_one_run_task_0004(tmp_path: Path) -> None:
    """Замок держит база: два потока стартуют одновременно, прогон один."""
    path = tmp_path / "deal-radar.db"
    setup = connect(path)
    migrate(setup)
    setup.close()

    barrier = threading.Barrier(2)
    started: list[Run] = []
    refused: list[int] = []

    def attempt() -> None:
        connection = connect(path)
        try:
            barrier.wait(timeout=5)
            try:
                started.append(start(connection))
            except RunActive as error:
                refused.append(error.run_id)
        finally:
            connection.close()

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert len(started) == 1
    assert refused == [started[0].id]


def test_empty_run_passes_states_task_0004(connection: sqlite3.Connection) -> None:
    run = run_once(connection, trigger=Trigger.SCHEDULE, now=NOW, limits=Limits())
    assert run.state is RunState.SUCCEEDED
    assert run.trigger is Trigger.SCHEDULE
    assert run.duration_sec == 0.0
    assert run.failure_code is None


def test_cost_accumulates_while_running_task_0004(connection: sqlite3.Connection) -> None:
    run = start(connection)
    run = run_state.transition_run(connection, run.id, RunState.RUNNING, now=NOW)
    run_state.record_cost(connection, run.id, cost_usd=0.02, input_tokens=100, output_tokens=20)
    run_state.record_cost(connection, run.id, cost_usd=0.03, input_tokens=150, output_tokens=30)
    measured = run_state.read_run(connection, run.id)
    assert measured.cost_usd == pytest.approx(0.05)
    assert measured.input_tokens == 250
    assert measured.output_tokens == 50
