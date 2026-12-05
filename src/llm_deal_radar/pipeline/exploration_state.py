"""Хранимое состояние направлений разведки и их пробных заходов."""

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from llm_deal_radar.domain import (
    EXPLORATION_TRIAL_MEASURED_STATES,
    ArmMeasurement,
    ExplorationArmKind,
    ExplorationArmOrigin,
    ExplorationArmState,
    ExplorationTrialState,
    FailureCode,
    bandit_score,
    exploration_arm_transition_allowed,
    exploration_trial_transition_allowed,
)
from llm_deal_radar.pipeline.run_state import InvalidTransitionError
from llm_deal_radar.storage.db import EntityNotFoundError, StorageError, immediate_transaction
from llm_deal_radar.storage.records import format_time

ARM_INSERT_WITHOUT_ID = "exploration arm insert did not return id"
TRIAL_INSERT_WITHOUT_ID = "exploration trial insert did not return id"
FAILED_TRIAL_REQUIRES_REASON = "failed or skipped exploration trial requires failure_code"


@dataclass(frozen=True)
class ExplorationArmDefinition:
    key: str
    kind: ExplorationArmKind
    origin: ExplorationArmOrigin
    value: str


@dataclass(frozen=True)
class ExplorationArmRecord:
    id: int
    key: str
    kind: ExplorationArmKind
    origin: ExplorationArmOrigin
    state: ExplorationArmState
    value: str


@dataclass(frozen=True)
class ExplorationArmTransitionData:
    at: datetime


@dataclass(frozen=True)
class ExplorationTrialTransitionData:
    at: datetime
    failure_code: FailureCode | None = None
    cost_usd: float = 0.0
    leads_count: int = 0
    verified_count: int = 0


def arm_from_row(row: sqlite3.Row) -> ExplorationArmRecord:
    return ExplorationArmRecord(
        id=int(row["id"]),
        key=str(row["arm_key"]),
        kind=ExplorationArmKind(str(row["kind"])),
        origin=ExplorationArmOrigin(str(row["origin"])),
        state=ExplorationArmState(str(row["state"])),
        value=str(row["value"]),
    )


def fetch_exploration_arm(connection: sqlite3.Connection, arm_id: int) -> ExplorationArmRecord:
    row = connection.execute("SELECT * FROM exploration_arms WHERE id = ?", (arm_id,)).fetchone()
    if row is None:
        raise EntityNotFoundError.exploration_arm(arm_id)
    return arm_from_row(row)


def fetch_exploration_arm_by_key(
    connection: sqlite3.Connection, key: str
) -> ExplorationArmRecord | None:
    row = connection.execute("SELECT * FROM exploration_arms WHERE arm_key = ?", (key,)).fetchone()
    return None if row is None else arm_from_row(row)


def ensure_exploration_arm(
    connection: sqlite3.Connection,
    definition: ExplorationArmDefinition,
    at: datetime,
) -> int:
    existing = fetch_exploration_arm_by_key(connection, definition.key)
    if existing is not None:
        return existing.id
    with immediate_transaction(connection) as transaction:
        cursor = transaction.execute(
            """
            INSERT INTO exploration_arms (
                arm_key, kind, origin, state, value, created_at, updated_at, retired_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL)
            """,
            (
                definition.key,
                definition.kind.value,
                definition.origin.value,
                ExplorationArmState.PROPOSED.value,
                definition.value,
                format_time(at),
                format_time(at),
            ),
        )
    arm_id = cursor.lastrowid
    if arm_id is None:
        raise StorageError(ARM_INSERT_WITHOUT_ID)
    return int(arm_id)


def transition_exploration_arm(
    connection: sqlite3.Connection,
    arm_id: int,
    target: ExplorationArmState,
    data: ExplorationArmTransitionData,
) -> None:
    with immediate_transaction(connection) as transaction:
        row = transaction.execute(
            "SELECT * FROM exploration_arms WHERE id = ?", (arm_id,)
        ).fetchone()
        if row is None:
            raise EntityNotFoundError.exploration_arm(arm_id)
        current = arm_from_row(row)
        if not exploration_arm_transition_allowed(current.state, target):
            raise InvalidTransitionError.exploration_arm(current.state.value, target.value)
        retired_at = format_time(data.at) if target is ExplorationArmState.RETIRED else None
        transaction.execute(
            """
            UPDATE exploration_arms
            SET state = ?, updated_at = ?, retired_at = ?
            WHERE id = ?
            """,
            (target.value, format_time(data.at), retired_at, arm_id),
        )


def create_exploration_trial(
    connection: sqlite3.Connection,
    run_id: int,
    arm_id: int,
    at: datetime,
) -> int:
    with immediate_transaction(connection) as transaction:
        cursor = transaction.execute(
            """
            INSERT INTO exploration_trials (
                run_id, arm_id, state, created_at, started_at, finished_at,
                failure_code, cost_usd, leads_count, verified_count
            ) VALUES (?, ?, ?, ?, NULL, NULL, NULL, 0.0, 0, 0)
            """,
            (run_id, arm_id, ExplorationTrialState.QUEUED.value, format_time(at)),
        )
    trial_id = cursor.lastrowid
    if trial_id is None:
        raise StorageError(TRIAL_INSERT_WITHOUT_ID)
    return int(trial_id)


