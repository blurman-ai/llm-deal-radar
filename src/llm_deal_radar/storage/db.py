import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from enum import Enum
from pathlib import Path

from llm_deal_radar.domain import (
    AssertionState,
    ChangeStatus,
    EvidenceKind,
    EvidenceLinkKind,
    ExplorationArmKind,
    ExplorationArmOrigin,
    ExplorationArmState,
    ExplorationTrialState,
    FailureCode,
    OfferType,
    RunState,
    SourceCheckState,
    SourceKind,
    SourceState,
    TriggerKind,
)


class StorageError(RuntimeError):
    pass


class TransactionError(StorageError):
    @classmethod
    def nested(cls) -> "TransactionError":
        return cls("nested state transaction is not allowed")


class EntityNotFoundError(StorageError):
    @classmethod
    def run(cls, entity_id: int) -> "EntityNotFoundError":
        return cls(f"run not found: {entity_id}")

    @classmethod
    def source(cls, entity_id: int) -> "EntityNotFoundError":
        return cls(f"source not found: {entity_id}")

    @classmethod
    def source_check(cls, entity_id: int) -> "EntityNotFoundError":
        return cls(f"source check not found: {entity_id}")

    @classmethod
    def exploration_arm(cls, entity_id: int) -> "EntityNotFoundError":
        return cls(f"exploration arm not found: {entity_id}")

    @classmethod
    def exploration_trial(cls, entity_id: int) -> "EntityNotFoundError":
        return cls(f"exploration trial not found: {entity_id}")


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=30, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 30000")
    return connection


