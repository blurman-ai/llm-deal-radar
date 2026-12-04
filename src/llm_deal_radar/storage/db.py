"""Подключение, схема и транзакции SQLite.

`CHECK`-ограничения строятся из перечней `domain`: второй список состояний,
написанный руками в DDL, разошёлся бы с кодом молча
(`.agents/rules/16-clean-contour.md`, принцип 1). Схема версионируется
`PRAGMA user_version`; новая версия — новая запись в `MIGRATIONS`.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from llm_deal_radar.domain.catalog import (
    CHANGE_KINDS,
    CHANGE_STATUSES,
    OFFER_KINDS,
    SOURCE_KINDS,
    SOURCE_STATES,
)
from llm_deal_radar.domain.failures import FAILURE_CODES
from llm_deal_radar.domain.states import (
    ACTIVE_RUN_STATES,
    CHECK_STATES,
    RUN_STATES,
    TRIGGERS,
)

SCHEMA_VERSION: Final[int] = 1


def sql_values(values: tuple[str, ...]) -> str:
    """Перечень для `CHECK (… IN (…))` — из того же кортежа, что читает код."""
    return ", ".join(f"'{value}'" for value in values)


_ACTIVE = sql_values(ACTIVE_RUN_STATES)
_RUN_STATES = sql_values(RUN_STATES)
_CHECK_STATES = sql_values(CHECK_STATES)
_TRIGGERS = sql_values(TRIGGERS)
_FAILURES = sql_values(FAILURE_CODES)
_SOURCE_KINDS = sql_values(SOURCE_KINDS)
_SOURCE_STATES = sql_values(SOURCE_STATES)
_OFFER_KINDS = sql_values(OFFER_KINDS)
_CHANGE_STATUSES = sql_values(CHANGE_STATUSES)
_CHANGE_KINDS = sql_values(CHANGE_KINDS)

_V1: Final[tuple[str, ...]] = (
    f"""
    CREATE TABLE runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        state TEXT NOT NULL CHECK (state IN ({_RUN_STATES})),
        trigger TEXT NOT NULL CHECK (trigger IN ({_TRIGGERS})),
        created_at TEXT NOT NULL,
        started_at TEXT,
        finished_at TEXT,
        deadline_at TEXT NOT NULL,
        budget_usd REAL NOT NULL,
        cost_usd REAL NOT NULL DEFAULT 0,
        input_tokens INTEGER NOT NULL DEFAULT 0,
        output_tokens INTEGER NOT NULL DEFAULT 0,
        failure_code TEXT CHECK (failure_code IS NULL OR failure_code IN ({_FAILURES})),
        failure_detail TEXT,
        -- Замок прогона живёт в базе: значение 1 бывает не больше чем у одной
        -- строки, NULL у остальных. Второй прогон отказывает движок, а не память
        -- процесса (specs/runs.md, инвариант 1).
        active INTEGER GENERATED ALWAYS AS (
            CASE WHEN state IN ({_ACTIVE}) THEN 1 ELSE NULL END
        ) STORED,
        CHECK ((state = 'failed') = (failure_code IS NOT NULL))
    )
    """,
    "CREATE UNIQUE INDEX runs_one_active ON runs(active)",
    "CREATE INDEX runs_by_created ON runs(created_at DESC)",
    f"""
    CREATE TABLE sources (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL CHECK (kind IN ({_SOURCE_KINDS})),
        name TEXT NOT NULL,
        url TEXT NOT NULL UNIQUE,
        state TEXT NOT NULL DEFAULT 'candidate' CHECK (state IN ({_SOURCE_STATES})),
        added_at TEXT NOT NULL
    )
    """,
    f"""
    CREATE TABLE source_checks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
        source_id INTEGER NOT NULL REFERENCES sources(id),
        state TEXT NOT NULL CHECK (state IN ({_CHECK_STATES})),
        attempt INTEGER NOT NULL DEFAULT 1,
        started_at TEXT,
        finished_at TEXT,
        failure_code TEXT CHECK (failure_code IS NULL OR failure_code IN ({_FAILURES})),
        text_sha256 TEXT,
        UNIQUE (run_id, source_id, attempt),
        CHECK ((state = 'failed') = (failure_code IS NOT NULL))
    )
    """,
    "CREATE INDEX source_checks_by_run ON source_checks(run_id, state)",
    """
    CREATE TABLE evidence (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id INTEGER REFERENCES runs(id) ON DELETE SET NULL,
        source_id INTEGER REFERENCES sources(id),
        url TEXT NOT NULL,
        fetched_at TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        quote TEXT,
        UNIQUE (url, sha256)
    )
    """,
    f"""
    CREATE TABLE offers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        provider TEXT NOT NULL,
        model_id TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ({_OFFER_KINDS})),
        name TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE (provider, model_id, kind)
    )
    """,
    f"""
    CREATE TABLE offer_snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        offer_id INTEGER NOT NULL REFERENCES offers(id) ON DELETE CASCADE,
        run_id INTEGER REFERENCES runs(id) ON DELETE SET NULL,
        status TEXT NOT NULL CHECK (status IN ({_CHANGE_STATUSES})),
        evidence_id INTEGER REFERENCES evidence(id),
        captured_at TEXT NOT NULL,
        price_in_usd REAL,
        price_out_usd REAL,
        ends_at TEXT
    )
    """,
    "CREATE INDEX offer_snapshots_by_offer ON offer_snapshots(offer_id, captured_at DESC)",
    f"""
    CREATE TABLE changes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        offer_id INTEGER NOT NULL REFERENCES offers(id) ON DELETE CASCADE,
        snapshot_id INTEGER NOT NULL REFERENCES offer_snapshots(id) ON DELETE CASCADE,
        kind TEXT NOT NULL CHECK (kind IN ({_CHANGE_KINDS})),
        detected_at TEXT NOT NULL
    )
    """,
)

MIGRATIONS: Final[tuple[tuple[int, tuple[str, ...]], ...]] = ((1, _V1),)


def connect(path: str | Path) -> sqlite3.Connection:
    """Открыть базу: внешние ключи, WAL и ожидание чужой транзакции."""
    target = str(path)
    if target != ":memory:":
        Path(target).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(target, isolation_level=None, timeout=5.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    if target != ":memory:":
        connection.execute("PRAGMA journal_mode = WAL")
    return connection


def migrate(connection: sqlite3.Connection) -> int:
    """Довести схему до `SCHEMA_VERSION` и вернуть версию."""
    applied = int(connection.execute("PRAGMA user_version").fetchone()[0])
    for version, statements in MIGRATIONS:
        if version <= applied:
            continue
        with transaction(connection):
            for statement in statements:
                connection.execute(statement)
            connection.execute(f"PRAGMA user_version = {version}")
        applied = version
    return applied


@contextmanager
def transaction(connection: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Одна транзакция: `BEGIN IMMEDIATE` берёт запись сразу, а не при коммите."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield connection
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    connection.execute("COMMIT")


def to_text(moment: datetime) -> str:
    """Время в базу — только aware UTC, иначе в строке не видно зоны."""
    if moment.tzinfo is None:
        message = "время без зоны: в базу идёт только aware UTC"
        raise ValueError(message)
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def from_text(value: str | None) -> datetime | None:
    if value is None:
        return None
    return datetime.fromisoformat(value)
