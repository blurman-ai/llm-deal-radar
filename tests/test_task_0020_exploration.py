"""Приёмка task-0020: планировщик, снежный ком, урожайность и бюджет."""

import hashlib
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from llm_deal_radar.domain import (
    EvidenceLinkKind,
    ExplorationArmKind,
    ExplorationArmOrigin,
    ExplorationArmState,
    ExplorationTrialState,
    OfferType,
    TriggerKind,
)
from llm_deal_radar.domain.exploration import (
    ArmMeasurement,
    bandit_score,
    extract_html_links,
    extract_markdown_links,
    rank_arm_keys,
)
from llm_deal_radar.extraction.deepseek import ExtractionResult, Usage
from llm_deal_radar.extraction.offers import ExtractedOffer
from llm_deal_radar.extraction.planner import build_planner_prompt, parse_planner_answer
from llm_deal_radar.pipeline.discovery import build_query_candidates, run_discovery_stage
from llm_deal_radar.pipeline.exploration_report import (
    exploration_yield_rows,
    render_yield_table,
)
from llm_deal_radar.pipeline.exploration_state import (
    ExplorationArmDefinition,
    ExplorationArmTransitionData,
    ExplorationTrialTransitionData,
    create_exploration_trial,
    ensure_exploration_arm,
    fail_open_exploration_trials,
    transition_exploration_arm,
    transition_exploration_trial,
)
from llm_deal_radar.pipeline.pages import RunBudget
from llm_deal_radar.pipeline.run_state import InvalidTransitionError, create_run
from llm_deal_radar.sources.deepseek_fetch import FetchedPage, hash_text
from llm_deal_radar.sources.deepseek_search import SearchResult
from llm_deal_radar.sources.http import FetchedContent
from llm_deal_radar.storage.db import connect, initialize_schema

AT = datetime(2026, 12, 5, tzinfo=UTC)
PAGE_TEXT = "NewVendor unlimited free until December 20, 2026 for coding users"
QUOTE = "NewVendor unlimited free until December 20, 2026"
PLANNER_URL = "https://newvendor.example/pricing"
SNOWBALL_URL = "https://promising.example/pricing"
PROMPTLESS_HASH = hashlib.sha256(PAGE_TEXT.encode()).hexdigest()


def fresh_db(tmp_path: Path) -> sqlite3.Connection:
    connection = connect(tmp_path / "radar.db")
    initialize_schema(connection)
    return connection


def make_offer() -> ExtractedOffer:
    return ExtractedOffer(
        provider="NewVendor",
        product="Coder",
        models=("nv-coder",),
        offer_type=OfferType.FREE_PREVIEW,
        input_price_usd_per_million=None,
        output_price_usd_per_million=None,
        subscription_price_usd_per_month=None,
        credits_usd=None,
        discount_percent=None,
        unlimited=True,
        fair_use=False,
        card_required=None,
        ends_at="2026-12-20",
        conditions=None,
        quote=QUOTE,
    )


class FakeExtractor:
    def extract(self, url: str, text: str, today: str) -> ExtractionResult:
        offers = (make_offer(),) if "newvendor.example" in url else ()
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


class FakePlanner:
    def __init__(self) -> None:
        self.calls = 0

    def plan(
        self,
        *,
        families: tuple[str, ...],
        lead_hosts: tuple[str, ...],
        measured_summary: str,
        today: str,
    ):
        from llm_deal_radar.extraction.planner import PlannerResult

        self.calls += 1
        return PlannerResult(
            queries=(
                "new coding agent unlimited included tokens december 2026",
                "LLM API startup credits promo 2026",
                "free coding model API no card 2026",
                "coding agent price cut unlimited plan",
                "open source coding credits LLM API",
                "new AI coding subscription deal",
            ),
            urls=(),
            usage=Usage(
                input_tokens=100,
                output_tokens=100,
                cache_hit_tokens=0,
                cache_miss_tokens=100,
                cost_usd=0.001,
            ),
            model="deepseek-flash",
        )


