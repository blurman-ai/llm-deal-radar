"""Запуск прогона из командной строки: руками и по расписанию (cron, systemd).

Расписание — внешнее: `systemd`-таймер зовёт эту же команду с
`--trigger schedule`. Планировщик внутри процесса появится, когда будет что
планировать (task-0011), — движок раньше надобности не заводим.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from datetime import UTC, datetime

from llm_deal_radar.config import load_settings
from llm_deal_radar.domain.failures import RunRefused
from llm_deal_radar.domain.states import TRIGGERS, Trigger
from llm_deal_radar.observability import configure, emit
from llm_deal_radar.pipeline import run_state
from llm_deal_radar.pipeline.runner import Limits, run_once
from llm_deal_radar.storage.db import connect, migrate

DEFAULT_BUDGET_USD = 0.50
DEFAULT_TIMEOUT_MIN = 30


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="llm_deal_radar.pipeline")
    parser.add_argument("--trigger", choices=TRIGGERS, default=Trigger.MANUAL.value)
    parser.add_argument("--budget-usd", type=float, default=DEFAULT_BUDGET_USD)
    parser.add_argument("--timeout-min", type=int, default=DEFAULT_TIMEOUT_MIN)
    parser.add_argument(
        "--fail-overdue",
        action="store_true",
        help="сначала закрыть прогоны, у которых прошёл срок",
    )
    arguments = parser.parse_args(argv)

    settings = load_settings()
    configure(settings.log_level)
    connection = connect(settings.database_path)
    migrate(connection)
    now = datetime.now(UTC)

    if arguments.fail_overdue:
        for run in run_state.fail_overdue(connection, now=now):
            emit("run_failed", level="warning", run_id=run.id, reason="timeout")

    limits = Limits(budget_usd=arguments.budget_usd, timeout_sec=arguments.timeout_min * 60)
    try:
        run = run_once(
            connection, trigger=Trigger(arguments.trigger), now=now, limits=limits
        )
    except RunRefused as refusal:
        emit("run_refused", level="warning", code=refusal.code)
        return 2
    emit(
        "run_finished",
        run_id=run.id,
        state=run.state.value,
        duration_sec=run.duration_sec,
        cost_usd=run.cost_usd,
    )
    connection.close()
    return 0 if run.state.value in ("succeeded", "partial") else 1


if __name__ == "__main__":
    raise SystemExit(main())
