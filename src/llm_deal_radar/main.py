"""Точка входа для сервера: `uv run uvicorn llm_deal_radar.main:app`.

Настройки читаются при импорте: без ключа DeepSeek сервис не стартует и говорит,
какой переменной не хватает.
"""

from llm_deal_radar.web.app import create_app

app = create_app()
