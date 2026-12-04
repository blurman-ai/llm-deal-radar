import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

from llm_deal_radar.domain import (
    EvidenceKind,
    FailureCode,
    RunState,
    SourceCheckState,
    SourceKind,
    SourceState,
    TriggerKind,
)
from llm_deal_radar.storage.db import StorageError


class RecordReadError(StorageError):
    @classmethod
    def naive_datetime(cls) -> "RecordReadError":
        return cls("datetime must be timezone-aware")

    @classmethod
    def naive_stored_datetime(cls) -> "RecordReadError":
        return cls("stored datetime must be timezone-aware")

    @classmethod
    def required_text(cls, key: str) -> "RecordReadError":
        return cls(f"required text column is missing: {key}")

    @classmethod
    def optional_text(cls, key: str) -> "RecordReadError":
        return cls(f"optional text column has wrong type: {key}")

    @classmethod
    def required_int(cls, key: str) -> "RecordReadError":
        return cls(f"required integer column is missing: {key}")

    @classmethod
    def optional_int(cls, key: str) -> "RecordReadError":
        return cls(f"optional integer column has wrong type: {key}")

    @classmethod
    def required_number(cls, key: str) -> "RecordReadError":
        return cls(f"required numeric column is missing: {key}")


def format_time(value: datetime) -> str:
    if value.tzinfo is None:
        raise RecordReadError.naive_datetime()
    return value.astimezone(UTC).isoformat()


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise RecordReadError.naive_stored_datetime()
    return parsed


def _required_text(row: sqlite3.Row, key: str) -> str:
    value = row[key]
    if not isinstance(value, str):
        raise RecordReadError.required_text(key)
    return value


def _optional_text(row: sqlite3.Row, key: str) -> str | None:
    value = row[key]
    if value is not None and not isinstance(value, str):
        raise RecordReadError.optional_text(key)
    return value


def _required_int(row: sqlite3.Row, key: str) -> int:
    value = row[key]
    if not isinstance(value, int):
        raise RecordReadError.required_int(key)
    return value


def _optional_int(row: sqlite3.Row, key: str) -> int | None:
    value = row[key]
    if value is not None and not isinstance(value, int):
        raise RecordReadError.optional_int(key)
    return value


def _optional_time(row: sqlite3.Row, key: str) -> datetime | None:
    value = _optional_text(row, key)
    return None if value is None else parse_time(value)


def _optional_failure(row: sqlite3.Row) -> FailureCode | None:
    value = _optional_text(row, "failure_code")
    return None if value is None else FailureCode(value)


def _required_float(row: sqlite3.Row, key: str) -> float:
    value = row[key]
    if not isinstance(value, int | float):
        raise RecordReadError.required_number(key)
    return float(value)


@dataclass(frozen=True)
class RunRecord:
    id: int
    state: RunState
    trigger_kind: TriggerKind
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    deadline_at: datetime
    failure_code: FailureCode | None
    input_tokens: int
    output_tokens: int
    cost_usd: float
    error_detail: str | None


def run_from_row(row: sqlite3.Row) -> RunRecord:
    return RunRecord(
        id=_required_int(row, "id"),
        state=RunState(_required_text(row, "state")),
        trigger_kind=TriggerKind(_required_text(row, "trigger_kind")),
        created_at=parse_time(_required_text(row, "created_at")),
        started_at=_optional_time(row, "started_at"),
        finished_at=_optional_time(row, "finished_at"),
        deadline_at=parse_time(_required_text(row, "deadline_at")),
        failure_code=_optional_failure(row),
        input_tokens=_required_int(row, "input_tokens"),
        output_tokens=_required_int(row, "output_tokens"),
        cost_usd=_required_float(row, "cost_usd"),
        error_detail=_optional_text(row, "error_detail"),
    )


@dataclass(frozen=True)
class SourceRecord:
    id: int
    key: str
    kind: SourceKind
    state: SourceState
    name: str
    url: str
    official: bool
    created_at: datetime
    retired_at: datetime | None


def source_from_row(row: sqlite3.Row) -> SourceRecord:
    return SourceRecord(
        id=_required_int(row, "id"),
        key=_required_text(row, "key"),
        kind=SourceKind(_required_text(row, "kind")),
        state=SourceState(_required_text(row, "state")),
        name=_required_text(row, "name"),
        url=_required_text(row, "url"),
        official=bool(_required_int(row, "official")),
        created_at=parse_time(_required_text(row, "created_at")),
        retired_at=_optional_time(row, "retired_at"),
    )


@dataclass(frozen=True)
class SourceCheckRecord:
    id: int
    run_id: int
    source_id: int
    state: SourceCheckState
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    failure_code: FailureCode | None
    http_status: int | None
    retry_count: int
    evidence_id: int | None


def source_check_from_row(row: sqlite3.Row) -> SourceCheckRecord:
    return SourceCheckRecord(
        id=_required_int(row, "id"),
        run_id=_required_int(row, "run_id"),
        source_id=_required_int(row, "source_id"),
        state=SourceCheckState(_required_text(row, "state")),
        created_at=parse_time(_required_text(row, "created_at")),
        started_at=_optional_time(row, "started_at"),
        finished_at=_optional_time(row, "finished_at"),
        failure_code=_optional_failure(row),
        http_status=_optional_int(row, "http_status"),
        retry_count=_required_int(row, "retry_count"),
        evidence_id=_optional_int(row, "evidence_id"),
    )


@dataclass(frozen=True)
class EvidenceRecord:
    id: int
    source_check_id: int | None
    source_id: int | None
    kind: EvidenceKind
    url: str
    fetched_at: datetime
    content_hash: str
    content_text: str
    quote: str | None
    created_at: datetime


def evidence_from_row(row: sqlite3.Row) -> EvidenceRecord:
    return EvidenceRecord(
        id=_required_int(row, "id"),
        source_check_id=_optional_int(row, "source_check_id"),
        source_id=_optional_int(row, "source_id"),
        kind=EvidenceKind(_required_text(row, "kind")),
        url=_required_text(row, "url"),
        fetched_at=parse_time(_required_text(row, "fetched_at")),
        content_hash=_required_text(row, "content_hash"),
        content_text=_required_text(row, "content_text"),
        quote=_optional_text(row, "quote"),
        created_at=parse_time(_required_text(row, "created_at")),
    )