def fetch_page_factory(
    calls: list[str], *, with_snowball_link: bool = False
) -> Callable[[str, str | None, object], FetchedPage]:
    def fake_fetch_page(url: str, api_key: str | None, fetcher: object) -> FetchedPage:
        calls.append(url)
        links = ()
        if with_snowball_link and "github.com/codertesla" in url:
            from llm_deal_radar.domain.exploration import OutgoingLink

            links = (
                OutgoingLink(
                    url=SNOWBALL_URL,
                    anchor="pricing",
                    kind=EvidenceLinkKind.PRICING,
                ),
            )
        return FetchedPage(
            url=url,
            text=PAGE_TEXT,
            content_hash=hash_text(PAGE_TEXT),
            via="direct",
            cost_usd=0.0,
            http_status=200,
            outgoing_links=links,
        )

    return fake_fetch_page


def search_result(url: str = PLANNER_URL) -> SearchResult:
    return SearchResult(
        url=url,
        title="NewVendor unlimited free pricing",
        snippet="unlimited free promo",
        engine="deepseek",
        published="",
        rerank_score=2.0,
        fetchable=True,
    )


def run_stage(
    connection: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
    *,
    budget_usd: float = 1.0,
    max_queries: int = 6,
    max_pages: int = 2,
    planner: object | None = None,
    search_fn: Callable[[str, str, int], list[SearchResult]] | None = None,
    fetch_calls: list[str] | None = None,
    with_snowball_link: bool = False,
) -> object:
    import llm_deal_radar.pipeline.discovery as discovery_module

    calls = fetch_calls if fetch_calls is not None else []
    monkeypatch.setattr(
        discovery_module,
        "fetch_page",
        fetch_page_factory(calls, with_snowball_link=with_snowball_link),
    )
    run_id = create_run(connection, TriggerKind.MANUAL, AT, timedelta(seconds=1800))
    summary = run_discovery_stage(
        connection,
        run_id,
        AT,
        today="2026-12-05",
        extractor=FakeExtractor(),
        api_key="sk-test",
        fetcher=FakeFetcher(),
        budget=RunBudget(limit_usd=budget_usd),
        max_queries=max_queries,
        max_pages=max_pages,
        search_fn=search_fn or (lambda query, api_key, limit: []),
        with_feeds=False,
        planner=planner,  # type: ignore[arg-type]
    )
    connection.execute("UPDATE runs SET state = 'succeeded' WHERE id = ?", (run_id,))
    return summary


def test_link_extraction_and_classification() -> None:
    markdown = "[Pricing](/pricing) and https://example.com/blog/release-notes"
    links = extract_markdown_links(markdown, "https://vendor.example/docs")
    by_kind = {link.kind for link in links}
    assert EvidenceLinkKind.PRICING in by_kind
    assert EvidenceLinkKind.BLOG in by_kind

    html = '<a href="/promo/credits">free credits</a>'
    html_links = extract_html_links(html, "https://vendor.example/")
    assert html_links[0].kind is EvidenceLinkKind.PROMO


def test_planner_prompt_carries_current_date_and_families() -> None:
    prompt = build_planner_prompt(
        families=("DeepSeek", "GLM"),
        lead_hosts=("undercut.deals",),
        measured_summary="no measurements yet",
        today="2026-12-05",
    )
    assert "2026-12-05" in prompt
    assert "DeepSeek" in prompt
    assert "undercut.deals" in prompt


def test_planner_answer_parse_keeps_queries_and_valid_urls() -> None:
    queries, urls = parse_planner_answer(
        '{"queries": [" free   coding credits "], "sources": ["https://x.test/pricing", "notaurl"]}'
    )
    assert queries == ("free coding credits",)
    assert urls == ("https://x.test/pricing",)


