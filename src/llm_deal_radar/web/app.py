from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from pydantic import BaseModel

from llm_deal_radar import __version__
from llm_deal_radar.config import Settings
from llm_deal_radar.domain import TriggerKind
from llm_deal_radar.logging import configure_logging
from llm_deal_radar.pipeline.runner import expire_stored_runs, run_once
from llm_deal_radar.pipeline.scheduler import create_scheduler


class HealthResponse(BaseModel):
    status: str
    service: str
    version: str


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = app.state.settings
    configure_logging(settings.log_level)

    def scheduled_run() -> None:
        run_once(settings, TriggerKind.SCHEDULED)

    def expire_runs() -> None:
        expire_stored_runs(settings)

    scheduler = create_scheduler(settings, scheduled_run, expire_runs)
    scheduler.start()
    yield
    scheduler.shutdown(wait=False)


def create_app(settings: Settings) -> FastAPI:
    app = FastAPI(title="llm-deal-radar", lifespan=_lifespan)
    app.state.settings = settings

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(status="ok", service="llm-deal-radar", version=__version__)

    return app
