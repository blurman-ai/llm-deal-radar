import sqlite3
from dataclasses import dataclass
from datetime import datetime

from llm_deal_radar.domain import (
    FailureCode,
    SourceCheckState,
    source_check_transition_allowed,
)
from llm_deal_radar.pipeline.run_state import InvalidTransitionError
from llm_deal_radar.storage.db import EntityNotFoundError, StorageError, immediate_transaction
from llm_deal_radar.storage.records import SourceCheckRecord, format_time, source_check_from_row

CHECK_INSERT_WITHOUT_ID = "source check insert did not return id"
FAILED_CHECK_REQUIRES_REASON = "failed source check requires failure_code"


@dataclass(frozen=True)
class SourceCheckTransitionData:
    at: datetime
    failure_code: FailureCode | None = None
    http_status: int | None = None
    evidence_id: int | None = None
    retry_count: int = 0


def create_source_check(
    connection: sqlite3.Connection,
    run_id: int,
    source_id: int,
    at: datetime,
) -> int:
    with immediate_transaction(connection) as transaction:
        cursor = transaction.execute(
            """
            INSERT INTO source_checks (
                run_id, source_id, state, created_at, failure_code, retry_count, evidence_id
            ) VALUES (?, ?, ?, ?, NULL, 0, NULL)
            """,
            (run_id, source_id, SourceCheckState.PENDING.value, format_time(at)),
        )
    check_id = cursor.lastrowid
    if check_id is None:
        raise StorageError(CHECK_INSERT_WITHOUT_ID)
    return int(check_id)


def fetch_source_check(connection: sqlite3.Connection, check_id: int) -> SourceCheckRecord:
    row = connection.execute("SELECT * FROM source_checks WHERE id = ?", (check_id,)).fetchone()
    if row is None:
        raise EntityNotFoundError.source_check(check_id)
    return source_check_from_row(row)


def transition_source_check(
    connection: sqlite3.Connection,
    check_id: int,
    target: SourceCheckState,
    data: SourceCheckTransitionData,
) -> None:
    if target is SourceCheckState.FAILED and data.failure_code is None:
        raise StorageError(FAILED_CHECK_REQUIRES_REASON)
    with immediate_transaction(connection) as transaction:
        row = transaction.execute(
            "SELECT * FROM source_checks WHERE id = ?", (check_id,)
        ).fetchone()
        if row is None:
            raise EntityNotFoundError.source_check(check_id)
        current = source_check_from_row(row)
        if not source_check_transition_allowed(current.state, target):
            raise InvalidTransitionError.source_check(current.state.value, target.value)
        started_at = format_time(data.at) if target is SourceCheckState.FETCHING else None
        finished_at = format_time(data.at) if target is not SourceCheckState.FETCHING else None
        transaction.execute(
            """
            UPDATE source_checks
            SET state = ?,
                started_at = COALESCE(?, started_at),
                finished_at = ?,
                failure_code = ?,
                http_status = ?,
                evidence_id = ?,
                retry_count = ?
            WHERE id = ?
            """,
            (
                target.value,
                started_at,
                finished_at,
                None if data.failure_code is None else data.failure_code.value,
                data.http_status,
                data.evidence_id,
                data.retry_count,
                check_id,
            ),
        )
