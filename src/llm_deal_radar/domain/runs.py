"""Прогон: снимок строки `runs` в том виде, в каком её читает экран.

Состояние здесь — хранимое поле, а не вывод из времени и полей. Даты — aware
UTC; перевод в текст и обратно живёт в `storage`, домен часов не читает.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from llm_deal_radar.domain.failures import FailureCode
from llm_deal_radar.domain.states import TERMINAL_RUN_STATES, RunState, Trigger


@dataclass(frozen=True, slots=True)
class Run:
    """Один цикл исследования. Спека — `specs/runs.md`."""

    id: int
    state: RunState
    trigger: Trigger
    created_at: datetime
    deadline_at: datetime
    budget_usd: float
    started_at: datetime | None
    finished_at: datetime | None
    cost_usd: float
    input_tokens: int
    output_tokens: int
    failure_code: FailureCode | None
    failure_detail: str | None

    def __post_init__(self) -> None:
        if self.state in TERMINAL_RUN_STATES and self.finished_at is None:
            _message = f"прогон {self.id}: конечное состояние {self.state} без времени конца"
            raise ValueError(_message)
        if self.state not in TERMINAL_RUN_STATES and self.finished_at is not None:
            _message = f"прогон {self.id}: время конца у незавершённого прогона"
            raise ValueError(_message)
        if (self.failure_code is not None) != (self.state is RunState.FAILED):
            _message = f"прогон {self.id}: код отказа обязателен ровно у failed"
            raise ValueError(_message)

    @property
    def is_active(self) -> bool:
        """Прогон занимает место: второй в это время не начинается."""
        return self.state in (RunState.QUEUED, RunState.RUNNING)

    @property
    def duration_sec(self) -> float | None:
        """Сколько шёл прогон; у незавершённого — `None`, а не ноль."""
        if self.started_at is None or self.finished_at is None:
            return None
        return (self.finished_at - self.started_at).total_seconds()
