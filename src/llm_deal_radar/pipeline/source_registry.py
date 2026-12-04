import sqlite3
from dataclasses import dataclass
from datetime import datetime

from llm_deal_radar.domain import SourceKind, SourceState, source_transition_allowed
from llm_deal_radar.pipeline.run_state import InvalidTransitionError
from llm_deal_radar.storage.db import EntityNotFoundError, StorageError, immediate_transaction
from llm_deal_radar.storage.records import SourceRecord, format_time, source_from_row

SOURCE_INSERT_WITHOUT_ID = "source insert did not return id"


@dataclass(frozen=True)
class SourceDefinition:
    key: str
    kind: SourceKind
    name: str
    url: str
    official: bool
    initial_state: SourceState


@dataclass(frozen=True)
class SourceTransitionData:
    at: datetime


def create_source(
    connection: sqlite3.Connection,
    definition: SourceDefinition,
    at: datetime,
) -> int:
    with immediate_transaction(connection) as transaction:
        cursor = transaction.execute(
            """
            INSERT INTO sources (key, kind, state, name, url, official, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                definition.key,
                definition.kind.value,
                definition.initial_state.value,
                definition.name,
                definition.url,
                int(definition.official),
                format_time(at),
            ),
        )
    source_id = cursor.lastrowid
    if source_id is None:
        raise StorageError(SOURCE_INSERT_WITHOUT_ID)
    return int(source_id)


def fetch_source(connection: sqlite3.Connection, source_id: int) -> SourceRecord:
    row = connection.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
    if row is None:
        raise EntityNotFoundError.source(source_id)
    return source_from_row(row)


def fetch_source_by_key(connection: sqlite3.Connection, key: str) -> SourceRecord | None:
    row = connection.execute("SELECT * FROM sources WHERE key = ?", (key,)).fetchone()
    return None if row is None else source_from_row(row)


def transition_source(
    connection: sqlite3.Connection,
    source_id: int,
    target: SourceState,
    data: SourceTransitionData,
) -> None:
    with immediate_transaction(connection) as transaction:
        row = transaction.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
        if row is None:
            raise EntityNotFoundError.source(source_id)
        current = source_from_row(row)
        if not source_transition_allowed(current.state, target):
            raise InvalidTransitionError.source(current.state.value, target.value)
        retired_at = format_time(data.at) if target is SourceState.RETIRED else None
        transaction.execute(
            "UPDATE sources SET state = ?, retired_at = ? WHERE id = ?",
            (target.value, retired_at, source_id),
        )
