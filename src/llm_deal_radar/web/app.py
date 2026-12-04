from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from pydantic import BaseModel

from llm_deal_radar import __version__
from llm_deal_radar.config import Settings
from llm_deal_radar.logging import configure_logging


class HealthResponse(BaseModel):
    status: str
    service: str
    version: str


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = app.state.settings
    configure_logging(settings.log_level)
    yield


def create_app(settings: Settings) -> FastAPI:
    app = FastAPI(title="llm-deal-radar", lifespan=_lifespan)
    app.state.settings = settings

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(status="ok", service="llm-deal-radar", version=__version__)

    return app
