"""task-0012: точечная перепроверка лимитов — только с токеном владельца."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient


def client_with_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("LLM_RADAR_OWNER_TOKEN", "secret-token")
    monkeypatch.setenv("LLM_RADAR_DB", str(tmp_path / "t.db"))
    from llm_deal_radar.config import Settings
    from llm_deal_radar.web.app import create_app

    settings = Settings(_env_file=None)
    return TestClient(create_app(settings))


def test_recheck_rejects_without_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = client_with_token(tmp_path, monkeypatch)
    response = client.post("/verify/1", data={"token": ""})
    assert response.status_code == 403
    response2 = client.post("/verify/1", data={"token": "wrong"})
    assert response2.status_code == 403


def test_recheck_accepts_owner_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = client_with_token(tmp_path, monkeypatch)
    response = client.post("/verify/1", data={"token": "secret-token"}, follow_redirects=False)
    assert response.status_code == 303
