"""FastAPI: сборка приложения и маршруты экрана.

Маршрутов пока два: `/health` для проверки живости и сама сборка, на которой
держатся следующие задачи. Экран каталога — task-0010.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TypedDict

from fastapi import FastAPI

from llm_deal_radar import __version__
from llm_deal_radar.config import Settings, load_settings
from llm_deal_radar.observability import configure, emit


class Health(TypedDict):
    """/health: сервис отвечает и какой версии."""

    status: str
    version: str


def create_app(settings: Settings | None = None) -> FastAPI:
    """Собрать приложение. Настройки читаются здесь, а не в месте чтения поля."""
    resolved = settings if settings is not None else load_settings()
    configure(resolved.log_level)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        emit("app_started", version=__version__, database_path=str(resolved.database_path))
        yield
        emit("app_stopping")

    app = FastAPI(title="llm-deal-radar", version=__version__, lifespan=lifespan)
    app.state.settings = resolved

    @app.get("/health")
    def health() -> Health:
        emit("health_checked", level="debug")
        return Health(status="ok", version=__version__)

    return app
