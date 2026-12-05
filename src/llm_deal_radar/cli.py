import argparse
import sys
from collections.abc import Sequence

import structlog

from llm_deal_radar.config import Settings
from llm_deal_radar.domain import TriggerKind
from llm_deal_radar.logging import configure_logging
from llm_deal_radar.pipeline.exploration_report import (
    exploration_yield_rows,
    render_yield_table,
)
from llm_deal_radar.pipeline.runner import run_once
from llm_deal_radar.storage.db import connect


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="llm-deal-radar")
    parser.add_argument("command", choices=("run-once", "yield-report"))
    args = parser.parse_args(argv)
    settings = Settings()
    configure_logging(settings.log_level)
    if args.command == "run-once":
        result = run_once(settings, TriggerKind.MANUAL)
        structlog.get_logger(__name__).info(
            "run_once_finished",
            run_id=result.run_id,
            created=result.created,
            state=result.state.value,
        )
        return 0
    if args.command == "yield-report":
        connection = connect(settings.database_path)
        sys.stdout.write(render_yield_table(exploration_yield_rows(connection)) + "\n")
        connection.close()
        return 0
    raise AssertionError


if __name__ == "__main__":
    raise SystemExit(main())
