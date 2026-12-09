"""Приёмка task-0021: лимиты официальной страницы провайдера — на его бесплатные предложения."""

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from llm_deal_radar.domain import TriggerKind
from llm_deal_radar.pipeline.pages import BudgetExceededError, RunBudget
from llm_deal_radar.pipeline.provider_limits import (
    PROVIDER_LIMIT_PAGES,
    ProviderLimitsRun,
    ProviderLimitsTools,
    apply_page_limits,
    free_targets,
    pages_due,
    run_provider_limits_stage,
)
from llm_deal_radar.pipeline.run_state import create_run
from llm_deal_radar.storage.db import connect, initialize_schema

AT = datetime(2026, 12, 9, 6, 0, tzinfo=UTC)
GROQ_URL = "https://console.groq.com/docs/rate-limits"
PAGE_TEXT = (
    "Free plan. openai/gpt-oss-120b 30 requests per minute and 1,000 requests per day."
    " Rate limits apply at the organization level, not individual users."
    " Developer tier: 1,000 requests per minute for paying customers."
)
ITEMS = [
    {
        "metric": "rpm",
        "value": 30,
        "value_text": "30",
        "window": "minute",
        "plan": "Free",
        "model_id": "openai/gpt-oss-120b",
        "quote": "openai/gpt-oss-120b 30 requests per minute",
    },
    {
        "metric": "other",
        "value_text": "org level",
        "plan": None,
        "model_id": None,
        "quote": "Rate limits apply at the organization level, not individual users.",
    },
    {
        "metric": "rpm",
        "value": 1000,
        "value_text": "1,000",
        "plan": "Developer tier",
        "model_id": None,
        "quote": "Developer tier: 1,000 requests per minute",
    },
    {
        "metric": "rpd",
        "value": 1000,
        "value_text": "1,000",
        "plan": "free variants (:free) with $10 credits",
        "model_id": None,
        "quote": "openai/gpt-oss-120b 30 requests per minute and 1,000 requests per day.",
    },
    {
        "metric": "rpd",
        "value": 9,
        "value_text": "9",
        "plan": "Free",
        "model_id": None,
        "quote": "this sentence is not on the page at all",
    },
]


def _offer(
    connection: sqlite3.Connection, provider: str, model: str, offer_type: str, run_id: int
) -> int:
    return int(
        connection.execute(
            "INSERT INTO offers (offer_key, provider, model_id, product_name, offer_type,"
            " endpoint, first_seen_run_id, created_at) VALUES (?, ?, ?, ?, ?, NULL, ?, ?)",
            (f"{provider}:{model}:{offer_type}", provider, model, model, offer_type, run_id, "x"),
        ).lastrowid
    )


Db = tuple[sqlite3.Connection, int, dict[str, int]]


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Db]:
    connection = connect(tmp_path / "t.db")
    initialize_schema(connection)
    run_id = create_run(connection, TriggerKind.MANUAL, AT, timedelta(minutes=5))
    ids = {
        "gpt": _offer(connection, "Groq", "openai/gpt-oss-120b", "free_api", run_id),
        "llama": _offer(connection, "Groq", "Llama 3.3 70B", "free_api", run_id),
        "paid": _offer(connection, "Groq", "openai/gpt-oss-20b", "paid_api", run_id),
        "other": _offer(connection, "Cohere", "command-a", "free_api", run_id),
    }
    yield connection, run_id, ids
    connection.close()


def _observed(connection: sqlite3.Connection, offer_id: int) -> set[str]:
    rows = connection.execute(
        "SELECT metric, confidence FROM limit_observations WHERE offer_id = ? AND state = 'active'",
        (offer_id,),
    ).fetchall()
    return {f"{row['metric']}:{row['confidence']}" for row in rows}


def test_model_limit_goes_to_model_provider_limit_to_all_paid_plan_dropped(db: Db) -> None:
    connection, run_id, ids = db
    targets = free_targets(connection, "groq")
    run = ProviderLimitsRun(run_id=run_id, at=AT, max_pages=9)

    written = apply_page_limits(connection, targets, (GROQ_URL, PAGE_TEXT, ITEMS), run)

    assert {t.offer_id for t in targets} == {ids["gpt"], ids["llama"]}
    assert written == 3
    assert _observed(connection, ids["gpt"]) == {"rpm:official", "other:official"}
    assert _observed(connection, ids["llama"]) == {"other:official"}
    assert _observed(connection, ids["paid"]) == set()
    assert _observed(connection, ids["other"]) == set()


def test_stage_skips_fresh_pages_and_survives_failed_page(db: Db) -> None:
    connection, run_id, _ = db

    def fetch(url: str) -> tuple[str, float]:
        if "groq" not in url:
            raise RuntimeError("down")
        return PAGE_TEXT, 0.001

    tools = ProviderLimitsTools(fetch=fetch, extract=lambda url, text, subject: (ITEMS, 0.002))
    run = ProviderLimitsRun(run_id=run_id, at=AT, max_pages=len(PROVIDER_LIMIT_PAGES))

    summary = run_provider_limits_stage(connection, run, tools)

    assert summary.observations == 3
    assert summary.failed_pages == 1  # cohere: offers exist, page down
    assert GROQ_URL not in [page.url for page in pages_due(connection, AT, 9)]


def test_stage_stops_at_run_budget(db: Db) -> None:
    connection, run_id, _ = db
    tools = ProviderLimitsTools(
        fetch=lambda url: (PAGE_TEXT, 0.001), extract=lambda url, text, subject: (ITEMS, 0.002)
    )
    run = ProviderLimitsRun(run_id=run_id, at=AT, max_pages=9, budget=RunBudget(0.005))

    with pytest.raises(BudgetExceededError):
        run_provider_limits_stage(connection, run, tools)
