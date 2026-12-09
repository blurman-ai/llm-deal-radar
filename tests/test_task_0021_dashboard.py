"""Приёмка task-0021: каталог Hub, поиск, группировка, лимиты сообщества, «new»."""

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from llm_deal_radar.config import Settings
from llm_deal_radar.domain import OfferType, TriggerKind
from llm_deal_radar.domain.naming import model_key, provider_key
from llm_deal_radar.pipeline.run_state import create_run
from llm_deal_radar.sources.catalogs.freellmapihub import parse_freellmapihub
from llm_deal_radar.storage.db import connect, initialize_schema
from llm_deal_radar.web.app import create_app

FIXTURE = Path(__file__).parent / "fixtures" / "catalogs" / "freellmapihub.json"
NOW = datetime.now(UTC).isoformat()


def test_hub_parser_keeps_scoped_limits_and_text_llms_only() -> None:
    result = parse_freellmapihub(FIXTURE.read_text())

    assert result.entries_seen == 5
    by_model = {offer.model_id: offer for offer in result.offers}
    assert set(by_model) == {
        "openai/gpt-oss-120b",
        "whisper-large-v3",
        "gemini-4-hydrogen",
        "free tier",
        "nvidia/nemotron",
    }
    assert by_model["openai/gpt-oss-120b"].extra["limits"] == "30 RPM · 1K RPD · 200K TPD"
    assert by_model["whisper-large-v3"].extra["limits"] == ""
    assert by_model["gemini-4-hydrogen"].extra["limits"] == ""
    assert by_model["free tier"].extra["limits"].startswith("200 requests/hour")
    assert by_model["nvidia/nemotron"].offer_type is OfferType.TRIAL_CREDITS
    assert by_model["nvidia/nemotron"].input_price is None
    assert all(offer.offer_key.endswith(":free-tier") for offer in result.offers)


def test_naming_merges_spellings_of_one_provider_and_model() -> None:
    assert provider_key("Google AI Studio") == provider_key("Google") == "google"
    assert provider_key("Api.Airforce, Groq +2 more") == "apiairforce"
    assert model_key("openai/gpt-oss-120b") == model_key("GPT OSS 120B")
    assert model_key("llama-3.3-70b-versatile") == model_key("Llama 3.3 70B")
    assert model_key("google/gemma-4-31b-it:free") == model_key("Gemma 4 31B")


def _offer(
    connection: sqlite3.Connection, key: str, provider: str, model: str, extra: dict, status: str
) -> None:
    run_id = connection.execute("SELECT MAX(id) FROM runs").fetchone()[0]
    offer_id = connection.execute(
        "INSERT INTO offers (offer_key, provider, model_id, product_name, offer_type,"
        " endpoint, first_seen_run_id, created_at) VALUES (?, ?, ?, ?, 'free_api', NULL, ?, ?)",
        (key, provider, model, model, run_id, NOW),
    ).lastrowid
    payload = json.dumps({"extra": extra})
    connection.execute(
        "INSERT INTO offer_snapshots (offer_id, run_id, evidence_id, change_status,"
        " payload_json, checked_at, input_price_usd_per_million, output_price_usd_per_million)"
        " VALUES (?, ?, NULL, ?, ?, ?, 0, 0)",
        (offer_id, run_id, status, payload, NOW),
    )


def _client(tmp_path: Path) -> TestClient:
    db = tmp_path / "t.db"
    connection = connect(db)
    initialize_schema(connection)
    create_run(connection, TriggerKind.MANUAL, datetime.now(UTC), timedelta(seconds=60))
    _offer(connection, "a", "Groq", "Llama 3.3 70B", {"limits": "1,000 requests/day"}, "БАЗА")
    _offer(connection, "b", "Groq", "llama-3.3-70b-versatile", {}, "НОВАЯ")
    _offer(connection, "c", "Google AI Studio", "gemini-4-hydrogen", {}, "НОВАЯ")
    _offer(connection, "d", "Cloudflare", "@cf/openai/gpt-oss-120b", {}, "БАЗА")
    connection.commit()
    connection.close()
    return TestClient(create_app(Settings(database_path=db, schedule_enabled=False)))


def test_search_groups_duplicates_and_shows_community_limits(tmp_path: Path) -> None:
    client = _client(tmp_path)

    groq = client.get("/", params={"q": "groq"}).text
    assert groq.count('<details class="prov"') == 1
    assert "+1 source" in groq
    assert "community" in groq
    assert "1,000 requests/day" in groq
    assert "gemini-4-hydrogen" not in groq

    gpt = client.get("/", params={"q": "gpt-oss"}).text
    assert "@cf/openai/gpt-oss-120b" in gpt
    assert "Llama 3.3 70B" not in gpt


def test_new_counts_only_first_seen_as_new_and_alive(tmp_path: Path) -> None:
    page = _client(tmp_path).get("/").text

    assert '<b>2</b><span class="dim">new this week' in page
