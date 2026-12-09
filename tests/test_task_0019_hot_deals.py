"""Приёмка task-0019: горячие предложения, промо-сетка и источники-лиды."""

import json
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from llm_deal_radar.config import Settings
from llm_deal_radar.domain import TriggerKind
from llm_deal_radar.domain.discovery import build_grid
from llm_deal_radar.domain.hot import (
    HotOfferFacts,
    hot_explanation,
    included_value_from_conditions,
    rank_hot_deals,
)
from llm_deal_radar.extraction.offers import parse_extraction_answer
from llm_deal_radar.pipeline.run_state import create_run
from llm_deal_radar.sources.leads import LEAD_SOURCES
from llm_deal_radar.storage.db import connect, initialize_schema
from llm_deal_radar.web.app import create_app


def facts(
    *,
    key: str,
    provider: str,
    product: str,
    offer_type: str,
    model: str | None = None,
    subscription_price: float | None = None,
    quality: float | None = None,
    conditions: str = "",
    ends_at: str | None = None,
    regular_input: float | None = None,
    regular_output: float | None = None,
) -> HotOfferFacts:
    return HotOfferFacts(
        offer_key=key,
        provider=provider,
        model_id=model or product,
        product_name=product,
        offer_type=offer_type,
        subscription_price=subscription_price,
        input_price=None,
        output_price=None,
        included_value_usd_per_month=None,
        regular_input_price_usd_per_million=regular_input,
        regular_output_price_usd_per_million=regular_output,
        access_price_usd_per_month=None,
        quality=quality,
        unlimited=False,
        ends_at=ends_at,
        conditions=conditions,
        quote="quote",
        evidence_url="https://example.com/source",
        evidence_official=True,
    )


def test_included_allowance_is_read_from_conditions() -> None:
    text = "$100/mo DeepSeek V4.1 Flash allowance (5-hour window $20, weekly $50)"
    assert included_value_from_conditions(text) == 100.0
    assert included_value_from_conditions("Go Plus $40/mo (2x limits)") is None


def test_devin_and_opencode_rise_to_hot_top() -> None:
    rows = [
        facts(
            key="plain",
            provider="Example",
            product="Plain subscription",
            offer_type="subscription",
            subscription_price=20.0,
        ),
        facts(
            key="opencode-go",
            provider="OpenCode",
            product="OpenCode Go",
            offer_type="subscription",
            subscription_price=10.0,
            conditions="$100/mo DeepSeek V4.1 Flash allowance (5-hour window $20, weekly $50)",
        ),
        facts(
            key="devin-pro",
            provider="Devin",
            product="Devin",
            offer_type="subscription",
            subscription_price=20.0,
        ),
        facts(
            key="devin-swe21-promo",
            provider="Cognition",
            product="Devin Desktop",
            offer_type="free_preview",
            quality=78.0,
            conditions=(
                "SWE-2.1 is free for self-serve plans in Devin Desktop and Devin CLI "
                "through December 8, 2026; afterward $0.50/1M input and $2.50/1M output"
            ),
            ends_at="2026-12-08",
            regular_input=0.5,
            regular_output=2.5,
        ),
    ]

    ranking = rank_hot_deals(rows, date(2026, 12, 5))
    by_key = {deal.offer_key: deal for deal in ranking.deals}

    assert "opencode-go" in by_key
    assert "devin-swe21-promo" in by_key
    opencode = by_key["opencode-go"]
    devin = by_key["devin-swe21-promo"]
    assert opencode.access_price == 10.0
    assert opencode.monthly_value == 100.0
    assert devin.access_price == 20.0
    assert devin.access_inferred is True
    assert devin.monthly_value == 100.0
    assert ranking.deals[0].offer_key in {"opencode-go", "devin-swe21-promo"}
    assert "plain" not in by_key


def test_unrelated_provider_subscription_is_not_access_price() -> None:
    rows = [
        facts(
            key="minimax-audio-plan",
            provider="MiniMax",
            product="Audio",
            offer_type="subscription",
            subscription_price=5.0,
        ),
        facts(
            key="minimax-code-promo",
            provider="MiniMax",
            product="MiniMax Code",
            offer_type="free_preview",
            conditions="Free for paid plans through December 31, 2026",
            ends_at="2026-12-31",
            regular_input=0.5,
            regular_output=2.5,
        ),
        facts(
            key="minimax-code-plan",
            provider="MiniMax",
            product="MiniMax Code",
            offer_type="subscription",
            subscription_price=11.0,
        ),
    ]

    ranking = rank_hot_deals(rows, date(2026, 12, 5))
    deal = {item.offer_key: item for item in ranking.deals}["minimax-code-promo"]

    assert deal.access_price == 11.0
    assert deal.access_inferred is True


