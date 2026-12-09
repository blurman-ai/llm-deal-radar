import json
import sqlite3
from pathlib import Path

import pytest

from llm_deal_radar.config import Settings
from llm_deal_radar.domain import FailureCode, OfferType, RunState, SourceCheckState, TriggerKind
from llm_deal_radar.pipeline.runner import run_once
from llm_deal_radar.sources.catalogs.cheahjs import parse_cheahjs
from llm_deal_radar.sources.catalogs.models_dev import parse_models_dev
from llm_deal_radar.sources.catalogs.nvidia import parse_nvidia
from llm_deal_radar.sources.catalogs.openrouter import parse_openrouter
from llm_deal_radar.sources.catalogs.registry import CATALOG_COLLECTORS
from llm_deal_radar.sources.http import FetchedContent, FetchFailure

FIXTURES = Path(__file__).parent / "fixtures" / "catalogs"
OPENROUTER_ZERO = "0"
OPENROUTER_INPUT = "0.2"
OPENROUTER_OUTPUT = "1"
HUB_FREE_OFFERS = 4  # fixture freellmapihub.json: zero-priced, the trial one has no price


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text()


def test_task_0005_openrouter_fixture_normalizes_per_token_prices() -> None:
    result = parse_openrouter(fixture("openrouter.json"))

    assert result.entries_seen == 2
    assert len(result.offers) == 2
    free = result.offers[0]
    paid = result.offers[1]
    assert free.offer_type is OfferType.FREE_API
    assert str(free.input_price) == OPENROUTER_ZERO
    assert free.source_price_unit == "usd_per_token"
    assert free.normalized_price_unit == "usd_per_million_tokens"
    assert free.tool_calling is True
    assert paid.offer_type is OfferType.PAID_API
    assert str(paid.input_price) == OPENROUTER_INPUT
    assert str(paid.output_price) == OPENROUTER_OUTPUT


def test_task_0005_models_dev_fixture_keeps_per_million_units() -> None:
    result = parse_models_dev(fixture("models_dev.json"))

    assert result.entries_seen == 2
    assert len(result.offers) == 2
    free = result.offers[0]
    assert free.provider == "Acme Cloud"
    assert free.offer_type is OfferType.FREE_API
    assert str(free.input_price) == OPENROUTER_ZERO
    assert free.source_price_unit == "usd_per_million_tokens"
    assert free.context_tokens == 100000
    assert result.offers[1].offer_type is OfferType.PAID_API


def test_task_0005_nvidia_fixture_reads_ids_without_inventing_prices() -> None:
    result = parse_nvidia(fixture("nvidia.json"))

    assert result.entries_seen == 2
    assert len(result.offers) == 2
    assert result.offers[0].model_id == "acme/coder-9b"
    assert result.offers[0].offer_type is None
    assert result.offers[0].input_price is None


def test_task_0005_cheahjs_fixture_reads_markdown_rows() -> None:
    result = parse_cheahjs(fixture("cheahjs.md"))

    assert result.entries_seen == 2
    assert len(result.offers) == 2
    assert result.offers[0].provider == "Acme Cloud"
    assert result.offers[0].model_id == "coder-zero"
    assert result.offers[0].offer_type is OfferType.FREE_API
    assert result.offers[1].offer_type is OfferType.TRIAL_CREDITS


class FixtureFetcher:
    def __init__(self, failures: dict[str, FetchFailure] | None = None) -> None:
        self._failures = failures if failures is not None else {}

    def fetch(self, url: str) -> FetchedContent:
        failure = self._failures.get(url)
        if failure is not None:
            raise failure
        if url == CATALOG_COLLECTORS[0].url:
            text = fixture("openrouter.json")
        elif url == CATALOG_COLLECTORS[1].url:
            text = fixture("models_dev.json")
        elif url == CATALOG_COLLECTORS[2].url:
            text = fixture("nvidia.json")
        elif url == CATALOG_COLLECTORS[3].url:
            text = fixture("cheahjs.md")
        elif url == CATALOG_COLLECTORS[4].url:
            text = fixture("freellmapihub.json")
        else:
            message = f"unexpected url: {url}"
            raise AssertionError(message)
        return FetchedContent(text=text, http_status=200, attempts=1)


