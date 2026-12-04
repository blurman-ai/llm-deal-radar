"""Прогон целиком: поставить в очередь, провести этапы, закрыть состоянием.

Этапов пока нет (`STAGES` пуст): источники приходят в task-0005…0007. Прогон от
этого не фиктивный — он проходит состояния, пишет время, стоимость и расход
токенов, и второй прогон в это время не начинается.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from llm_deal_radar.domain.failures import FailureCode, StageFailed
from llm_deal_radar.domain.runs import Run
from llm_deal_radar.domain.states import RunState, Trigger
from llm_deal_radar.observability import emit
from llm_deal_radar.pipeline import run_state


@dataclass(frozen=True, slots=True)
class Limits:
    """Потолки одного прогона (specs/runs.md, инвариант 4)."""

    budget_usd: float = 0.50
    timeout_sec: int = 1800


@dataclass(frozen=True, slots=True)
class StageInput:
    """Что видит этап: соединение, прогон и время начала."""

    connection: sqlite3.Connection
    run: Run
    now: datetime


Stage = Callable[[StageInput], None]

# Этапы прогона из specs/runs.md появятся здесь по одному, вместе со своими
# задачами. Пустой кортеж — не заглушка, а нынешнее устройство: источников нет.
STAGES: tuple[Stage, ...] = ()


def run_once(
    connection: sqlite3.Connection,
    *,
    trigger: Trigger,
    now: datetime,
    limits: Limits,
) -> Run:
    """Провести прогон от очереди до конечного состояния."""
    run = run_state.create_run(
        connection,
        trigger=trigger,
        now=now,
        budget_usd=limits.budget_usd,
        deadline_at=now + timedelta(seconds=limits.timeout_sec),
    )
    run = run_state.transition_run(connection, run.id, RunState.RUNNING, now=now)
    emit("run_started", run_id=run.id, trigger=run.trigger.value, budget_usd=run.budget_usd)

    try:
        for stage in STAGES:
            stage(StageInput(connection=connection, run=run, now=now))
    except StageFailed as failure:
        return run_state.transition_run(
            connection,
            run.id,
            RunState.FAILED,
            now=now,
            failure_code=failure.code,
            failure_detail=failure.detail,
        )
    except sqlite3.Error as error:
        return run_state.transition_run(
            connection,
            run.id,
            RunState.FAILED,
            now=now,
            failure_code=FailureCode.STORAGE,
            failure_detail=f"сбой базы: {type(error).__name__}",
        )
    return run_state.transition_run(connection, run.id, RunState.SUCCEEDED, now=now)
