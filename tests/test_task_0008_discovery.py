"""Приёмка task-0008: сетка, снежный ком, кандидаты, дедупликация по хэшу."""

import sqlite3
from datetime import UTC, datetime, timedelta

from llm_deal_radar.domain import OfferType, TriggerKind
from llm_deal_radar.domain.discovery import build_grid, norm_url, score_candidate
from llm_deal_radar.domain.states import SourceState
from llm_deal_radar.extraction.deepseek import ExtractionResult, Usage
from llm_deal_radar.extraction.offers import ExtractedOffer
from llm_deal_radar.pipeline.discovery import run_discovery_stage, snowball_terms
from llm_deal_radar.pipeline.pages import RunBudget
from llm_deal_radar.pipeline.run_state import create_run
from llm_deal_radar.sources.deepseek_search import SearchResult
from llm_deal_radar.sources.http import FetchedContent
from llm_deal_radar.storage.db import connect, initialize_schema

AT = datetime(2026, 12, 5, tzinfo=UTC)
PAGE_TEXT = "SWE-2.1 free until December 8, 2026 for all users"
QUOTE = "SWE-2.1 free until December 8, 2026"


def offer() -> ExtractedOffer:
    return ExtractedOffer(
        provider="Devin",
        product="SWE-2.1",
        models=("SWE-2.1",),
        offer_type=OfferType.FREE_PREVIEW,
        input_price_usd_per_million=None,
        output_price_usd_per_million=None,
        subscription_price_usd_per_month=None,
        credits_usd=None,
        discount_percent=None,
        unlimited=False,
        fair_use=False,
        card_required=None,
        ends_at="2026-12-08",
        conditions=None,
        quote=QUOTE,
    )


class FakeExtractor:
    def extract(self, url: str, text: str, today: str) -> ExtractionResult:
        offers = (offer(),) if "devin.ai" in url else ()
        return ExtractionResult(
            offers=offers,
            dropped_items=0,
            usage=Usage(
                input_tokens=10,
                output_tokens=10,
                cache_hit_tokens=0,
                cache_miss_tokens=10,
                cost_usd=0.001,
            ),
            truncated=False,
            model="deepseek-flash",
        )


class FakeFetcher:
    def fetch(self, url: str) -> FetchedContent:
        return FetchedContent(text=PAGE_TEXT, http_status=200, attempts=1)


def fake_fetch_page(url: str, api_key: str | None, fetcher: object):
    import hashlib

    from llm_deal_radar.sources.deepseek_fetch import FetchedPage

    return FetchedPage(
        url=url,
        text=PAGE_TEXT,
        content_hash=hashlib.sha256(PAGE_TEXT.encode()).hexdigest(),
        http_status=200,
        cost_usd=0.0,
        via="direct",
        outgoing_links=(),
    )


def fake_search(query: str, api_key: str, limit: int) -> list[SearchResult]:
    return [
        SearchResult(
            url="https://devin.ai/pricing?utm_source=x",
            title="Devin pricing free unlimited",
            snippet="free promo",
            engine="deepseek",
            published="",
            rerank_score=2.0,
            fetchable=True,
        )
    ]


def fresh_db() -> sqlite3.Connection:
    import tempfile
    from pathlib import Path

    handle, name = tempfile.mkstemp(suffix=".sqlite3")
    import os

    os.close(handle)
    os.unlink(name)
    connection = connect(Path(name))
    initialize_schema(connection)
    return connection


def run_stage(connection: sqlite3.Connection) -> object:
    import llm_deal_radar.pipeline.discovery as discovery_module

    discovery_module.fetch_page = fake_fetch_page
    run_id = create_run(connection, TriggerKind.MANUAL, AT, timedelta(seconds=1800))
    summary = run_discovery_stage(
        connection,
        run_id,
        AT,
        today="2026-12-05",
        extractor=FakeExtractor(),
        api_key="sk-test",
        fetcher=FakeFetcher(),
        budget=RunBudget(limit_usd=1.0),
        max_queries=10,
        max_pages=5,
        search_fn=fake_search,
        with_feeds=False,
    )
    connection.execute("UPDATE runs SET state = 'succeeded' WHERE id = ?", (run_id,))
    connection.commit()
    return summary


def test_verified_offer_lands_and_domain_becomes_candidate() -> None:
    connection = fresh_db()
    summary = run_stage(connection)
    assert summary.verified_offers == 1
    rows = connection.execute("SELECT offer_key FROM offers WHERE model_id = 'SWE-2.1'").fetchall()
    assert rows, "предложение SWE-2.1 должно попасть в каталог"
    source = connection.execute(
        "SELECT state FROM sources WHERE key = 'candidate:devin.ai'"
    ).fetchone()
    assert source is not None and source["state"] == SourceState.CANDIDATE.value


def test_second_run_skips_extraction_for_same_hash() -> None:
    connection = fresh_db()
    run_stage(connection)
    tokens_before = connection.execute("SELECT COUNT(*) c FROM assertions").fetchone()["c"]
    summary = run_stage(connection)
    tokens_after = connection.execute("SELECT COUNT(*) c FROM assertions").fetchone()["c"]
    assert summary.skipped_seen >= 1
    assert tokens_after == tokens_before, "повторный прогон не должен звать модель"


def test_snowball_terms_feed_next_grid() -> None:
    connection = fresh_db()
    run_stage(connection)
    terms = snowball_terms(connection)
    assert "SWE-2.1" in terms
    grid = build_grid(400, terms)
    queries = [q for q, _src in grid]
    assert any("SWE-2.1" in q for q in queries)


def test_norm_url_strips_utm() -> None:
    assert norm_url("https://x.com/a?utm_source=y&b=1") == "https://x.com/a?b=1"


def test_score_candidate_rewards_offer_words() -> None:
    high = score_candidate("https://devin.ai/p", "free unlimited pricing", "", 2.0)
    low = score_candidate("https://random-blog.example/p", "some news", "", None)
    assert high > low


def test_aggregator_leads_are_registered_and_checked() -> None:
    connection = fresh_db()
    run_stage(connection)
    rows = connection.execute(
        "SELECT key, kind, state, official FROM sources WHERE key LIKE 'lead:%' ORDER BY key"
    ).fetchall()
    assert len(rows) == 10
    assert {row["kind"] for row in rows} == {"feed"}
    assert {row["state"] for row in rows} == {"active"}
    assert {row["official"] for row in rows} == {0}
    checks = connection.execute(
        """
        SELECT sc.state FROM source_checks sc
        JOIN sources s ON s.id = sc.source_id
        WHERE s.key LIKE 'lead:%'
        """
    ).fetchall()
    assert checks and {row["state"] for row in checks} == {"ok"}
