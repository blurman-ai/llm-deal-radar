import hmac
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, Form, Request, Response
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from llm_deal_radar import __version__
from llm_deal_radar.config import Settings
from llm_deal_radar.domain import OfferType, RunState, TriggerKind
from llm_deal_radar.domain.hot import hot_explanation, rank_hot_deals
from llm_deal_radar.logging import configure_logging
from llm_deal_radar.pipeline.runner import expire_stored_runs, run_once
from llm_deal_radar.pipeline.scheduler import create_scheduler
from llm_deal_radar.storage.db import connect
from llm_deal_radar.web.catalog import catalog_rows, hot_facts_from_rows, last_run_banner
from llm_deal_radar.web.grouping import group_rows, matches
from llm_deal_radar.web.promos import promo_feed

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
STALE_HOURS = 24
MAX_QUERY_CHARS = 80
OFFER_TYPES = tuple(member.value for member in OfferType)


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


def _register_verify(app: FastAPI, settings: Settings) -> None:
    @app.post("/verify/{offer_id}")
    async def verify_offer(offer_id: int, token: str = Form(default="")) -> Response:
        owner = settings.owner_token
        if owner is None or not hmac.compare_digest(token, owner.get_secret_value()):
            return PlainTextResponse("forbidden", status_code=403)

        def worker() -> None:
            from datetime import timedelta

            from llm_deal_radar.pipeline.run_state import (
                RunTransitionData,
                create_run,
                transition_run,
            )
            from llm_deal_radar.pipeline.verification import run_verification_stage
            from llm_deal_radar.storage.db import connect as connect_db

            key = settings.deepseek_api_key
            if key is None:
                return
            connection = connect_db(settings.database_path)
            try:
                now = datetime.now(UTC)
                run_id = create_run(connection, TriggerKind.MANUAL, now, timedelta(minutes=10))
                transition_run(connection, run_id, RunState.RUNNING, RunTransitionData(at=now))
                connection.commit()
                summary = run_verification_stage(
                    connection,
                    run_id=run_id,
                    at=now,
                    today=now.date().isoformat(),
                    api_key=key.get_secret_value(),
                    budget=None,
                    only_offer_id=offer_id,
                )
                final = RunState.PARTIAL if summary.failed_targets else RunState.SUCCEEDED
                transition_run(connection, run_id, final, RunTransitionData(at=datetime.now(UTC)))
                connection.commit()
            except Exception:  # noqa: BLE001 — фоновая перепроверка не роняет сервис
                connection.rollback()
            finally:
                connection.close()

        threading.Thread(target=worker, daemon=True).start()
        return RedirectResponse(url=".", status_code=303)


def create_app(settings: Settings) -> FastAPI:
    app = FastAPI(title="llm-deal-radar", lifespan=_lifespan)
    app.state.settings = settings

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(status="ok", service="llm-deal-radar", version=__version__)

    app.state.refresh_lock = threading.Lock()
    app.state.refresh_running = False

    @app.get("/", response_class=HTMLResponse)
    async def dashboard(
        request: Request, type: str = "", cost: str = "", view: str = "", q: str = ""
    ) -> HTMLResponse:
        now = datetime.now(UTC)
        connection = connect(settings.database_path)
        try:
            rows = catalog_rows(connection, now)
            banner = last_run_banner(connection, now)
        finally:
            connection.close()
        query = " ".join(q.split())[:MAX_QUERY_CHARS]
        deals_only = not type and not cost and not view
        alive = [
            row for row in rows if not row.is_dead and not row.is_unchecked and not row.is_stale
        ]
        ended_rows = [row for row in rows if row.is_dead][:20]
        filtered = [
            row
            for row in alive
            if (not type or row.offer_type == type)
            and (not cost or row.group_key == cost)
            and (view != "new" or row.is_new)
            and not (deals_only and row.offer_type == "paid_api" and row.group_key == "paid")
            and (not query or matches(row, query))
        ]
        groups = {"unlimited": 0, "free": 0, "paid": 0}
        for row in alive:
            groups[row.group_key] = groups.get(row.group_key, 0) + 1
        rank = {"unlimited": 0, "free": 1, "paid": 2}
        filtered = sorted(
            filtered,
            key=lambda row: (
                rank.get(row.group_key, 3),
                -(row.quality or 0),
                row.provider,
            ),
        )
        data_fresh = (
            banner is not None and banner.age_hours is not None and banner.age_hours < STALE_HOURS
        )
        hot_ranking = rank_hot_deals(hot_facts_from_rows(alive), now.date())
        searched = [row for row in alive if not query or matches(row, query)]
        return TEMPLATES.TemplateResponse(
            request,
            "dashboard.html",
            {
                "hot_deals": hot_ranking.deals,
                "promos": promo_feed(searched, now.date()),
                "hot_explain": hot_explanation,
                "ended_rows": ended_rows,
                "agents_groups": group_rows([row for row in filtered if row.section == "agents"]),
                "api_groups": group_rows([row for row in filtered if row.section == "api"]),
                "shown": len(filtered),
                "q": query,
                "banner": banner,
                "total": len(alive),
                "new_count": sum(1 for row in alive if row.is_new),
                "groups": groups,
                "conflicts": sum(1 for row in rows if row.conflict),
                "types": OFFER_TYPES,
                "type": type,
                "cost": cost,
                "view": view,
                "refresh_running": app.state.refresh_running,
                "show_refresh": not data_fresh,
            },
        )

    @app.post("/refresh")
    async def refresh(token: str = Form(default="")) -> Response:
        owner = settings.owner_token
        if owner is None or not hmac.compare_digest(token, owner.get_secret_value()):
            return PlainTextResponse("forbidden", status_code=403)
        if app.state.refresh_lock.acquire(blocking=False):

            def worker() -> None:
                app.state.refresh_running = True
                try:
                    run_once(settings, TriggerKind.MANUAL)
                finally:
                    app.state.refresh_running = False
                    app.state.refresh_lock.release()

            threading.Thread(target=worker, daemon=True).start()
        return RedirectResponse(url=".", status_code=303)

    _register_verify(app, settings)

    return app
