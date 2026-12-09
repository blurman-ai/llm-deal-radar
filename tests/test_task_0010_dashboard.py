"""Приёмка task-0010: дашборд отдаёт каталог, фильтры, баннер, кнопку."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from llm_deal_radar.config import Settings
from llm_deal_radar.domain import TriggerKind
from llm_deal_radar.pipeline.run_state import create_run
from llm_deal_radar.storage.db import connect, initialize_schema
from llm_deal_radar.web.app import create_app

AT = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)

INSERT_EVIDENCE = (
    "INSERT INTO evidence (kind, url, fetched_at, content_hash, content_text,"
    " quote, created_at) VALUES ('documentation', 'https://devin.ai/pricing',"
    " '2026-12-05', 'h', 't', 'free until', '2026-12-05')"
)
INSERT_OFFER = (
    "INSERT INTO offers (offer_key, provider, model_id, product_name, offer_type,"
    " endpoint, first_seen_run_id, created_at) VALUES"
    " ('llm:Devin:SWE-2.1:free_preview', 'Devin', 'SWE-2.1', 'SWE-2.1', 'free_preview',"
    " NULL, ?, '2026-12-05')"
)
INSERT_SNAPSHOT = (
    "INSERT INTO offer_snapshots (offer_id, run_id, evidence_id, change_status,"
    " payload_json, checked_at, input_price_usd_per_million, output_price_usd_per_million)"
    " VALUES (?, ?, ?, 'НОВАЯ',"
    ' \'{"unlimited": false, "ends_at": "2026-12-08"}\','
    " '2026-12-05T12:00:00', 0.0, 0.0)"
)


def make_client(tmp: Path):
    db = tmp / "test.db"
    connection = connect(db)
    initialize_schema(connection)
    settings = Settings(database_path=db, schedule_enabled=False)
    return TestClient(create_app(settings)), connection


def test_dashboard_renders_empty(tmp_path: Path) -> None:
    client, connection = make_client(tmp_path)
    response = client.get("/")
    assert response.status_code == 200
    assert "llm-deal-radar" in response.text
    assert "nothing here yet" in response.text
    connection.close()


def test_dashboard_shows_failure_banner(tmp_path: Path) -> None:
    client, connection = make_client(tmp_path)
    run_id = create_run(connection, TriggerKind.MANUAL, AT, timedelta(seconds=100))
    finished = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    connection.execute(
        "UPDATE runs SET state = 'failed', failure_code = 'budget_exceeded',"
        " finished_at = ? WHERE id = ?",
        (finished, run_id),
    )
    connection.commit()
    response = client.get("/")
    assert response.status_code == 200
    assert "failed" in response.text
    assert "budget_exceeded" in response.text
    assert "technical status" in response.text
    assert f"data as of {finished[5:16].replace('T', ' ')} UTC" in response.text
    assert not any("\u0400" <= char <= "\u04ff" for char in response.text)
    connection.close()


def test_dashboard_lists_offer_with_evidence_link(tmp_path: Path) -> None:
    client, connection = make_client(tmp_path)
    run_id = create_run(connection, TriggerKind.MANUAL, AT, timedelta(seconds=100))
    connection.execute(INSERT_EVIDENCE)
    connection.execute(INSERT_OFFER, (run_id,))
    offer_id = connection.execute("SELECT id FROM offers").fetchone()["id"]
    evidence_id = connection.execute("SELECT id FROM evidence").fetchone()["id"]
    connection.execute(INSERT_SNAPSHOT, (offer_id, run_id, evidence_id))
    connection.execute("UPDATE runs SET state = 'succeeded' WHERE id = ?", (run_id,))
    connection.commit()
    response = client.get("/")
    assert response.status_code == 200
    assert "SWE-2.1" in response.text
    assert "https://devin.ai/pricing" in response.text
    assert "2026-12-08" in response.text
    assert "new" in response.text
    connection.close()


def test_no_secrets_in_html(tmp_path: Path) -> None:
    client, connection = make_client(tmp_path)
    response = client.get("/")
    assert "sk-" not in response.text
    connection.close()