def test_arm_transitions_cover_declared_table(tmp_path: Path) -> None:
    connection = fresh_db(tmp_path)
    definition = ExplorationArmDefinition(
        key="query:test",
        kind=ExplorationArmKind.SEARCH_QUERY,
        origin=ExplorationArmOrigin.MANUAL_GRID,
        value="test",
    )

    measured = ensure_exploration_arm(connection, definition, AT)
    transition_exploration_arm(
        connection, measured, ExplorationArmState.PROBING, ExplorationArmTransitionData(at=AT)
    )
    transition_exploration_arm(
        connection, measured, ExplorationArmState.MEASURED, ExplorationArmTransitionData(at=AT)
    )
    transition_exploration_arm(
        connection, measured, ExplorationArmState.PROBING, ExplorationArmTransitionData(at=AT)
    )
    transition_exploration_arm(
        connection, measured, ExplorationArmState.MEASURED, ExplorationArmTransitionData(at=AT)
    )
    transition_exploration_arm(
        connection, measured, ExplorationArmState.RETIRED, ExplorationArmTransitionData(at=AT)
    )

    failed = ensure_exploration_arm(
        connection,
        ExplorationArmDefinition(
            key="query:failed",
            kind=ExplorationArmKind.SEARCH_QUERY,
            origin=ExplorationArmOrigin.MANUAL_GRID,
            value="failed",
        ),
        AT,
    )
    transition_exploration_arm(
        connection, failed, ExplorationArmState.PROBING, ExplorationArmTransitionData(at=AT)
    )
    transition_exploration_arm(
        connection, failed, ExplorationArmState.FAILED, ExplorationArmTransitionData(at=AT)
    )
    transition_exploration_arm(
        connection, failed, ExplorationArmState.PROBING, ExplorationArmTransitionData(at=AT)
    )
    transition_exploration_arm(
        connection, failed, ExplorationArmState.FAILED, ExplorationArmTransitionData(at=AT)
    )
    transition_exploration_arm(
        connection, failed, ExplorationArmState.RETIRED, ExplorationArmTransitionData(at=AT)
    )

    retired = ensure_exploration_arm(
        connection,
        ExplorationArmDefinition(
            key="query:retired",
            kind=ExplorationArmKind.SEARCH_QUERY,
            origin=ExplorationArmOrigin.MANUAL_GRID,
            value="retired",
        ),
        AT,
    )
    transition_exploration_arm(
        connection, retired, ExplorationArmState.RETIRED, ExplorationArmTransitionData(at=AT)
    )
    with pytest.raises(InvalidTransitionError):
        transition_exploration_arm(
            connection, retired, ExplorationArmState.PROBING, ExplorationArmTransitionData(at=AT)
        )


def trial_arm(connection: sqlite3.Connection, key: str) -> int:
    return ensure_exploration_arm(
        connection,
        ExplorationArmDefinition(
            key=key,
            kind=ExplorationArmKind.SEARCH_QUERY,
            origin=ExplorationArmOrigin.MANUAL_GRID,
            value=key,
        ),
        AT,
    )


def test_trial_transitions_cover_declared_table(tmp_path: Path) -> None:
    connection = fresh_db(tmp_path)
    run_id = create_run(connection, TriggerKind.MANUAL, AT, timedelta(seconds=1800))
    arm_id = trial_arm(connection, "query:trial-succeeded")

    succeeded = create_exploration_trial(connection, run_id, arm_id, AT)
    transition_exploration_trial(
        connection,
        succeeded,
        ExplorationTrialState.RUNNING,
        ExplorationTrialTransitionData(at=AT),
    )
    transition_exploration_trial(
        connection,
        succeeded,
        ExplorationTrialState.SUCCEEDED,
        ExplorationTrialTransitionData(at=AT, cost_usd=0.001, leads_count=1, verified_count=1),
    )

    arm_id = trial_arm(connection, "query:trial-failed")
    failed = create_exploration_trial(connection, run_id, arm_id, AT)
    transition_exploration_trial(
        connection, failed, ExplorationTrialState.RUNNING, ExplorationTrialTransitionData(at=AT)
    )
    from llm_deal_radar.domain import FailureCode

    transition_exploration_trial(
        connection,
        failed,
        ExplorationTrialState.FAILED,
        ExplorationTrialTransitionData(at=AT, failure_code=FailureCode.SEARCH_NETWORK),
    )

    arm_id = trial_arm(connection, "query:trial-queued-failed")
    queued_failed = create_exploration_trial(connection, run_id, arm_id, AT)
    transition_exploration_trial(
        connection,
        queued_failed,
        ExplorationTrialState.FAILED,
        ExplorationTrialTransitionData(at=AT, failure_code=FailureCode.INTERNAL_ERROR),
    )

    arm_id = trial_arm(connection, "query:trial-skipped")
    skipped = create_exploration_trial(connection, run_id, arm_id, AT)
    transition_exploration_trial(
        connection,
        skipped,
        ExplorationTrialState.SKIPPED_BUDGET,
        ExplorationTrialTransitionData(at=AT, failure_code=FailureCode.BUDGET_EXCEEDED),
    )
    with pytest.raises(InvalidTransitionError):
        transition_exploration_trial(
            connection,
            skipped,
            ExplorationTrialState.RUNNING,
            ExplorationTrialTransitionData(at=AT),
        )


