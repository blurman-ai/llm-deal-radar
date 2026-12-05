from pathlib import Path

from llm_deal_radar.storage.db import connect, initialize_schema

STATE_FIELD_REGISTRY = {
    "runs.state": "declared: RunState and RUN_TRANSITIONS",
    "source_checks.state": "declared: SourceCheckState and SOURCE_CHECK_TRANSITIONS",
    "sources.state": "declared: SourceState and SOURCE_TRANSITIONS",
    "offer_snapshots.change_status": "not lifecycle: immutable snapshot verdict",
    "changes.change_status": "not lifecycle: immutable change event",
    "assertions.state": "declared: AssertionState and ASSERTION_TRANSITIONS",
    "limit_observations.state": "declared: LimitObservationState, transitions in storage/limits.py",
    "exploration_arms.state": "declared: ExplorationArmState and EXPLORATION_ARM_TRANSITIONS",
    "exploration_trials.state": "declared: ExplorationTrialState and EXPLORATION_TRIAL_TRANSITIONS",
}

STATE_WRITE_GUARDS = {
    "UPDATE runs": {"src/llm_deal_radar/pipeline/run_state.py"},
    "INSERT INTO runs": {"src/llm_deal_radar/pipeline/run_state.py"},
    "UPDATE source_checks": {"src/llm_deal_radar/pipeline/source_check.py"},
    "INSERT INTO source_checks": {"src/llm_deal_radar/pipeline/source_check.py"},
    "UPDATE sources": {"src/llm_deal_radar/pipeline/source_registry.py"},
    "INSERT INTO sources": {"src/llm_deal_radar/pipeline/source_registry.py"},
    "UPDATE assertions": {"src/llm_deal_radar/pipeline/assertions.py"},
    "INSERT INTO assertions": {"src/llm_deal_radar/pipeline/assertions.py"},
    "UPDATE limit_observations": {"src/llm_deal_radar/storage/limits.py"},
    "INSERT INTO limit_observations": {"src/llm_deal_radar/storage/limits.py"},
    "UPDATE exploration_arms": {"src/llm_deal_radar/pipeline/exploration_state.py"},
    "INSERT INTO exploration_arms": {"src/llm_deal_radar/pipeline/exploration_state.py"},
    "UPDATE exploration_trials": {"src/llm_deal_radar/pipeline/exploration_state.py"},
    "INSERT INTO exploration_trials": {"src/llm_deal_radar/pipeline/exploration_state.py"},
}


def test_state_fields_are_registered_or_explained(tmp_path: Path) -> None:
    connection = connect(tmp_path / "radar.db")
    initialize_schema(connection)
    tables = connection.execute(
        "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    connection.close()

    found: set[str] = set()
    for table, sql in tables:
        for line in str(sql).splitlines():
            stripped = line.strip()
            column = stripped.split(" ", maxsplit=1)[0] if stripped else ""
            if column in {"state", "status", "stage", "phase", "outcome", "change_status"}:
                found.add(f"{table}.{column}")

    assert found == set(STATE_FIELD_REGISTRY)
    missing_explanations = found - set(STATE_FIELD_REGISTRY)
    assert not missing_explanations


def test_state_sql_writes_have_single_writer_files() -> None:
    violations: list[str] = []
    for path in Path("src").rglob("*.py"):
        normalized = path.as_posix()
        text = path.read_text()
        for sql, allowed_files in STATE_WRITE_GUARDS.items():
            if sql in text and normalized not in allowed_files:
                violations.append(f"{normalized}: {sql}")

    assert violations == []
