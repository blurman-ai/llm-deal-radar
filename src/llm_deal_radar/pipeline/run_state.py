"""Единственный писатель состояния прогона.

Перечень состояний и таблица переходов живут в `domain.states`; здесь — одна
функция на переход и одна транзакция, в которой меняется поле вместе с данными
перехода (`.agents/rules/16-clean-contour.md`, принципы 1 и 2). Другого места,
где пишется `runs.state`, в коде нет — это стережёт
`tests/test_writer_guard_task_0004.py`.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from llm_deal_radar.domain.failures import (
    FailureCode,
    RefusalCode,
    RunActive,
    RunRefused,
    StageFailed,
)
from llm_deal_radar.domain.runs import Run
from llm_deal_radar.domain.states import (
    ACTIVE_RUN_STATES,
    RUN_TRANSITIONS,
    TERMINAL_RUN_STATES,
    RunState,
    TransitionRefused,
    Trigger,
)
from llm_deal_radar.storage.db import from_text, to_text, transaction

OWNER = "pipeline.run_state"

# Активные состояния берутся из перечня, а не переписываются в SQL руками:
# в запрос уходят их значения как параметры.
_ACTIVE_PLACEHOLDERS = ", ".join("?" for _ in ACTIVE_RUN_STATES)
_ACTIVE_SQL = f"({_ACTIVE_PLACEHOLDERS})"
_ADD_COST_SQL = (
    "UPDATE runs SET cost_usd = cost_usd + ?, input_tokens = input_tokens + ?, "
    "output_tokens = output_tokens + ? WHERE id = ?"
)

_SELECT = (
    "SELECT id, state, trigger, created_at, started_at, finished_at, deadline_at, "
    "budget_usd, cost_usd, input_tokens, output_tokens, failure_code, failure_detail FROM runs"
)


def create_run(
    connection: sqlite3.Connection,
    *,
    trigger: Trigger,
    now: datetime,
    budget_usd: float,
    deadline_at: datetime,
) -> Run:
    """Поставить прогон в очередь. Место занято — отказ, а не второй прогон."""
    if budget_usd <= 0:
        raise RunRefused(RefusalCode.BAD_BUDGET, f"потолок стоимости {budget_usd} не больше нуля")
    if deadline_at <= now:
        raise RunRefused(RefusalCode.BAD_DEADLINE, "срок окончания уже прошёл")
    try:
        with transaction(connection):
            cursor = connection.execute(
                "INSERT INTO runs (state, trigger, created_at, deadline_at, budget_usd) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    RunState.QUEUED.value,
                    trigger.value,
                    to_text(now),
                    to_text(deadline_at),
                    budget_usd,
                ),
            )
            run_id = _inserted_id(cursor.lastrowid)
    except sqlite3.IntegrityError as error:
        active = active_run(connection)
        if active is None:
            raise
        raise RunActive(active.id) from error
    return read_run(connection, run_id)


def transition_run(
    connection: sqlite3.Connection,
    run_id: int,
    target: RunState,
    *,
    now: datetime,
    failure_code: FailureCode | None = None,
    failure_detail: str | None = None,
    cost_usd: float | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
) -> Run:
    """Сменить состояние прогона, если переход есть в таблице."""
    with transaction(connection):
        row = connection.execute("SELECT state FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise RunRefused(RefusalCode.RUN_NOT_FOUND, str(run_id))
        source = RunState(row["state"])
        allowed = RUN_TRANSITIONS[source]
        if target not in allowed:
            raise TransitionRefused(
                OWNER, source.value, target.value, frozenset(state.value for state in allowed)
            )
        if (target is RunState.FAILED) != (failure_code is not None):
            raise RunRefused(
                RefusalCode.FAILURE_CODE_MISMATCH,
                f"код отказа обязателен ровно у failed, состояние {target.value}",
            )
        columns, values = _transition_values(
            target,
            now=now,
            failure_code=failure_code,
            failure_detail=failure_detail,
            extra=(("cost_usd", cost_usd), ("input_tokens", input_tokens),
                   ("output_tokens", output_tokens)),
        )
        # Имена колонок — литералы этого модуля, значения — параметры запроса.
        connection.execute(
            f"UPDATE runs SET {', '.join(columns)} WHERE id = ?",  # noqa: S608
            (*values, run_id),
        )
    return read_run(connection, run_id)


def _transition_values(
    target: RunState,
    *,
    now: datetime,
    failure_code: FailureCode | None,
    failure_detail: str | None,
    extra: tuple[tuple[str, object | None], ...],
) -> tuple[list[str], list[object]]:
    """Колонки одной смены состояния: поле, время перехода и данные перехода."""
    columns = ["state = ?"]
    values: list[object] = [target.value]
    if target is RunState.RUNNING:
        columns.append("started_at = ?")
        values.append(to_text(now))
    if target in TERMINAL_RUN_STATES:
        columns.append("finished_at = ?")
        values.append(to_text(now))
    if failure_code is not None:
        columns.append("failure_code = ?")
        values.append(failure_code.value)
    if failure_detail is not None:
        columns.append("failure_detail = ?")
        values.append(failure_detail[:500])
    for name, value in extra:
        if value is not None:
            columns.append(f"{name} = ?")
            values.append(value)
    return columns, values


def fail_overdue(connection: sqlite3.Connection, *, now: datetime) -> list[Run]:
    """Зависшие прогоны — в `failed` с кодом `timeout`. Выход из ожидания назван."""
    overdue = [
        run
        for run in active_runs(connection)
        if run.deadline_at <= now and run.state is RunState.RUNNING
    ]
    return [
        transition_run(
            connection,
            run.id,
            RunState.FAILED,
            now=now,
            failure_code=FailureCode.TIMEOUT,
            failure_detail=f"прогон не уложился в срок {to_text(run.deadline_at)}",
        )
        for run in overdue
    ]


def active_run(connection: sqlite3.Connection) -> Run | None:
    rows = active_runs(connection)
    return rows[0] if rows else None


def active_runs(connection: sqlite3.Connection) -> list[Run]:
    rows = connection.execute(
        f"{_SELECT} WHERE state IN {_ACTIVE_SQL} ORDER BY id DESC", ACTIVE_RUN_STATES
    ).fetchall()
    return [_row_to_run(row) for row in rows]


def read_run(connection: sqlite3.Connection, run_id: int) -> Run:
    row = connection.execute(f"{_SELECT} WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        raise RunRefused(RefusalCode.RUN_NOT_FOUND, str(run_id))
    return _row_to_run(row)


def _row_to_run(row: sqlite3.Row) -> Run:
    code = row["failure_code"]
    return Run(
        id=int(row["id"]),
        state=RunState(row["state"]),
        trigger=Trigger(row["trigger"]),
        created_at=_required(row["created_at"]),
        deadline_at=_required(row["deadline_at"]),
        budget_usd=float(row["budget_usd"]),
        started_at=from_text(row["started_at"]),
        finished_at=from_text(row["finished_at"]),
        cost_usd=float(row["cost_usd"]),
        input_tokens=int(row["input_tokens"]),
        output_tokens=int(row["output_tokens"]),
        failure_code=FailureCode(code) if code is not None else None,
        failure_detail=row["failure_detail"],
    )


def _required(value: str | None) -> datetime:
    moment = from_text(value)
    if moment is None:
        raise RunRefused(RefusalCode.RUN_BROKEN, "обязательное время в строке прогона пустое")
    return moment


def record_cost(
    connection: sqlite3.Connection,
    run_id: int,
    *,
    cost_usd: float,
    input_tokens: int,
    output_tokens: int,
) -> Run:
    """Дописать расход прогона: та же строка, та же транзакция, состояние не меняется."""
    with transaction(connection):
        current = read_run(connection, run_id)
        if not current.is_active:
            raise StageFailed(FailureCode.STORAGE, f"прогон {run_id} закрыт: расход некуда писать")
        connection.execute(
            _ADD_COST_SQL, (cost_usd, input_tokens, output_tokens, run_id)
        )
    return read_run(connection, run_id)


def _inserted_id(lastrowid: int | None) -> int:
    """Вставка смогла не донести id — это отказ, а не строка номер ноль."""
    if lastrowid is None:
        raise StageFailed(FailureCode.STORAGE, "вставка прогона не вернула id")
    return int(lastrowid)
