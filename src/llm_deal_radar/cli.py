import argparse
from collections.abc import Sequence

import structlog

from llm_deal_radar.config import Settings
from llm_deal_radar.domain import TriggerKind
from llm_deal_radar.logging import configure_logging
from llm_deal_radar.pipeline.runner import run_once


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="llm-deal-radar")
    parser.add_argument("command", choices=("run-once",))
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
    raise AssertionError


if __name__ == "__main__":
    raise SystemExit(main())