def measured_query_arm(
    connection: sqlite3.Connection,
    run_id: int,
    key: str,
    query: str,
    *,
    verified: int,
    cost: float,
) -> None:
    arm_id = ensure_exploration_arm(
        connection,
        ExplorationArmDefinition(
            key=key,
            kind=ExplorationArmKind.SEARCH_QUERY,
            origin=ExplorationArmOrigin.LLM_PLANNER,
            value=query,
        ),
        AT,
    )
    transition_exploration_arm(
        connection, arm_id, ExplorationArmState.PROBING, ExplorationArmTransitionData(at=AT)
    )
    transition_exploration_arm(
        connection, arm_id, ExplorationArmState.MEASURED, ExplorationArmTransitionData(at=AT)
    )
    trial_id = create_exploration_trial(connection, run_id, arm_id, AT)
    transition_exploration_trial(
        connection, trial_id, ExplorationTrialState.RUNNING, ExplorationTrialTransitionData(at=AT)
    )
    transition_exploration_trial(
        connection,
        trial_id,
        ExplorationTrialState.SUCCEEDED,
        ExplorationTrialTransitionData(
            at=AT, cost_usd=cost, leads_count=1, verified_count=verified
        ),
    )


def test_bandit_returns_historical_fertile_arm_to_candidate_pool(tmp_path: Path) -> None:
    connection = fresh_db(tmp_path)
    run_id = create_run(connection, TriggerKind.MANUAL, AT, timedelta(seconds=1800))
    measured_query_arm(
        connection,
        run_id,
        "query:historical-fertile",
        "historical fertile coding credits",
        verified=2,
        cost=0.001,
    )
    measured_query_arm(
        connection,
        run_id,
        "query:historical-sterile",
        "historical sterile coding credits",
        verified=0,
        cost=0.001,
    )
    candidates = build_query_candidates(connection, AT, 5, ())
    assert candidates[0].query == "historical fertile coding credits"
    sterile_positions = [
        index for index, item in enumerate(candidates)
        if item.query == "historical sterile coding credits"
    ]
    assert sterile_positions == [] or sterile_positions[0] > 0


def test_open_trial_is_closed_with_failure_instead_of_hanging(tmp_path: Path) -> None:
    connection = fresh_db(tmp_path)
    run_id = create_run(connection, TriggerKind.MANUAL, AT, timedelta(seconds=1800))
    arm_id = trial_arm(connection, "query:hanging")
    trial_id = create_exploration_trial(connection, run_id, arm_id, AT)
    transition_exploration_trial(
        connection, trial_id, ExplorationTrialState.RUNNING, ExplorationTrialTransitionData(at=AT)
    )
    transition_exploration_arm(
        connection, arm_id, ExplorationArmState.PROBING, ExplorationArmTransitionData(at=AT)
    )
    from llm_deal_radar.domain import FailureCode

    closed = fail_open_exploration_trials(connection, run_id, AT, FailureCode.INTERNAL_ERROR)
    row = connection.execute(
        "SELECT state, failure_code FROM exploration_trials WHERE id = ?", (trial_id,)
    ).fetchone()
    arm_row = connection.execute(
        "SELECT state FROM exploration_arms WHERE id = ?", (arm_id,)
    ).fetchone()
    assert closed == 1
    assert row["state"] == "failed" and row["failure_code"] == "internal_error"
    assert arm_row["state"] == "failed"


