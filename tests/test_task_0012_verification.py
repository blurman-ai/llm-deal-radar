"""Ядро верификации: цитаты проверяются кодом, источник определяет достоверность."""

import os
import sqlite3
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from llm_deal_radar.domain import TriggerKind
from llm_deal_radar.pipeline.run_state import create_run
from llm_deal_radar.pipeline.verification import (
    VerificationTarget,
    parse_limits_answer,
    verify_target_with_pages,
)
from llm_deal_radar.storage.db import connect, initialize_schema

AT = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
TARGET = VerificationTarget(
    offer_id=1, provider="Prov", model_id="glm-4.7", product_name="Free", offer_type="free_api"
)
TEXT = "Free tier includes 20 requests per day for all users. Reset at midnight UTC."
GOOD = (
    '{"limits": [{"metric": "rpd", "value": 20, "value_text": "20 requests per day",'
    ' "unit": "requests", "window": "day", "scope": "account", "limit_kind": "declared",'
    ' "quote": "20 requests per day for all users"}]}'
)


def fresh() -> sqlite3.Connection:
    handle, name = tempfile.mkstemp(suffix=".db")
    os.close(handle)
    os.unlink(name)
    conn = connect(Path(name))
    initialize_schema(conn)
    create_run(conn, TriggerKind.MANUAL, AT, timedelta(seconds=100))
    conn.execute(
        "INSERT INTO offers (id, offer_key, provider, model_id, product_name, offer_type,"
        " first_seen_run_id, created_at) VALUES"
        " (1, 'k', 'P', 'glm-4.7', 'Free', 'free_api', 1, 't')"
    )
    return conn


def test_verified_limit_written_official() -> None:
    conn = fresh()
    written = verify_target_with_pages(
        conn,
        TARGET,
        [("https://docs.prov.com/limits", TEXT)],
        {"https://docs.prov.com/limits": GOOD},
        1,
        AT,
    )
    assert written == 1
    row = conn.execute("SELECT * FROM limit_observations").fetchone()
    assert row["value"] == 20 and row["confidence"] == "official"
    conn.close()


def test_unverified_quote_dropped() -> None:
    conn = fresh()
    bad = GOOD.replace("20 requests per day for all users", "999 tokens per lifetime surely", 1)
    written = verify_target_with_pages(
        conn, TARGET, [("https://docs.prov.com/x", TEXT)], {"https://docs.prov.com/x": bad}, 1, AT
    )
    assert written == 0, "цитата не из текста — наблюдение не рождается"
    conn.close()


def test_reddit_source_becomes_reported() -> None:
    conn = fresh()
    url = "https://www.reddit.com/r/LocalLLaMA/comments/abc/free_tier"
    written = verify_target_with_pages(conn, TARGET, [(url, TEXT)], {url: GOOD}, 1, AT)
    assert written == 1
    row = conn.execute("SELECT confidence, limit_kind FROM limit_observations").fetchone()
    assert row["confidence"] == "reported" and row["limit_kind"] == "observed"
    conn.close()


def test_garbage_json_yields_nothing() -> None:
    assert parse_limits_answer("not json at all") == []
    assert parse_limits_answer('{"limits": [{"no_quote": 1}]}') == []


def test_compact_limits_marks_confidence() -> None:
    from llm_deal_radar.web.catalog import compact_limits

    rows = [
        {"metric": "rpd", "value": "20", "value_text": "20/day", "confidence": "reported"},
        {"metric": "rpm", "value": "60", "value_text": "", "confidence": "official"},
    ]
    cell = compact_limits(rows)
    assert "rpd 20/day†" in cell, "пользовательское наблюдение с отметкой"
    assert "rpm 60" in cell and "rpm 60†" not in cell, "официальное без отметки"
    assert compact_limits([]) == ""


def test_aggregator_source_not_official() -> None:
    from llm_deal_radar.pipeline.verification import provider_domain_matches

    assert not provider_domain_matches("https://freellm.net/models/x", "Cerebras")
    assert not provider_domain_matches("https://www.ayautomate.com/free-models/x", "NVIDIA")
    assert provider_domain_matches("https://cerebras.ai/pricing", "Cerebras")
    assert provider_domain_matches("https://build.nvidia.com/docs", "NVIDIA")


