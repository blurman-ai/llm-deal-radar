"""Прогон: этапы, бюджет, единственный писатель состояния прогона.

Внешним вызовам здесь ставится состояние сбоя и выход из него
(`.agents/rules/16-clean-contour.md`).
"""

from llm_deal_radar.pipeline.run_state import (
    active_run,
    create_run,
    fail_overdue,
    read_run,
    transition_run,
)
from llm_deal_radar.pipeline.runner import Limits, StageInput, run_once

__all__ = [
    "Limits",
    "StageInput",
    "active_run",
    "create_run",
    "fail_overdue",
    "read_run",
    "run_once",
    "transition_run",
]
