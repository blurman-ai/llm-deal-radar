"""Контур хранения наблюдений лимитов: вытеснение, активность."""

import os
import sqlite3
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from llm_deal_radar.domain import LimitConfidence
from llm_deal_radar.storage.db import connect, initialize_schema
from llm_deal_radar.storage.limits import (
    LimitObservation,
    active_observations,
    insert_limit_observation,
    observations_state_counts,
)

AT = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


def fresh() -> sqlite3.Connection:
    handle, name = tempfile.mkstemp(suffix=".db")
    os.close(handle)
    os.unlink(name)
    conn = connect(Path(name))
    initialize_schema(conn)
    from datetime import timedelta

    from llm_deal_radar.domain import TriggerKind
    from llm_deal_radar.pipeline.run_state import create_run

    create_run(conn, TriggerKind.MANUAL, AT, timedelta(seconds=100))
    conn.execute(
        "INSERT INTO offers (id, offer_key, provider, model_id, product_name, offer_type,"
        " first_seen_run_id, created_at) VALUES (1, 'k', 'P', 'm', 'p', 'free_api', 1, 't')"
    )
    return conn


def make(value: float, confidence: LimitConfidence = LimitConfidence.OFFICIAL) -> LimitObservation:
    return LimitObservation(
        offer_id=1,
        metric="rpd",
        value=value,
        value_text=str(value),
        unit="requests",
        window="day",
        scope="account",
        plan="free",
        model_id="m",
        endpoint=None,
        limit_kind="declared",
        confidence=confidence,
        source_url="https://docs.x",
        source_type="official_doc",
        excerpt="quote",
        evidence_id=None,
        verification_run_id=1,
    )


def test_new_observation_supersedes_same_subject() -> None:
    conn = fresh()
    insert_limit_observation(conn, make(100), AT)
    insert_limit_observation(conn, make(200), AT)
    active = active_observations(conn, 1)
    assert len(active) == 1 and active[0]["value"] == 200
    counts = observations_state_counts(conn)
    assert counts.get("superseded") == 1 and counts.get("active") == 1
    conn.close()


def test_different_confidence_keeps_both() -> None:
    conn = fresh()
    insert_limit_observation(conn, make(100, LimitConfidence.OFFICIAL), AT)
    insert_limit_observation(conn, make(50, LimitConfidence.REPORTED), AT)
    assert len(active_observations(conn, 1)) == 2, "declared и observed живут раздельно"
    conn.close()
