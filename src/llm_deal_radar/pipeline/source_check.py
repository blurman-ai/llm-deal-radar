"""Единственный писатель состояния проверки источника.

Таблица переходов — в `domain.states`; здесь одна функция на переход. Проверка —
попытка получить данные одного источника в рамках прогона (`specs/runs.md`).
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from llm_deal_radar.domain.checks import SourceCheck
from llm_deal_radar.domain.failures import FailureCode, RefusalCode, RunRefused, StageFailed
from llm_deal_radar.domain.states import CHECK_TRANSITIONS, CheckState, TransitionRefused
from llm_deal_radar.storage.db import from_text, to_text, transaction

OWNER = "pipeline.source_check"

_SELECT = (
    "SELECT id, run_id, source_id, state, attempt, started_at, finished_at, "
    "failure_code, text_sha256 FROM source_checks"
)


def open_check(
    connection: sqlite3.Connection,
    *,
    run_id: int,
    source_id: int,
    now: datetime,
    attempt: int = 1,
) -> SourceCheck:
    """Завести проверку в `pending`: её ещё не начинали."""
    with transaction(connection):
        cursor = connection.execute(
            "INSERT INTO source_checks (run_id, source_id, state, attempt) VALUES (?, ?, ?, ?)",
            (run_id, source_id, CheckState.PENDING.value, attempt),
        )
        check_id = _inserted_id(cursor.lastrowid)
    return read_check(connection, check_id)


def transition_check(
    connection: sqlite3.Connection,
    check_id: int,
    target: CheckState,
    *,
    now: datetime,
    failure_code: FailureCode | None = None,
    text_sha256: str | None = None,
) -> SourceCheck:
    """Сменить состояние проверки, если переход есть в таблице."""
    with transaction(connection):
        row = connection.execute(
            "SELECT state FROM source_checks WHERE id = ?", (check_id,)
        ).fetchone()
        if row is None:
            raise RunRefused(RefusalCode.CHECK_NOT_FOUND, str(check_id))
        source = CheckState(row["state"])
        allowed = CHECK_TRANSITIONS[source]
        if target not in allowed:
            raise TransitionRefused(
                OWNER, source.value, target.value, frozenset(state.value for state in allowed)
            )
        if (target is CheckState.FAILED) != (failure_code is not None):
            raise RunRefused(
                RefusalCode.FAILURE_CODE_MISMATCH,
                f"код отказа обязателен ровно у failed, состояние {target.value}",
            )

        columns = ["state = ?"]
        values: list[object] = [target.value]
        if target is CheckState.FETCHING:
            columns.append("started_at = ?")
            values.append(to_text(now))
        if target in (CheckState.OK, CheckState.UNCHANGED, CheckState.FAILED):
            columns.append("finished_at = ?")
            values.append(to_text(now))
        if failure_code is not None:
            columns.append("failure_code = ?")
            values.append(failure_code.value)
        if text_sha256 is not None:
            columns.append("text_sha256 = ?")
            values.append(text_sha256)
        # Имена колонок — литералы этого модуля, значения — параметры запроса.
        connection.execute(
            f"UPDATE source_checks SET {', '.join(columns)} WHERE id = ?",  # noqa: S608
            (*values, check_id),
        )
    return read_check(connection, check_id)


def read_check(connection: sqlite3.Connection, check_id: int) -> SourceCheck:
    row = connection.execute(f"{_SELECT} WHERE id = ?", (check_id,)).fetchone()
    if row is None:
        raise RunRefused(RefusalCode.CHECK_NOT_FOUND, str(check_id))
    return _row_to_check(row)


def checks_of(connection: sqlite3.Connection, run_id: int) -> list[SourceCheck]:
    rows = connection.execute(f"{_SELECT} WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
    return [_row_to_check(row) for row in rows]


def _row_to_check(row: sqlite3.Row) -> SourceCheck:
    code = row["failure_code"]
    return SourceCheck(
        id=int(row["id"]),
        run_id=int(row["run_id"]),
        source_id=int(row["source_id"]),
        state=CheckState(row["state"]),
        attempt=int(row["attempt"]),
        started_at=from_text(row["started_at"]),
        finished_at=from_text(row["finished_at"]),
        failure_code=FailureCode(code) if code is not None else None,
        text_sha256=row["text_sha256"],
    )


def _inserted_id(lastrowid: int | None) -> int:
    """Вставка смогла не донести id — это отказ, а не строка номер ноль."""
    if lastrowid is None:
        raise StageFailed(FailureCode.STORAGE, "вставка проверки не вернула id")
    return int(lastrowid)
