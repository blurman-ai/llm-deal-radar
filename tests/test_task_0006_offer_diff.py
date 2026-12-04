import json
import sqlite3
from pathlib import Path

from llm_deal_radar.config import Settings
from llm_deal_radar.domain import ChangeStatus, FailureCode, RunState, TriggerKind
from llm_deal_radar.pipeline.runner import run_once
from llm_deal_radar.sources.catalogs.openrouter import parse_openrouter
from llm_deal_radar.sources.catalogs.registry import CatalogCollector
from llm_deal_radar.sources.http import FetchedContent, FetchFailure

URL = "https://catalog.example/models"


def model(model_id: str, prompt: str = "0", completion: str = "0") -> dict[str, object]:
    return {
        "id": model_id,
        "name": model_id,
        "context_length": 1000,
        "pricing": {"prompt": prompt, "completion": completion},
        "supported_parameters": [],
    }


def document(models: list[dict[str, object]]) -> str:
    return json.dumps({"data": models})


def collector() -> CatalogCollector:
    return CatalogCollector(
        key="test-official-catalog",
        name="Test official catalog",
        url=URL,
        official=True,
        parser=parse_openrouter,
    )


class MutableFetcher:
    def __init__(self, text: str) -> None:
        self.text = text
        self.failure: FetchFailure | None = None

    def fetch(self, url: str) -> FetchedContent:
        if self.failure is not None:
            raise self.failure
        if url != URL:
            raise AssertionError("unexpected url")
        return FetchedContent(text=self.text, http_status=200, attempts=1)


def connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def statuses(connection: sqlite3.Connection, run_id: int) -> dict[str, str]:
    rows = connection.execute(
        """
        SELECT offers.model_id, offer_snapshots.change_status
        FROM offer_snapshots JOIN offers ON offers.id = offer_snapshots.offer_id
        WHERE offer_snapshots.run_id = ?
        ORDER BY offers.model_id
        """,
        (run_id,),
    ).fetchall()
    return {str(row["model_id"]): str(row["change_status"]) for row in rows}


def run(settings: Settings, fetcher: MutableFetcher):
    return run_once(
        settings,
        TriggerKind.MANUAL,
        fetcher=fetcher,
        collectors=(collector(),),
        pages=(),
    )


def test_task_0006_first_successful_run_is_base(tmp_path: Path) -> None:
    settings = Settings(database_path=tmp_path / "radar.db", schedule_enabled=False)
    fetcher = MutableFetcher(document([model("one"), model("two")]))

    result = run(settings, fetcher)

    assert result.state is RunState.SUCCEEDED
    connection = connect(settings.database_path)
    assert statuses(connection, result.run_id) == {
        "one": ChangeStatus.BASE.value,
        "two": ChangeStatus.BASE.value,
    }
    connection.close()


def test_task_0006_new_model_is_new_and_existing_is_unchanged(tmp_path: Path) -> None:
    settings = Settings(database_path=tmp_path / "radar.db", schedule_enabled=False)
    fetcher = MutableFetcher(document([model("existing")]))
    first = run(settings, fetcher)
    fetcher.text = document([model("existing"), model("newcomer")])

    second = run(settings, fetcher)

    connection = connect(settings.database_path)
    current = statuses(connection, second.run_id)
    changes = connection.execute(
        "SELECT change_status, summary FROM changes WHERE run_id = ?",
        (second.run_id,),
    ).fetchall()
    connection.close()
    assert first.run_id != second.run_id
    assert current["existing"] == ChangeStatus.UNCHANGED.value
    assert current["newcomer"] == ChangeStatus.NEW.value
    assert [(row["change_status"], row["summary"]) for row in changes] == [
        (ChangeStatus.NEW.value, "offer appeared")
    ]


def test_task_0006_price_decrease_is_changed_and_recorded(tmp_path: Path) -> None:
    settings = Settings(database_path=tmp_path / "radar.db", schedule_enabled=False)
    fetcher = MutableFetcher(document([model("priced", "0.0000002", "0.000001")]))
    run(settings, fetcher)
    fetcher.text = document([model("priced", "0.0000001", "0.0000005")])

    second = run(settings, fetcher)

    connection = connect(settings.database_path)
    assert statuses(connection, second.run_id)["priced"] == ChangeStatus.CHANGED.value
    rows = connection.execute(
        "SELECT change_status, summary FROM changes WHERE run_id = ?",
        (second.run_id,),
    ).fetchall()
    connection.close()
    assert len(rows) == 1
    assert rows[0]["change_status"] == ChangeStatus.CHANGED.value
    assert str(rows[0]["summary"]).startswith("price_decrease:")
    assert "input 0.2 -> 0.1" in str(rows[0]["summary"])
    assert "output 1.0 -> 0.5" in str(rows[0]["summary"])


def test_task_0006_failed_source_leaves_rows_and_marks_unchecked(tmp_path: Path) -> None:
    settings = Settings(database_path=tmp_path / "radar.db", schedule_enabled=False)
    fetcher = MutableFetcher(document([model("surviving")]))
    run(settings, fetcher)
    fetcher.failure = FetchFailure(FailureCode.HTTP_ERROR, 500, "injected 500")

    second = run(settings, fetcher)

    connection = connect(settings.database_path)
    offer_count = connection.execute("SELECT COUNT(*) FROM offers").fetchone()[0]
    current = statuses(connection, second.run_id)
    unavailable_count = connection.execute(
        "SELECT COUNT(*) FROM offer_snapshots WHERE run_id = ? AND change_status = ?",
        (second.run_id, ChangeStatus.UNAVAILABLE.value),
    ).fetchone()[0]
    connection.close()
    assert second.state is RunState.PARTIAL
    assert offer_count == 1
    assert current == {"surviving": ChangeStatus.UNCHECKED.value}
    assert unavailable_count == 0


def test_task_0006_missing_model_in_full_official_response_is_unavailable(tmp_path: Path) -> None:
    settings = Settings(database_path=tmp_path / "radar.db", schedule_enabled=False)
    fetcher = MutableFetcher(document([model("kept"), model("removed")]))
    run(settings, fetcher)
    fetcher.text = document([model("kept")])

    second = run(settings, fetcher)

    connection = connect(settings.database_path)
    current = statuses(connection, second.run_id)
    rows = connection.execute(
        """
        SELECT offers.model_id, changes.change_status, changes.summary
        FROM changes JOIN offers ON offers.id = changes.offer_id
        WHERE changes.run_id = ?
        """,
        (second.run_id,),
    ).fetchall()
    connection.close()
    assert current["kept"] == ChangeStatus.UNCHANGED.value
    assert current["removed"] == ChangeStatus.UNAVAILABLE.value
    assert [(row["model_id"], row["change_status"]) for row in rows] == [
        ("removed", ChangeStatus.UNAVAILABLE.value)
    ]
