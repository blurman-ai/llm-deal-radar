"""Смерть предложения: промах извлечения — НЕ ПРОВЕРЕНА, второй — НЕДОСТУПНА."""

import os
import sqlite3
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from llm_deal_radar.domain import ChangeStatus, TriggerKind
from llm_deal_radar.pipeline.disappearance import mark_missing_offers
from llm_deal_radar.pipeline.run_state import create_run
from llm_deal_radar.storage.db import connect, initialize_schema

AT = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)

SQL_SOURCE = (
    "INSERT INTO sources (key, kind, name, url, official, state, created_at)"
    " VALUES ('test-src', 'catalog', 't', 'https://t', 1, 'active', '2026-12-05')"
)
SQL_EVIDENCE = (
    "INSERT INTO evidence (source_id, kind, url, fetched_at, content_hash,"
    " content_text, created_at) VALUES (?, 'documentation', 'https://t/p',"
    " '2026-12-05', ?, 't', '2026-12-05')"
)
SQL_OFFER = (
    "INSERT INTO offers (offer_key, provider, model_id, product_name, offer_type,"
    " endpoint, first_seen_run_id, created_at) VALUES"
    " ('llm:test:gone:free_api', 'Test', 'gone', 'gone', 'free_api', NULL, ?, '2026-12-05')"
)
SQL_ASSERTION = (
    "INSERT INTO assertions (run_id, evidence_id, state, provider, product, offer_type,"
    " payload_json, quote, offer_id, created_at) VALUES"
    " (?, ?, 'verified', 'Test', 'gone', 'free_api', '{}', 'q', ?, '2026-12-05')"
)
SQL_SNAPSHOT = (
    "INSERT INTO offer_snapshots (offer_id, run_id, evidence_id, change_status,"
    " payload_json, checked_at) VALUES (?, ?, ?, 'НОВАЯ', '{}', '2026-12-05')"
)


def fresh() -> sqlite3.Connection:
    handle, name = tempfile.mkstemp(suffix=".db")
    os.close(handle)
    os.unlink(name)
    conn = connect(Path(name))
    initialize_schema(conn)
    return conn


def seed_offer(conn: sqlite3.Connection) -> tuple[int, int]:
    run_id = create_run(conn, TriggerKind.MANUAL, AT, timedelta(seconds=100))
    conn.execute("UPDATE runs SET state = 'succeeded' WHERE id = ?", (run_id,))
    conn.execute(SQL_SOURCE)
    source_id = conn.execute("SELECT id FROM sources WHERE key='test-src'").fetchone()["id"]
    conn.execute(SQL_EVIDENCE, (source_id, "h1"))
    evidence_id = conn.execute("SELECT MAX(id) i FROM evidence").fetchone()["i"]
    conn.execute(SQL_OFFER, (run_id,))
    offer_id = conn.execute("SELECT MAX(id) i FROM offers").fetchone()["i"]
    conn.execute(SQL_ASSERTION, (run_id, evidence_id, offer_id))
    conn.execute(SQL_SNAPSHOT, (offer_id, run_id, evidence_id))
    conn.commit()
    return run_id, source_id


def new_evidence(conn: sqlite3.Connection, source_id: int, tag: str) -> int:
    conn.execute(SQL_EVIDENCE, (source_id, tag))
    return conn.execute("SELECT MAX(id) i FROM evidence").fetchone()["i"]


def latest_status(conn: sqlite3.Connection, offer_key: str) -> str:
    row = conn.execute(
        "SELECT change_status FROM offer_snapshots s JOIN offers o ON o.id = s.offer_id"
        " WHERE o.offer_key = ? ORDER BY s.id DESC LIMIT 1",
        (offer_key,),
    ).fetchone()
    return row["change_status"] if row else "?"


def miss(conn: sqlite3.Connection, run_id: int, source_id: int, tag: str):
    return mark_missing_offers(
        conn, run_id, source_id, new_evidence(conn, source_id, tag), frozenset(), AT
    )


def test_first_miss_unchecked_second_unavailable() -> None:
    conn = fresh()
    run_id, source_id = seed_offer(conn)
    key = "llm:test:gone:free_api"

    first = miss(conn, run_id, source_id, "h2")
    assert first.unchecked == 1 and first.unavailable == 0
    assert latest_status(conn, key) == ChangeStatus.UNCHECKED.value

    second = miss(conn, run_id, source_id, "h3")
    assert second.unavailable == 1
    assert latest_status(conn, key) == ChangeStatus.UNAVAILABLE.value

    third = miss(conn, run_id, source_id, "h4")
    assert third.unavailable == 0 and third.unchecked == 0
    conn.close()


def test_present_offer_not_touched() -> None:
    conn = fresh()
    run_id, source_id = seed_offer(conn)
    key = "llm:test:gone:free_api"
    summary = mark_missing_offers(
        conn, run_id, source_id, new_evidence(conn, source_id, "h5"), frozenset({key}), AT
    )
    assert summary.unchecked == 0 and summary.unavailable == 0
    assert latest_status(conn, key) == "НОВАЯ"
    conn.close()