def source_check_rows(connection: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    rows = connection.execute(
        """
        SELECT sources.key, source_checks.state, source_checks.failure_code,
               source_checks.http_status, source_checks.evidence_id
        FROM source_checks
        JOIN sources ON sources.id = source_checks.source_id
        """
    ).fetchall()
    return {str(row["key"]): row for row in rows}


def test_task_0005_injected_429_fails_one_source_and_rest_stay_ok(tmp_path: Path) -> None:
    openrouter_url = CATALOG_COLLECTORS[0].url
    failure = FetchFailure(FailureCode.HTTP_429, 429, "injected 429")
    settings = Settings(database_path=tmp_path / "radar.db", schedule_enabled=False)

    result = run_once(
        settings,
        TriggerKind.MANUAL,
        fetcher=FixtureFetcher({openrouter_url: failure}),
        pages=(),
    )

    assert result.state is RunState.PARTIAL
    connection = sqlite3.connect(settings.database_path)
    connection.row_factory = sqlite3.Row
    rows = source_check_rows(connection)
    assert rows["openrouter-models"]["state"] == SourceCheckState.FAILED.value
    assert rows["openrouter-models"]["failure_code"] == FailureCode.HTTP_429.value
    assert rows["openrouter-models"]["http_status"] == 429
    for key in (
        "models-dev-api",
        "nvidia-nim-models",
        "cheahjs-free-llm-api-resources",
        "freellmapihub-providers",
    ):
        assert rows[key]["state"] == SourceCheckState.OK.value
        assert rows[key]["failure_code"] is None
    free_rows = connection.execute(
        """
        SELECT COUNT(*) FROM offer_snapshots
        WHERE input_price_usd_per_million = 0 AND output_price_usd_per_million = 0
        """
    ).fetchone()[0]
    free_offers = connection.execute(
        """
        SELECT COUNT(DISTINCT offer_id) FROM offer_snapshots
        WHERE input_price_usd_per_million = 0 AND output_price_usd_per_million = 0
        """
    ).fetchone()[0]
    evidence_count = connection.execute("SELECT COUNT(*) FROM evidence").fetchone()[0]
    connection.close()
    assert free_rows == 3 + HUB_FREE_OFFERS
    assert free_offers == 2 + HUB_FREE_OFFERS
    assert evidence_count == 4


def test_task_0005_second_identical_catalog_is_unchanged(tmp_path: Path) -> None:
    settings = Settings(database_path=tmp_path / "radar.db", schedule_enabled=False)

    first = run_once(settings, TriggerKind.MANUAL, fetcher=FixtureFetcher(), pages=())
    second = run_once(settings, TriggerKind.MANUAL, fetcher=FixtureFetcher(), pages=())

    assert first.state is RunState.SUCCEEDED
    assert second.state is RunState.SUCCEEDED
    connection = sqlite3.connect(settings.database_path)
    connection.row_factory = sqlite3.Row
    latest = connection.execute(
        """
        SELECT state FROM source_checks
        WHERE run_id = ?
        ORDER BY id
        """,
        (second.run_id,),
    ).fetchall()
    connection.close()
    assert [row["state"] for row in latest] == [SourceCheckState.UNCHANGED.value] * len(
        CATALOG_COLLECTORS
    )


def test_task_0005_empty_catalog_is_parse_failure_not_success(tmp_path: Path) -> None:
    class EmptyFetcher(FixtureFetcher):
        def fetch(self, url: str) -> FetchedContent:
            if url == CATALOG_COLLECTORS[0].url:
                return FetchedContent(text=json.dumps({"data": []}), http_status=200, attempts=1)
            return super().fetch(url)

    settings = Settings(database_path=tmp_path / "radar.db", schedule_enabled=False)
    result = run_once(settings, TriggerKind.MANUAL, fetcher=EmptyFetcher(), pages=())

    assert result.state is RunState.PARTIAL
    connection = sqlite3.connect(settings.database_path)
    connection.row_factory = sqlite3.Row
    row = source_check_rows(connection)["openrouter-models"]
    connection.close()
    assert row["state"] == SourceCheckState.FAILED.value
    assert row["failure_code"] == FailureCode.PARSE_ERROR.value


def test_task_0005_parser_rejects_shape_without_data_list() -> None:
    with pytest.raises(TypeError):
        parse_openrouter(json.dumps({"models": []}))
