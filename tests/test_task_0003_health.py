from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from llm_deal_radar.config import Settings, SettingsError
from llm_deal_radar.web.app import create_app


def test_task_0003_health_reports_service() -> None:
    client = TestClient(create_app(Settings()))

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["service"] == "llm-deal-radar"
    assert response.json()["status"] == "ok"


def test_task_0003_missing_required_setting_fails_with_its_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LLM_RADAR_OWNER_TOKEN", raising=False)
    settings = Settings(_env_file=tmp_path / "no-such.env")  # type: ignore[call-arg]

    try:
        settings.required_owner_token()
    except SettingsError as exc:
        assert "LLM_RADAR_OWNER_TOKEN" in str(exc)
    else:
        raise AssertionError("missing owner token must fail")
