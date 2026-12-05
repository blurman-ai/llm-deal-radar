import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from llm_deal_radar.domain import FailureCode, RunState, TriggerKind, run_transition_allowed
from llm_deal_radar.storage.db import EntityNotFoundError, StorageError, immediate_transaction
from llm_deal_radar.storage.records import RunRecord, format_time, parse_time, run_from_row

FAILED_RUN_REQUIRES_REASON = "failed run requires failure_code"
ACTIVE_RUN_CONFLICT = "active run already exists"
RUN_INSERT_WITHOUT_ID = "run insert did not return id"
ACTIVE_RUN_CONFLICT_WITHOUT_ROW = "active run conflict without active run"
RUN_DEADLINE_MISSING = "run deadline is missing"
RUN_ID_MISSING = "run id is missing"


class InvalidTransitionError(StorageError):
    def __init__(self, entity: str, current: str, target: str) -> None:
        super().__init__(f"invalid {entity} transition: {current} -> {target}")

    @classmethod
    def run(cls, current: str, target: str) -> "InvalidTransitionError":
        return cls("run", current, target)

    @classmethod
    def source(cls, current: str, target: str) -> "InvalidTransitionError":
        return cls("source", current, target)

    @classmethod
    def source_check(cls, current: str, target: str) -> "InvalidTransitionError":
        return cls("source check", current, target)

    @classmethod
    def exploration_arm(cls, current: str, target: str) -> "InvalidTransitionError":
        return cls("exploration arm", current, target)

    @classmethod
    def exploration_trial(cls, current: str, target: str) -> "InvalidTransitionError":
        return cls("exploration trial", current, target)


class RunConflictError(StorageError):
    pass


@dataclass(frozen=True)
class RunTransitionData:
    at: datetime
    failure_code: FailureCode | None = None
    error_detail: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


@dataclass(frozen=True)
class RunRequest:
    run_id: int
    created: bool


def fetch_run(connection: sqlite3.Connection, run_id: int) -> RunRecord:
    row = connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        raise EntityNotFoundError.run(run_id)
    return run_from_row(row)


def create_run(
    connection: sqlite3.Connection,
    trigger_kind: TriggerKind,
    at: datetime,
    timeout: timedelta,
) -> int:
    try:
        with immediate_transaction(connection) as transaction:
            cursor = transaction.execute(
                """
                INSERT INTO runs (
                    state, trigger_kind, created_at, deadline_at, failure_code,
                    input_tokens, output_tokens, cost_usd, error_detail
                ) VALUES (?, ?, ?, ?, NULL, 0, 0, 0.0, NULL)
                """,
                (
                    RunState.QUEUED.value,
                    trigger_kind.value,
                    format_time(at),
                    format_time(at + timeout),
                ),
            )
    except sqlite3.IntegrityError as exc:
        raise RunConflictError(ACTIVE_RUN_CONFLICT) from exc
    run_id = cursor.lastrowid
    if run_id is None:
        raise StorageError(RUN_INSERT_WITHOUT_ID)
    return int(run_id)


def active_run(connection: sqlite3.Connection) -> RunRecord | None:
    row = connection.execute(
        """
        SELECT * FROM runs
        WHERE state IN (?, ?)
        ORDER BY id DESC
        LIMIT 1
        """,
        (RunState.QUEUED.value, RunState.RUNNING.value),
    ).fetchone()
    return None if row is None else run_from_row(row)


def request_run(
    connection: sqlite3.Connection,
    trigger_kind: TriggerKind,
    at: datetime,
    timeout: timedelta,
) -> RunRequest:
    try:
        return RunRequest(run_id=create_run(connection, trigger_kind, at, timeout), created=True)
    except RunConflictError:
        current = active_run(connection)
        if current is None:
            raise StorageError(ACTIVE_RUN_CONFLICT_WITHOUT_ROW) from None
        return RunRequest(run_id=current.id, created=False)


def transition_run(
    connection: sqlite3.Connection,
    run_id: int,
    target: RunState,
    data: RunTransitionData,
) -> None:
    if target is RunState.FAILED and data.failure_code is None:
        raise StorageError(FAILED_RUN_REQUIRES_REASON)
    with immediate_transaction(connection) as transaction:
        row = transaction.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise EntityNotFoundError.run(run_id)
        current = run_from_row(row)
        if not run_transition_allowed(current.state, target):
            raise InvalidTransitionError.run(current.state.value, target.value)
        started_at = format_time(data.at) if target is RunState.RUNNING else None
        finished_at = (
            format_time(data.at)
            if target in {RunState.SUCCEEDED, RunState.PARTIAL, RunState.FAILED}
            else None
        )
        transaction.execute(
            """
            UPDATE runs
            SET state = ?,
                started_at = COALESCE(?, started_at),
                finished_at = ?,
                failure_code = ?,
                error_detail = ?,
                input_tokens = input_tokens + ?,
                output_tokens = output_tokens + ?,
                cost_usd = cost_usd + ?
            WHERE id = ?
            """,
            (
                target.value,
                started_at,
                finished_at,
                None if data.failure_code is None else data.failure_code.value,
                data.error_detail,
                data.input_tokens,
                data.output_tokens,
                data.cost_usd,
                run_id,
            ),
        )


def record_run_usage(
    connection: sqlite3.Connection,
    run_id: int,
    *,
    input_tokens: int,
    output_tokens: int,
    cost_usd: float,
) -> None:
    """Стоимость и токены прогона накапливаются по мере работы этапов.

    Перехода состояния здесь нет, но писатель тот же, что у прогона: счётчики
    — часть записи прогона, снаружи их никто не меняет.
    """
    with immediate_transaction(connection) as transaction:
        transaction.execute(
            """
            UPDATE runs
            SET input_tokens = input_tokens + ?,
                output_tokens = output_tokens + ?,
                cost_usd = cost_usd + ?
            WHERE id = ?
            """,
            (input_tokens, output_tokens, cost_usd, run_id),
        )


def fail_expired_runs(connection: sqlite3.Connection, at: datetime) -> tuple[int, ...]:
    rows = connection.execute(
        "SELECT id, deadline_at FROM runs WHERE state = ?",
        (RunState.RUNNING.value,),
    ).fetchall()
    expired: list[int] = []
    for row in rows:
        deadline_text = row["deadline_at"]
        if not isinstance(deadline_text, str):
            raise StorageError(RUN_DEADLINE_MISSING)
        if parse_time(deadline_text) <= at:
            run_id = row["id"]
            if not isinstance(run_id, int):
                raise StorageError(RUN_ID_MISSING)
            transition_run(
                connection,
                run_id,
                RunState.FAILED,
                RunTransitionData(at=at, failure_code=FailureCode.TIMEOUT),
            )
            expired.append(run_id)
    return tuple(expired)