@contextmanager
def immediate_transaction(connection: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    if connection.in_transaction:
        raise TransactionError.nested()
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield connection
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    else:
        connection.execute("COMMIT")


def _enum_values(enum_type: type[Enum]) -> tuple[str, ...]:
    return tuple(str(member.value) for member in enum_type)


def _check_in(column: str, enum_type: type[Enum]) -> str:
    values = ", ".join(f"'{value}'" for value in _enum_values(enum_type))
    return f"CHECK ({column} IN ({values}))"


def _nullable_check_in(column: str, enum_type: type[Enum]) -> str:
    values = ", ".join(f"'{value}'" for value in _enum_values(enum_type))
    return f"CHECK ({column} IS NULL OR {column} IN ({values}))"


def initialize_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        f"""
        CREATE TABLE IF NOT EXISTS runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            state TEXT NOT NULL {_check_in("state", RunState)},
            trigger_kind TEXT NOT NULL {_check_in("trigger_kind", TriggerKind)},
            created_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT,
            deadline_at TEXT NOT NULL,
            failure_code TEXT {_nullable_check_in("failure_code", FailureCode)},
            input_tokens INTEGER NOT NULL,
            output_tokens INTEGER NOT NULL,
            cost_usd REAL NOT NULL,
            error_detail TEXT
        );

        CREATE UNIQUE INDEX IF NOT EXISTS runs_single_active_idx
        ON runs((1)) WHERE state IN ('{RunState.QUEUED.value}', '{RunState.RUNNING.value}');

        CREATE TABLE IF NOT EXISTS sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            key TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL {_check_in("kind", SourceKind)},
            state TEXT NOT NULL {_check_in("state", SourceState)},
            name TEXT NOT NULL,
            url TEXT NOT NULL,
            official INTEGER NOT NULL CHECK (official IN (0, 1)),
            created_at TEXT NOT NULL,
            retired_at TEXT
        );

        CREATE TABLE IF NOT EXISTS source_checks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL REFERENCES runs(id),
            source_id INTEGER NOT NULL REFERENCES sources(id),
            state TEXT NOT NULL {_check_in("state", SourceCheckState)},
            created_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT,
            failure_code TEXT {_nullable_check_in("failure_code", FailureCode)},
            http_status INTEGER,
            retry_count INTEGER NOT NULL,
            evidence_id INTEGER REFERENCES evidence(id),
            UNIQUE (run_id, source_id)
        );

        CREATE TABLE IF NOT EXISTS evidence (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_check_id INTEGER REFERENCES source_checks(id),
            source_id INTEGER REFERENCES sources(id),
            kind TEXT NOT NULL {_check_in("kind", EvidenceKind)},
            url TEXT NOT NULL,
            fetched_at TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            content_text TEXT NOT NULL,
            quote TEXT,
            created_at TEXT NOT NULL,
            UNIQUE (url, content_hash)
        );

        CREATE TABLE IF NOT EXISTS offers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            offer_key TEXT NOT NULL UNIQUE,
            provider TEXT NOT NULL,
            model_id TEXT NOT NULL,
            product_name TEXT NOT NULL,
            offer_type TEXT NOT NULL {_check_in("offer_type", OfferType)},
            endpoint TEXT,
            first_seen_run_id INTEGER NOT NULL REFERENCES runs(id),
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS offer_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            offer_id INTEGER NOT NULL REFERENCES offers(id),
            run_id INTEGER NOT NULL REFERENCES runs(id),
            evidence_id INTEGER REFERENCES evidence(id),
            change_status TEXT NOT NULL {_check_in("change_status", ChangeStatus)},
            payload_json TEXT NOT NULL,
            checked_at TEXT NOT NULL,
            input_price_usd_per_million REAL,
            output_price_usd_per_million REAL,
            source_price_unit TEXT,
            source_input_price REAL,
            source_output_price REAL,
            UNIQUE (offer_id, run_id, evidence_id)
        );

        CREATE TABLE IF NOT EXISTS limit_observations (
            id INTEGER PRIMARY KEY,
            offer_id INTEGER NOT NULL REFERENCES offers(id),
            metric TEXT NOT NULL,
            value REAL,
            value_text TEXT,
            unit TEXT,
            window TEXT,
            scope TEXT,
            plan TEXT,
            model_id TEXT,
            endpoint TEXT,
            limit_kind TEXT NOT NULL,
            confidence TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'active',
            source_url TEXT,
            source_type TEXT,
            excerpt TEXT NOT NULL DEFAULT '',
            evidence_id INTEGER REFERENCES evidence(id),
            verification_run_id INTEGER NOT NULL REFERENCES runs(id),
            checked_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS assertions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL REFERENCES runs(id),
            evidence_id INTEGER NOT NULL REFERENCES evidence(id),
            source_check_id INTEGER REFERENCES source_checks(id),
            offer_id INTEGER REFERENCES offers(id),
            state TEXT NOT NULL {_check_in("state", AssertionState)},
            provider TEXT NOT NULL,
            product TEXT NOT NULL,
            offer_type TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            quote TEXT NOT NULL,
            verdict TEXT,
            created_at TEXT NOT NULL,
            verified_at TEXT
        );

        CREATE TABLE IF NOT EXISTS changes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            offer_id INTEGER NOT NULL REFERENCES offers(id),
            run_id INTEGER NOT NULL REFERENCES runs(id),
            change_status TEXT NOT NULL {_check_in("change_status", ChangeStatus)},
            summary TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS exploration_arms (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            arm_key TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL {_check_in("kind", ExplorationArmKind)},
            origin TEXT NOT NULL {_check_in("origin", ExplorationArmOrigin)},
            state TEXT NOT NULL {_check_in("state", ExplorationArmState)},
            value TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            retired_at TEXT
        );

        CREATE TABLE IF NOT EXISTS exploration_trials (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL REFERENCES runs(id),
            arm_id INTEGER NOT NULL REFERENCES exploration_arms(id),
            state TEXT NOT NULL {_check_in("state", ExplorationTrialState)},
            created_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT,
            failure_code TEXT {_nullable_check_in("failure_code", FailureCode)},
            cost_usd REAL NOT NULL,
            leads_count INTEGER NOT NULL,
            verified_count INTEGER NOT NULL,
            UNIQUE (run_id, arm_id)
        );

        CREATE TABLE IF NOT EXISTS evidence_links (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            evidence_id INTEGER NOT NULL REFERENCES evidence(id),
            url TEXT NOT NULL,
            anchor TEXT NOT NULL,
            link_kind TEXT NOT NULL {_check_in("link_kind", EvidenceLinkKind)},
            created_at TEXT NOT NULL,
            UNIQUE (evidence_id, url)
        );

        CREATE INDEX IF NOT EXISTS exploration_trials_arm_idx
        ON exploration_trials(arm_id, state);
        CREATE INDEX IF NOT EXISTS evidence_links_kind_idx
        ON evidence_links(link_kind, url);
        """
    )