def test_unrelated_provider_subscription_alone_gives_no_access_price() -> None:
    rows = [
        facts(
            key="minimax-audio-plan",
            provider="MiniMax",
            product="Audio",
            offer_type="subscription",
            subscription_price=5.0,
        ),
        facts(
            key="minimax-code-promo",
            provider="MiniMax",
            product="MiniMax Code",
            offer_type="free_preview",
            conditions="Free for paid plans through December 31, 2026",
            ends_at="2026-12-31",
            regular_input=0.5,
            regular_output=2.5,
        ),
    ]

    ranking = rank_hot_deals(rows, date(2026, 12, 5))

    assert "minimax-code-promo" not in {deal.offer_key for deal in ranking.deals}


def test_free_window_uses_nearest_discount_price_not_list_upper_bound() -> None:
    rows = [
        facts(
            key="devin-pro",
            provider="Devin",
            product="Devin",
            offer_type="subscription",
            subscription_price=20.0,
        ),
        facts(
            key="devin-swe21-promo",
            provider="Cognition",
            product="Devin Desktop",
            offer_type="free_preview",
            model="SWE-2.1",
            conditions="SWE-2.1 is free for self-serve plans",
            ends_at="2026-12-08",
            regular_input=2.0,
            regular_output=10.0,
        ),
        facts(
            key="devin-swe21-discount",
            provider="Cognition",
            product="Devin Desktop",
            offer_type="discount",
            model="SWE-2.1",
            ends_at="2027-01-30",
        ),
    ]
    rows[2] = HotOfferFacts(**{**rows[2].__dict__, "input_price": 0.5, "output_price": 2.5})
    ranking = rank_hot_deals(rows, date(2026, 12, 5))
    deal = {item.offer_key: item for item in ranking.deals}["devin-swe21-promo"]
    assert deal.monthly_value == 100.0


def test_expired_promo_is_not_hot() -> None:
    rows = [
        facts(
            key="devin-pro",
            provider="Devin",
            product="Devin",
            offer_type="subscription",
            subscription_price=20.0,
        ),
        facts(
            key="expired",
            provider="Cognition",
            product="Devin Desktop",
            offer_type="free_preview",
            conditions="SWE-2.1 is free for self-serve plans",
            ends_at="2026-12-04",
            regular_input=0.5,
            regular_output=2.5,
        ),
    ]
    ranking = rank_hot_deals(rows, date(2026, 12, 5))
    assert "expired" not in {deal.offer_key for deal in ranking.deals}


def test_hot_explanation_shows_price_volume_quality() -> None:
    rows = [
        facts(
            key="opencode-go",
            provider="OpenCode",
            product="OpenCode Go",
            offer_type="subscription",
            subscription_price=10.0,
            conditions="$100/mo DeepSeek V4.1 Flash allowance",
        )
    ]
    deal = rank_hot_deals(rows, date(2026, 12, 5)).deals[0]
    text = hot_explanation(deal)
    assert "$100/mo" in text
    assert "$10/mo" in text
    assert "quality" in text
    assert "market median" in text


def test_extraction_schema_carries_hot_fields() -> None:
    answer = json.dumps(
        {
            "offers": [
                {
                    "provider": "OpenCode",
                    "product": "OpenCode Go",
                    "models": ["deepseek-v4.1-flash"],
                    "offer_type": "subscription",
                    "subscription_price_usd_per_month": 10,
                    "included_value_usd_per_month": 100,
                    "regular_input_price_usd_per_million": 0.15,
                    "regular_output_price_usd_per_million": 0.6,
                    "access_price_usd_per_month": 10,
                    "quote": "Go: $10/mo flat with a $100/mo allowance",
                }
            ]
        }
    )
    offers, dropped = parse_extraction_answer(answer)
    assert dropped == 0
    assert offers[0].included_value_usd_per_month == 100.0
    assert offers[0].regular_input_price_usd_per_million == 0.15
    assert offers[0].access_price_usd_per_month == 10.0
    payload = offers[0].payload()
    assert payload["included_value_usd_per_month"] == 100.0
    assert payload["regular_output_price_usd_per_million"] == 0.6


def test_promo_grid_has_deals_included_words_and_reddit() -> None:
    grid = build_grid(500)
    queries = [query for query, _source in grid]
    assert any("deal" in query for query in queries)
    assert any("included" in query or "включили" in query for query in queries)
    assert any("credits" in query and "promo" in query for query in queries)
    reddit = [query for query in queries if query.startswith("site:reddit.com")]
    assert reddit, "в сетке должны быть reddit-запросы"
    assert any("coding agent" in query and "promo" in query for query in reddit)


