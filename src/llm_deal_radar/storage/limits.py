"""Наблюдения лимитов: хранение и контур. Пишет одна функция.

Переходы: active → superseded (пришло более свежее наблюдение того же
offer+metric+window+scope+plan+model), active → retracted (источник опровергнут).
Обратных переходов нет: вытесненное остаётся в истории.
"""

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from llm_deal_radar.domain import LimitConfidence, LimitObservationState


class LimitStorageError(RuntimeError):
    pass


@dataclass(frozen=True)
class LimitObservation:
    offer_id: int
    metric: str
    value: float | None
    value_text: str | None
    unit: str | None
    window: str | None
    scope: str | None
    plan: str | None
    model_id: str | None
    endpoint: str | None
    limit_kind: str
    confidence: LimitConfidence
    source_url: str | None
    source_type: str | None
    excerpt: str
    evidence_id: int | None
    verification_run_id: int


def same_subject_key(observation: LimitObservation) -> tuple[str, ...]:
    """Ключ сопоставимости: наблюдения одного предмета вытесняют друг друга."""
    return (
        str(observation.offer_id),
        observation.metric,
        observation.window or "",
        observation.scope or "",
        observation.plan or "",
        observation.model_id or "",
    )


def insert_limit_observation(
    connection: sqlite3.Connection, observation: LimitObservation, at: datetime
) -> int:
    subject = same_subject_key(observation)
    rows = connection.execute(
        """
        SELECT id FROM limit_observations
        WHERE offer_id = ? AND metric = ?
          AND COALESCE(window, '') = ? AND COALESCE(scope, '') = ?
          AND COALESCE(plan, '') = ? AND COALESCE(model_id, '') = ?
          AND state = 'active' AND confidence = ?
        """,
        (
            observation.offer_id,
            observation.metric,
            subject[2],
            subject[3],
            subject[4],
            subject[5],
            observation.confidence.value,
        ),
    ).fetchall()
    for row in rows:
        connection.execute(
            "UPDATE limit_observations SET state = ? WHERE id = ?",
            (LimitObservationState.SUPERSEDED.value, row["id"]),
        )
    cursor = connection.execute(
        """
        INSERT INTO limit_observations (
            offer_id, metric, value, value_text, unit, window, scope, plan,
            model_id, endpoint, limit_kind, confidence, state, source_url,
            source_type, excerpt, evidence_id, verification_run_id,
            checked_at, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            observation.offer_id,
            observation.metric,
            observation.value,
            observation.value_text,
            observation.unit,
            observation.window,
            observation.scope,
            observation.plan,
            observation.model_id,
            observation.endpoint,
            observation.limit_kind,
            observation.confidence.value,
            LimitObservationState.ACTIVE.value,
            observation.source_url,
            observation.source_type,
            observation.excerpt,
            observation.evidence_id,
            observation.verification_run_id,
            at.isoformat(),
            at.isoformat(),
        ),
    )
    rowid = cursor.lastrowid
    if rowid is None:
        raise LimitStorageError
    return int(rowid)


def active_observations(connection: sqlite3.Connection, offer_id: int) -> list[sqlite3.Row]:
    return list(
        connection.execute(
            "SELECT * FROM limit_observations WHERE offer_id = ? AND state = 'active'"
            " ORDER BY metric, confidence",
            (offer_id,),
        ).fetchall()
    )


def observations_state_counts(connection: sqlite3.Connection) -> dict[str, int]:
    rows = connection.execute(
        "SELECT state, COUNT(*) c FROM limit_observations GROUP BY state"
    ).fetchall()
    return {str(row["state"]): int(row["c"]) for row in rows}


def retract_observations(
    connection: sqlite3.Connection, observation_ids: list[int], at: datetime
) -> int:
    """Отзыв ошибочных наблюдений — переход active → retracted, записи не стираются."""
    count = 0
    for observation_id in observation_ids:
        cursor = connection.execute(
            "UPDATE limit_observations SET state = ? WHERE id = ? AND state = 'active'",
            (LimitObservationState.RETRACTED.value, observation_id),
        )
        count += cursor.rowcount
    return count