def transition_exploration_trial(
    connection: sqlite3.Connection,
    trial_id: int,
    target: ExplorationTrialState,
    data: ExplorationTrialTransitionData,
) -> None:
    if (
        target in {ExplorationTrialState.FAILED, ExplorationTrialState.SKIPPED_BUDGET}
        and data.failure_code is None
    ):
        raise StorageError(FAILED_TRIAL_REQUIRES_REASON)
    with immediate_transaction(connection) as transaction:
        row = transaction.execute(
            "SELECT * FROM exploration_trials WHERE id = ?", (trial_id,)
        ).fetchone()
        if row is None:
            raise EntityNotFoundError.exploration_trial(trial_id)
        current = ExplorationTrialState(str(row["state"]))
        if not exploration_trial_transition_allowed(current, target):
            raise InvalidTransitionError.exploration_trial(current.value, target.value)
        started_at = format_time(data.at) if target is ExplorationTrialState.RUNNING else None
        finished_at = (
            format_time(data.at)
            if target
            in {
                ExplorationTrialState.SUCCEEDED,
                ExplorationTrialState.FAILED,
                ExplorationTrialState.SKIPPED_BUDGET,
            }
            else None
        )
        transaction.execute(
            """
            UPDATE exploration_trials
            SET state = ?,
                started_at = COALESCE(?, started_at),
                finished_at = ?,
                failure_code = ?,
                cost_usd = ?,
                leads_count = ?,
                verified_count = ?
            WHERE id = ?
            """,
            (
                target.value,
                started_at,
                finished_at,
                None if data.failure_code is None else data.failure_code.value,
                data.cost_usd,
                data.leads_count,
                data.verified_count,
                trial_id,
            ),
        )


def fail_open_exploration_trials(
    connection: sqlite3.Connection,
    run_id: int,
    at: datetime,
    failure_code: FailureCode,
) -> int:
    rows = connection.execute(
        """
        SELECT id, arm_id, state FROM exploration_trials
        WHERE run_id = ? AND state IN (?, ?)
        """,
        (
            run_id,
            ExplorationTrialState.QUEUED.value,
            ExplorationTrialState.RUNNING.value,
        ),
    ).fetchall()
    failed = 0
    for row in rows:
        transition_exploration_trial(
            connection,
            int(row["id"]),
            ExplorationTrialState.FAILED,
            ExplorationTrialTransitionData(at=at, failure_code=failure_code),
        )
        arm = fetch_exploration_arm(connection, int(row["arm_id"]))
        if arm.state is ExplorationArmState.PROBING:
            transition_exploration_arm(
                connection,
                arm.id,
                ExplorationArmState.FAILED,
                ExplorationArmTransitionData(at=at),
            )
        failed += 1
    return failed


def fail_stale_exploration_trials(
    connection: sqlite3.Connection, at: datetime, failure_code: FailureCode
) -> int:
    """Открытые пробы прошлых прогонов закрываются сбоем до новой работы."""
    rows = connection.execute(
        "SELECT id, arm_id FROM exploration_trials WHERE state IN (?, ?)",
        (ExplorationTrialState.QUEUED.value, ExplorationTrialState.RUNNING.value),
    ).fetchall()
    for row in rows:
        transition_exploration_trial(
            connection,
            int(row["id"]),
            ExplorationTrialState.FAILED,
            ExplorationTrialTransitionData(at=at, failure_code=failure_code),
        )
        arm = fetch_exploration_arm(connection, int(row["arm_id"]))
        if arm.state is ExplorationArmState.PROBING:
            transition_exploration_arm(
                connection,
                arm.id,
                ExplorationArmState.FAILED,
                ExplorationArmTransitionData(at=at),
            )
    return len(rows)


def exploration_measurements(connection: sqlite3.Connection) -> dict[int, ArmMeasurement]:
    """Накопленные измерения плеч по завершённым пробам."""
    measured_states = tuple(sorted(state.value for state in EXPLORATION_TRIAL_MEASURED_STATES))
    rows = connection.execute(
        """
        SELECT arm_id, cost_usd, leads_count, verified_count
        FROM exploration_trials
        WHERE state IN (?, ?)
        """,
        measured_states,
    ).fetchall()
    result: dict[int, list[float]] = {}
    for row in rows:
        values = result.setdefault(int(row["arm_id"]), [0.0, 0.0, 0.0, 0.0])
        values[0] += 1.0
        values[1] += float(row["cost_usd"])
        values[2] += float(row["leads_count"])
        values[3] += float(row["verified_count"])
    return {
        arm_id: ArmMeasurement(
            trials=int(values[0]),
            cost_usd=round(values[1], 8),
            leads=int(values[2]),
            verified=int(values[3]),
        )
        for arm_id, values in result.items()
    }


def arm_rank_key(
    arm: ExplorationArmRecord,
    measurements: dict[int, ArmMeasurement],
    total_trials: int,
) -> tuple[float, str]:
    if arm.id in measurements:
        measurement = measurements[arm.id]
    else:
        measurement = ArmMeasurement(trials=0, leads=0, verified=0, cost_usd=0.0)
    return (-bandit_score(measurement, total_trials), arm.key)
