"""Утверждения: хранимое состояние, пишет одна функция на переход.

Сущность спеки evidence.md: `extracted → verified | unverified`. Писатель —
этот модуль: extraction без ввода-вывода по контракту импортов, поэтому
решение о вердикте принимает чистая `extraction.verify.check_quote`, а запись
состояния — только здесь.
"""

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from llm_deal_radar.domain import AssertionState, assertion_transition_allowed
from llm_deal_radar.extraction.offers import ExtractedOffer
from llm_deal_radar.extraction.verify import QuoteVerdict
from llm_deal_radar.pipeline.run_state import InvalidTransitionError
from llm_deal_radar.storage.db import EntityNotFoundError, StorageError, immediate_transaction
from llm_deal_radar.storage.records import format_time

ASSERTION_INSERT_WITHOUT_ID = "assertion insert did not return id"
ASSERTION_ROW_MISSING = "assertion row is missing"
ASSERTION_NOT_FOUND = "assertion not found"
ASSERTION_ENTITY = "assertion"


class AssertionNotFoundError(EntityNotFoundError):
    pass


@dataclass(frozen=True)
class AssertionRecord:
    id: int
    run_id: int
    evidence_id: int
    state: AssertionState


def create_assertion(
    connection: sqlite3.Connection,
    run_id: int,
    evidence_id: int,
    source_check_id: int | None,
    offer: ExtractedOffer,
    at: datetime,
) -> int:
    payload_json = json.dumps(offer.payload(), ensure_ascii=False, sort_keys=True)
    with immediate_transaction(connection) as transaction:
        cursor = transaction.execute(
            """
            INSERT INTO assertions (
                run_id, evidence_id, source_check_id, offer_id, state,
                provider, product, offer_type, payload_json, quote, verdict,
                created_at, verified_at
            ) VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, NULL, ?, NULL)
            """,
            (
                run_id,
                evidence_id,
                source_check_id,
                AssertionState.EXTRACTED.value,
                offer.provider,
                offer.product,
                offer.offer_type.value,
                payload_json,
                offer.quote,
                format_time(at),
            ),
        )
    assertion_id = cursor.lastrowid
    if assertion_id is None:
        raise StorageError(ASSERTION_INSERT_WITHOUT_ID)
    return int(assertion_id)


def transition_assertion(
    connection: sqlite3.Connection,
    assertion_id: int,
    target: AssertionState,
    *,
    at: datetime,
    verdict: QuoteVerdict,
    offer_id: int | None = None,
) -> None:
    with immediate_transaction(connection) as transaction:
        row = transaction.execute(
            "SELECT state FROM assertions WHERE id = ?", (assertion_id,)
        ).fetchone()
        if row is None:
            raise AssertionNotFoundError(ASSERTION_NOT_FOUND)
        current_raw = row["state"]
        if not isinstance(current_raw, str):
            raise StorageError(ASSERTION_ROW_MISSING)
        current = AssertionState(current_raw)
        if not assertion_transition_allowed(current, target):
            raise InvalidTransitionError(ASSERTION_ENTITY, current.value, target.value)
        transaction.execute(
            """
            UPDATE assertions
            SET state = ?, verdict = ?, verified_at = ?, offer_id = COALESCE(?, offer_id)
            WHERE id = ?
            """,
            (
                target.value,
                verdict.value,
                format_time(at),
                offer_id,
                assertion_id,
            ),
        )