def test_off_subject_page_rejected() -> None:
    from llm_deal_radar.pipeline.verification import subject_present

    target = VerificationTarget(
        offer_id=1,
        provider="Cerebras",
        model_id="gemma-4-31b",
        product_name="Free",
        offer_type="free_api",
    )
    assert not subject_present("SambaNova rate limits for totally other models", target)
    assert subject_present("The gemma-4-31b model has limits", target)
    assert subject_present("Cerebras inference tier documentation", target)


def test_subscription_offers_are_verification_targets() -> None:
    from llm_deal_radar.pipeline.verification import select_verification_targets

    conn = fresh()
    conn.execute(
        "INSERT INTO offers (offer_key, provider, model_id, product_name, offer_type,"
        " first_seen_run_id, created_at) VALUES"
        " ('k2', 'Devin', 'swe', 'Devin', 'subscription', 1, 't')"
    )
    conn.commit()
    keys = {(t.provider, t.offer_type) for t in select_verification_targets(conn, 10)}
    assert ("Devin", "subscription") in keys, "подписки — тоже цели верификации лимитов"
    conn.close()


def test_targets_prioritize_unlimited_offers() -> None:
    from llm_deal_radar.pipeline.verification import select_verification_targets

    conn = fresh()
    conn.execute(
        "INSERT INTO offers (offer_key, provider, model_id, product_name, offer_type,"
        " first_seen_run_id, created_at) VALUES"
        " ('k-lim', 'LimCo', 'm1', 'Limited', 'free_api', 1, 't'),"
        " ('k-unl', 'UnlCo', 'm2', 'Unlimited', 'free_api', 1, 't')"
    )
    lim_id = conn.execute("SELECT id FROM offers WHERE offer_key='k-lim'").fetchone()["id"]
    unl_id = conn.execute("SELECT id FROM offers WHERE offer_key='k-unl'").fetchone()["id"]
    for offer_id, unl in ((lim_id, 0), (unl_id, 1)):
        conn.execute(
            "INSERT INTO offer_snapshots (offer_id, run_id, change_status, payload_json,"
            " checked_at) VALUES (?, 1, 'БАЗА', ?, 't')",
            (offer_id, f'{{"unlimited": {unl}}}'),
        )
    conn.commit()
    targets = select_verification_targets(conn, 10)
    keys = [t.offer_id for t in targets]
    assert keys.index(unl_id) < keys.index(lim_id), "безлимитные — первые в очереди проверки"
    conn.close()


def test_official_limit_pages_cover_verified_urls() -> None:
    from llm_deal_radar.pipeline.verification import OFFICIAL_LIMIT_PAGES

    assert "google" in OFFICIAL_LIMIT_PAGES
    assert "openrouter" in OFFICIAL_LIMIT_PAGES
    assert all(url.startswith("https://") for url in OFFICIAL_LIMIT_PAGES.values())


def test_foreign_provider_domain_rejected() -> None:
    from llm_deal_radar.pipeline.verification import foreign_provider_domain

    target = VerificationTarget(
        offer_id=1, provider="Google", model_id="gemma-4",
        product_name="Gemma", offer_type="free_api"
    )
    assert foreign_provider_domain(
        "https://developers.cloudflare.com/workers-ai/models/gemma/", target
    ), "cloudflare про gemma — данные Cloudflare, не Google"
    assert not foreign_provider_domain("https://ai.google.dev/gemini-api/docs/rate-limits", target)
    assert not foreign_provider_domain("https://www.reddit.com/r/LocalLLaMA/comments/x", target)


def test_own_provider_domain_accepted() -> None:
    from llm_deal_radar.pipeline.verification import foreign_provider_domain

    target = VerificationTarget(
        offer_id=2, provider="Cloudflare Workers AI", model_id="gemma",
        product_name="", offer_type="free_api"
    )
    assert not foreign_provider_domain("https://developers.cloudflare.com/workers-ai/", target)