def test_aggregator_leads_registered_as_data() -> None:
    urls = {source.url for source in LEAD_SOURCES}
    assert "https://github.com/codertesla/ai-coding-deals" in urls
    assert "https://undercut.deals/" in urls
    assert "https://tokenthrift.io/" in urls
    assert all(source.official is False for source in LEAD_SOURCES)


def _insert_offer(
    connection: sqlite3.Connection,
    run_id: int,
    evidence_id: int,
    key: str,
    provider: str,
    product: str,
    offer_type: str,
    payload: dict[str, object],
) -> None:
    connection.execute(
        """
        INSERT INTO offers (offer_key, provider, model_id, product_name, offer_type,
                            endpoint, first_seen_run_id, created_at)
        VALUES (?, ?, ?, ?, ?, NULL, ?, '2026-12-05T12:00:00+00:00')
        """,
        (key, provider, product, product, offer_type, run_id),
    )
    offer_id = connection.execute("SELECT id FROM offers WHERE offer_key = ?", (key,)).fetchone()[
        "id"
    ]
    connection.execute(
        """
        INSERT INTO offer_snapshots (offer_id, run_id, evidence_id, change_status,
            payload_json, checked_at, input_price_usd_per_million, output_price_usd_per_million)
        VALUES (?, ?, ?, 'НОВАЯ', ?, '2026-12-05T12:00:00+00:00', 0.0, 0.0)
        """,
        (offer_id, run_id, evidence_id, json.dumps(payload)),
    )


def test_dashboard_shows_hot_right_now_with_explanation(tmp_path: Path) -> None:
    db = tmp_path / "hot.db"
    connection = connect(db)
    initialize_schema(connection)
    at = datetime(2026, 12, 5, 12, tzinfo=UTC)
    run_id = create_run(connection, TriggerKind.MANUAL, at, timedelta(minutes=5))
    connection.execute(
        """
        INSERT INTO sources (key, kind, state, name, url, official, created_at)
        VALUES ('test-official', 'pricing_page', 'active', 'official', 'https://example.com', 1,
                '2026-12-05T12:00:00+00:00')
        """
    )
    source_id = connection.execute("SELECT id FROM sources").fetchone()["id"]
    connection.execute(
        """
        INSERT INTO evidence (source_id, kind, url, fetched_at, content_hash, content_text,
                              quote, created_at)
        VALUES (?, 'documentation', 'https://example.com/pricing', '2026-12-05T12:00:00+00:00',
                'hash', 'text', 'quote', '2026-12-05T12:00:00+00:00')
        """,
        (source_id,),
    )
    evidence_id = connection.execute("SELECT id FROM evidence").fetchone()["id"]
    _insert_offer(
        connection,
        run_id,
        evidence_id,
        "opencode-go-subscription",
        "OpenCode",
        "OpenCode Go",
        "subscription",
        {
            "unlimited": False,
            "subscription_price_usd_per_month": 10,
            "conditions": "$100/mo DeepSeek V4.1 Flash allowance",
        },
    )
    _insert_offer(
        connection,
        run_id,
        evidence_id,
        "devin-pro-subscription",
        "Devin",
        "Devin",
        "subscription",
        {"unlimited": False, "subscription_price_usd_per_month": 20},
    )
    _insert_offer(
        connection,
        run_id,
        evidence_id,
        "devin-swe21-free-preview",
        "Cognition",
        "Devin Desktop",
        "free_preview",
        {
            "unlimited": False,
            "ends_at": (datetime.now(UTC).date() + timedelta(days=3)).isoformat(),
            "conditions": "SWE-2.1 is free for self-serve plans through December 8, 2026",
            "regular_input_price_usd_per_million": 0.5,
            "regular_output_price_usd_per_million": 2.5,
        },
    )
    connection.execute("UPDATE runs SET state = 'succeeded' WHERE id = ?", (run_id,))
    connection.commit()
    connection.close()

    client = TestClient(create_app(Settings(database_path=db, schedule_enabled=False)))
    response = client.get("/")

    assert response.status_code == 200
    assert "Hot right now" in response.text
    assert "OpenCode Go" in response.text
    assert "Devin Desktop" in response.text
    assert "$100/mo included" in response.text
    assert "entry $10/mo" in response.text
    assert "100M tokens" in response.text
    assert "cheapest paid plan" in response.text
