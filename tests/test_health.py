"""Здоровье сервиса: `/health` отвечает и называет версию."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from llm_deal_radar import __version__
from llm_deal_radar.config import Settings
from llm_deal_radar.web import create_app


def test_health_returns_ok() -> None:
    client = TestClient(create_app(Settings(_env_file=None)))  # type: ignore[call-arg]
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


def test_startup_writes_event(capsys: pytest.CaptureFixture[str]) -> None:
    client = TestClient(create_app(Settings(_env_file=None)))  # type: ignore[call-arg]
    with client:
        assert "app_started" in capsys.readouterr().out
