"""Состояния сущностей и разрешённые переходы: объявлены один раз.

Перечень и таблица — единственный источник правды. Из них строятся и проверка
перехода в писателе, и `CHECK`-ограничение в SQLite: разойтись молча они не
могут (`.agents/rules/16-clean-contour.md`, принципы 1 и 2).

У каждого перехода назван владелец — модуль, которому этот переход разрешён.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class RunState(StrEnum):
    """Состояние прогона. Спека — `specs/runs.md`."""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"


class CheckState(StrEnum):
    """Состояние проверки источника. Спека — `specs/runs.md`."""

    PENDING = "pending"
    FETCHING = "fetching"
    OK = "ok"
    UNCHANGED = "unchanged"
    FAILED = "failed"


class Trigger(StrEnum):
    """Кто запустил прогон."""

    MANUAL = "manual"
    SCHEDULE = "schedule"


RUN_RUN_STATE_MODULE: Final[str] = "pipeline.run_state"
CHECK_STATE_MODULE: Final[str] = "pipeline.source_check"

# Таблица переходов. Пустое множество — состояние конечное.
RUN_TRANSITIONS: Final[dict[RunState, frozenset[RunState]]] = {
    RunState.QUEUED: frozenset({RunState.RUNNING}),
    RunState.RUNNING: frozenset({RunState.SUCCEEDED, RunState.PARTIAL, RunState.FAILED}),
    RunState.SUCCEEDED: frozenset(),
    RunState.PARTIAL: frozenset(),
    RunState.FAILED: frozenset(),
}

CHECK_TRANSITIONS: Final[dict[CheckState, frozenset[CheckState]]] = {
    CheckState.PENDING: frozenset({CheckState.FETCHING}),
    CheckState.FETCHING: frozenset({CheckState.OK, CheckState.UNCHANGED, CheckState.FAILED}),
    CheckState.OK: frozenset(),
    CheckState.UNCHANGED: frozenset(),
    CheckState.FAILED: frozenset(),
}

# Владелец каждого перехода: одна запись на пару, без умолчаний.
RUN_TRANSITION_OWNER: Final[dict[tuple[RunState, RunState], str]] = {
    (RunState.QUEUED, RunState.RUNNING): RUN_RUN_STATE_MODULE,
    (RunState.RUNNING, RunState.SUCCEEDED): RUN_RUN_STATE_MODULE,
    (RunState.RUNNING, RunState.PARTIAL): RUN_RUN_STATE_MODULE,
    (RunState.RUNNING, RunState.FAILED): RUN_RUN_STATE_MODULE,
}

CHECK_TRANSITION_OWNER: Final[dict[tuple[CheckState, CheckState], str]] = {
    (CheckState.PENDING, CheckState.FETCHING): CHECK_STATE_MODULE,
    (CheckState.FETCHING, CheckState.OK): CHECK_STATE_MODULE,
    (CheckState.FETCHING, CheckState.UNCHANGED): CHECK_STATE_MODULE,
    (CheckState.FETCHING, CheckState.FAILED): CHECK_STATE_MODULE,
}

RUN_STATES: Final[tuple[str, ...]] = tuple(state.value for state in RunState)
CHECK_STATES: Final[tuple[str, ...]] = tuple(state.value for state in CheckState)
TRIGGERS: Final[tuple[str, ...]] = tuple(trigger.value for trigger in Trigger)

# Прогон, который прямо сейчас занимает место: на этих состояниях стоит
# уникальный индекс в SQLite, поэтому блокировка живёт в базе, а не в памяти.
ACTIVE_RUN_STATES: Final[tuple[str, ...]] = (RunState.QUEUED.value, RunState.RUNNING.value)
TERMINAL_RUN_STATES: Final[frozenset[RunState]] = frozenset(
    {RunState.SUCCEEDED, RunState.PARTIAL, RunState.FAILED}
)


class TransitionRefused(ValueError):
    """Перехода нет в таблице: состояние, из которого пробуют, его не разрешает."""

    def __init__(self, owner: str, source: str, target: str, allowed: frozenset[str]) -> None:
        message = (
        f"{owner}: перехода {source} → {target} нет в таблице; "
        f"разрешены {sorted(allowed)}"
    )
        super().__init__(message)
        self.source = source
        self.target = target
        self.allowed = allowed


def run_transition_allowed(source: RunState, target: RunState) -> bool:
    return target in RUN_TRANSITIONS[source]


def check_transition_allowed(source: CheckState, target: CheckState) -> bool:
    return target in CHECK_TRANSITIONS[source]

