from collections.abc import Callable

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from llm_deal_radar.config import Settings


def create_scheduler(
    settings: Settings,
    run_job: Callable[[], None],
    maintenance_job: Callable[[], None],
) -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone="UTC")
    if settings.schedule_enabled:
        scheduler.add_job(
            run_job,
            CronTrigger(hour=settings.schedule_hour, minute=0, timezone="UTC"),
            id="daily-llm-deal-radar-run",
            replace_existing=True,
        )
    scheduler.add_job(
        maintenance_job,
        IntervalTrigger(minutes=1, timezone="UTC"),
        id="llm-deal-radar-expired-runs",
        replace_existing=True,
    )
    return scheduler
