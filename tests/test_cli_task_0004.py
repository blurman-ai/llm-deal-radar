"""task-0004: пустой прогон запускается командой — руками и по расписанию.

Расписание внешнее: systemd-таймер или cron зовёт ту же команду с
`--trigger schedule`.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from llm_deal_radar.domain.states import Trigger
from llm_deal_radar.pipeline import run_state
from llm_deal_radar.pipeline.__main__ import main
from llm_deal_radar.storage.db import connect, migrate

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


@pytest.fixture
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "deal-radar.db"
    monkeypatch.setenv("DATABASE_PATH", str(path))
    return path


def read_runs(path: Path) -> list[sqlite3.Row]:
    connection = connect(path)
    try:
        return connection.execute(
            "SELECT state, trigger, started_at, finished_at FROM runs ORDER BY id"
        ).fetchall()
    finally:
        connection.close()


def test_cli_runs_and_records_time_task_0004(database: Path) -> None:
    assert main(["--trigger", "schedule"]) == 0
    rows = read_runs(database)
    assert len(rows) == 1
    assert rows[0]["state"] == "succeeded"
    assert rows[0]["trigger"] == "schedule"
    assert rows[0]["started_at"] is not None
    assert rows[0]["finished_at"] is not None


def test_cli_runs_twice_in_a_row_task_0004(database: Path) -> None:
    assert main([]) == 0
    assert main([]) == 0
    assert [row["state"] for row in read_runs(database)] == ["succeeded", "succeeded"]


def test_cli_refuses_while_a_run_is_active_task_0004(database: Path) -> None:
    connection = connect(database)
    migrate(connection)
    run_state.create_run(
        connection,
        trigger=Trigger.MANUAL,
        now=NOW,
        budget_usd=0.5,
        deadline_at=NOW + timedelta(minutes=30),
    )
    connection.close()

    assert main([]) == 2
    assert len(read_runs(database)) == 1
