"""Точка входа uvicorn: `uvicorn llm_deal_radar.main:app`."""

from llm_deal_radar.config import Settings
from llm_deal_radar.web.app import create_app

app = create_app(Settings())
