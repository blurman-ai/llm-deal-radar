"""task-0016: ошибка LLM не равна успешному извлечению — повтор на том же хэше."""

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from llm_deal_radar.domain import TriggerKind
from llm_deal_radar.pipeline.pages import extraction_done_for_hash
from llm_deal_radar.pipeline.run_state import create_run
from llm_deal_radar.storage.db import connect, initialize_schema

AT = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


def fresh() -> sqlite3.Connection:
    import os
    import tempfile

    handle, name = tempfile.mkstemp(suffix=".db")
    os.close(handle)
    os.unlink(name)
    conn = connect(Path(name))
    initialize_schema(conn)
    return conn


def seed_check(conn: sqlite3.Connection, state: str, content_hash: str) -> None:
    run_id = create_run(conn, TriggerKind.MANUAL, AT, timedelta(seconds=100))
    conn.execute(
        "INSERT INTO sources (key, kind, name, url, official, state, created_at)"
        " VALUES ('s1', 'catalog', 'n', 'https://x', 1, 'active', 't')"
    )
    source_id = conn.execute("SELECT id FROM sources").fetchone()["id"]
    conn.execute(
        "INSERT INTO evidence (source_id, kind, url, fetched_at, content_hash, content_text,"
        " created_at) VALUES (?, 'documentation', 'https://x', 't', ?, 'x', 't')",
        (source_id, content_hash),
    )
    evidence_id = conn.execute("SELECT MAX(id) i FROM evidence").fetchone()["i"]
    conn.execute(
        "INSERT INTO source_checks (run_id, source_id, state, created_at, evidence_id, retry_count)"
        " VALUES (?, ?, ?, 't', ?, 0)",
        (run_id, source_id, state, evidence_id),
    )
    conn.commit()


def test_failed_extraction_not_counted_as_done() -> None:
    conn = fresh()
    seed_check(conn, "failed", "hash-A")
    assert not extraction_done_for_hash(conn, 1, "hash-A"), "ошибка — не успех, повторять"
    conn.close()


def test_ok_extraction_counts_as_done() -> None:
    conn = fresh()
    seed_check(conn, "ok", "hash-A")
    assert extraction_done_for_hash(conn, 1, "hash-A"), "успех — пропуск законен"
    conn.close()


def test_ok_for_other_hash_not_done() -> None:
    conn = fresh()
    seed_check(conn, "ok", "hash-A")
    assert not extraction_done_for_hash(conn, 1, "hash-B"), "новая версия контента — извлекать"
    conn.close()
