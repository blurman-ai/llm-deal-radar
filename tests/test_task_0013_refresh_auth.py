"""task-0013: POST /refresh — платный запуск только с owner-токеном."""

from fastapi.testclient import TestClient

from llm_deal_radar.config import Settings
from llm_deal_radar.web.app import create_app


def client_with_token(token: str | None) -> TestClient:
    settings = Settings()
    if token is not None:
        from pydantic import SecretStr

        settings = Settings(owner_token=SecretStr(token))  # type: ignore[call-arg]
    return TestClient(create_app(settings))


def test_refresh_without_token_forbidden() -> None:
    client = client_with_token("secret-owner-token")
    response = client.post("/refresh", follow_redirects=False)
    assert response.status_code == 403, "без токена платный прогон не стартует"


def test_refresh_with_wrong_token_forbidden() -> None:
    client = client_with_token("secret-owner-token")
    response = client.post("/refresh", data={"token": "wrong"}, follow_redirects=False)
    assert response.status_code == 403


def test_refresh_with_right_token_accepted() -> None:
    client = client_with_token("secret-owner-token")
    response = client.post("/refresh", data={"token": "secret-owner-token"}, follow_redirects=False)
    assert response.status_code in (303, 200)


def test_refresh_closed_without_configured_token() -> None:
    settings = Settings()
    settings.owner_token = None
    client = TestClient(create_app(settings))
    response = client.post("/refresh", data={"token": "any"}, follow_redirects=False)
    assert response.status_code == 403, "без настроенного токена endpoint закрыт всегда"


def test_catalog_open_without_token() -> None:
    client = client_with_token("secret-owner-token")
    response = client.get("/health")
    assert response.status_code == 200, "чтение остаётся публичным"
