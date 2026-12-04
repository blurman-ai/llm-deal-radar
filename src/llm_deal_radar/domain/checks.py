"""Проверка источника: попытка получить данные одного источника в прогоне."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from llm_deal_radar.domain.failures import FailureCode
from llm_deal_radar.domain.states import CheckState


@dataclass(frozen=True, slots=True)
class SourceCheck:
    """Спека — `specs/runs.md`, раздел «Проверка источника»."""

    id: int
    run_id: int
    source_id: int
    state: CheckState
    attempt: int
    started_at: datetime | None
    finished_at: datetime | None
    failure_code: FailureCode | None
    text_sha256: str | None

    def __post_init__(self) -> None:
        finished = self.state in (CheckState.OK, CheckState.UNCHANGED, CheckState.FAILED)
        if finished and self.finished_at is None:
            _message = f"проверка {self.id}: конечное состояние {self.state} без времени конца"
            raise ValueError(_message)
        if (self.failure_code is not None) != (self.state is CheckState.FAILED):
            _message = f"проверка {self.id}: код отказа обязателен ровно у failed"
            raise ValueError(_message)
