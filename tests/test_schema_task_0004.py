"""task-0004: ограничения SQLite построены из перечней `domain`.

Второй список состояний, написанный руками в DDL, разошёлся бы с кодом молча
(`.agents/rules/16-clean-contour.md`, принцип 1).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from llm_deal_radar.domain.failures import FAILURE_CODES
from llm_deal_radar.domain.states import (
    ACTIVE_RUN_STATES,
    CHECK_STATES,
    RUN_STATES,
    TRIGGERS,
)
from llm_deal_radar.storage.db import MIGRATIONS, connect, migrate

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC).isoformat()


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    opened = connect(tmp_path / "deal-radar.db")
    migrate(opened)
    yield opened
    opened.close()


def insert_run(connection: sqlite3.Connection, state: str, code: str | None = None) -> None:
    connection.execute(
        "INSERT INTO runs (state, trigger, created_at, deadline_at, budget_usd, failure_code) "
        "VALUES (?, 'manual', ?, ?, 0.5, ?)",
        (state, NOW, NOW, code),
    )


def test_every_declared_run_state_is_accepted_task_0004(
    connection: sqlite3.Connection,
) -> None:
    for state in RUN_STATES:
        if state in ACTIVE_RUN_STATES:
            continue  # активных бывает не больше одного; их проверит тест замка
        code = FAILURE_CODES[0] if state == "failed" else None
        insert_run(connection, state, code)
    inserted = connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    assert inserted == len(RUN_STATES) - len(ACTIVE_RUN_STATES)


def test_unknown_state_is_refused_task_0004(connection: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        insert_run(connection, "exploded")


def test_failed_without_code_is_refused_task_0004(connection: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        insert_run(connection, "failed")


def test_unknown_failure_code_is_refused_task_0004(connection: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        insert_run(connection, "failed", "some_text")


def test_every_declared_trigger_is_accepted_task_0004(connection: sqlite3.Connection) -> None:
    for trigger in TRIGGERS:
        connection.execute(
            "INSERT INTO runs (state, trigger, created_at, deadline_at, budget_usd) "
            "VALUES ('succeeded', ?, ?, ?, 0.5)",
            (trigger, NOW, NOW),
        )
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO runs (state, trigger, created_at, deadline_at, budget_usd) "
            "VALUES ('succeeded', 'magic', ?, ?, 0.5)",
            (NOW, NOW),
        )


def test_schema_text_mentions_every_declared_state_task_0004() -> None:
    ddl = " ".join(" ".join(statements) for _, statements in MIGRATIONS)
    for values in (RUN_STATES, CHECK_STATES, TRIGGERS, FAILURE_CODES):
        for value in values:
            assert f"'{value}'" in ddl, f"{value} объявлен в domain, но не в схеме"


def test_migrate_is_repeatable_task_0004(tmp_path: Path) -> None:
    connection = connect(tmp_path / "deal-radar.db")
    first = migrate(connection)
    second = migrate(connection)
    connection.close()
    assert first == second
