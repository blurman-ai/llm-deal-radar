"""task-0014: сбой верификации виден в финальном статусе прогона."""

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from llm_deal_radar.domain import TriggerKind
from llm_deal_radar.pipeline.run_state import request_run
from llm_deal_radar.storage.db import connect, initialize_schema

AT = datetime(2026, 12, 5, 13, 0, tzinfo=UTC)


def fresh(tmp_path: Path) -> sqlite3.Connection:
    conn = connect(tmp_path / "t.db")
    initialize_schema(conn)
    return conn


def seed_target(conn: sqlite3.Connection) -> None:
    run_id = conn.execute("SELECT MIN(id) i FROM runs").fetchone()["i"]
    conn.execute(
        "INSERT INTO offers (offer_key, provider, model_id, product_name, offer_type,"
        " first_seen_run_id, created_at) VALUES"
        " ('k1', 'OpenAI', 'gpt-5.2', 'GPT', 'free_api', ?, 't')",
        (run_id,),
    )
    conn.commit()


def test_verification_failure_makes_run_partial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from llm_deal_radar.pipeline.runner import execute_run

    conn = fresh(tmp_path)
    request0 = request_run(conn, TriggerKind.MANUAL, AT, timedelta(seconds=1800))
    seed_target(conn)

    def broken_search(query: str, api_key: str, limit: int = 10) -> list:
        raise ConnectionError("network down")

    monkeypatch.setattr("llm_deal_radar.sources.deepseek_search.search_deepseek", broken_search)
    state = execute_run(
        conn,
        request0.run_id,
        clock=lambda: AT,
        collectors=(),
        pages=(),
        api_key="sk-fake",
        verification_max_targets=5,
    )
    assert state.value == "partial", f"сбой верификации должен дать partial, не {state.value}"
    conn.close()


def test_clean_verification_keeps_succeeded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from llm_deal_radar.pipeline.runner import execute_run

    conn = fresh(tmp_path)
    monkeypatch.setattr(
        "llm_deal_radar.sources.deepseek_search.search_deepseek",
        lambda q, k, limit=10: [],
    )
    request = request_run(conn, TriggerKind.MANUAL, AT, timedelta(seconds=1800))
    state = execute_run(
        conn,
        request.run_id,
        clock=lambda: AT,
        collectors=(),
        pages=(),
        api_key="sk-fake",
        verification_max_targets=5,
    )
    assert state.value == "succeeded", "нет целей — нет сбоев, прогон чистый"
    conn.close()