def test_bandit_prefers_measured_yield_and_keeps_new_before_sterile() -> None:
    fertile = ArmMeasurement(trials=2, leads=4, verified=2, cost_usd=0.01)
    sterile = ArmMeasurement(trials=2, leads=4, verified=0, cost_usd=0.01)
    new = ArmMeasurement(trials=0, leads=0, verified=0, cost_usd=0.0)
    total = 4
    assert bandit_score(fertile, total) > bandit_score(new, total)
    assert bandit_score(new, total) > bandit_score(sterile, total)
    ranked = rank_arm_keys({"sterile": sterile, "new": new, "fertile": fertile})
    assert ranked[0] == "fertile"


def planner_search(query: str, api_key: str, limit: int) -> list[SearchResult]:
    if "unlimited included tokens" in query:
        return [search_result()]
    return []


def test_planner_candidate_produces_verified_offer_and_yield_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = fresh_db(tmp_path)
    planner = FakePlanner()
    run_stage(
        connection,
        monkeypatch,
        planner=planner,
        search_fn=planner_search,
        max_queries=6,
        max_pages=2,
    )
    assert planner.calls == 1
    row = connection.execute(
        """
        SELECT a.origin, a.value, t.leads_count, t.verified_count, t.cost_usd
        FROM exploration_trials t
        JOIN exploration_arms a ON a.id = t.arm_id
        WHERE a.kind = 'search_query' AND a.origin = 'llm_planner'
          AND t.verified_count > 0
        """
    ).fetchone()
    assert row is not None, "гипотеза планировщика должна дать verified-находку"
    assert "unlimited included tokens" in row["value"]
    lead_rows = connection.execute(
        "SELECT url FROM sources WHERE key LIKE 'lead:%'"
    ).fetchall()
    assert all("newvendor.example" not in str(lead["url"]) for lead in lead_rows)

    yield_rows = exploration_yield_rows(connection)
    planner_rows = [item for item in yield_rows if item.origin == "llm_planner"]
    assert planner_rows and max(item.verified for item in planner_rows) == 1
    table = render_yield_table(exploration_yield_rows(connection))
    assert "leads" in table and "verified" in table and "new coding agent" in table


def test_snowball_link_enters_queue_and_is_probed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = fresh_db(tmp_path)
    fetch_calls: list[str] = []
    run_stage(
        connection,
        monkeypatch,
        search_fn=lambda query, api_key, limit: [],
        fetch_calls=fetch_calls,
        with_snowball_link=True,
        max_pages=1,
    )
    run_stage(
        connection,
        monkeypatch,
        search_fn=lambda query, api_key, limit: [],
        fetch_calls=fetch_calls,
        with_snowball_link=True,
        max_pages=1,
    )
    arm = connection.execute(
        """
        SELECT id, state FROM exploration_arms
        WHERE origin = 'snowball_link' AND value = ?
        """,
        (SNOWBALL_URL,),
    ).fetchone()
    assert arm is not None, "ссылка с загруженной страницы должна стать page_url-плечом"
    assert SNOWBALL_URL in fetch_calls
    trial = connection.execute(
        "SELECT state FROM exploration_trials WHERE arm_id = ? ORDER BY id DESC",
        (arm["id"],),
    ).fetchone()
    assert trial is not None and trial["state"] == "succeeded"


def test_budget_ceiling_blocks_extra_search_and_fetch_before_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = fresh_db(tmp_path)
    search_calls: list[str] = []
    fetch_calls: list[str] = []

    def counting_search(query: str, api_key: str, limit: int) -> list[SearchResult]:
        search_calls.append(query)
        return []

    run_stage(
        connection,
        monkeypatch,
        budget_usd=0.001,
        max_queries=4,
        max_pages=2,
        search_fn=counting_search,
        fetch_calls=fetch_calls,
    )
    assert len(search_calls) == 1, "второй поиск за 0.00075 не помещается в бюджет 0.001"
    assert fetch_calls == [], "fetch reserve 0.005 не проходит и сетевого вызова нет"
    skipped = connection.execute(
        "SELECT COUNT(*) AS c FROM exploration_trials WHERE state = 'skipped_budget'"
    ).fetchone()["c"]
    assert skipped >= 3
    run_cost = connection.execute("SELECT cost_usd FROM runs").fetchone()["cost_usd"]
    assert run_cost <= 0.001
