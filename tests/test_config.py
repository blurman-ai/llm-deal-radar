"""Настройки: без ключа старт останавливается и называет переменную."""

from __future__ import annotations

import pytest
from pydantic import SecretStr

from llm_deal_radar.config import Settings, SettingsError, load_settings


def test_missing_key_names_env_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(SettingsError) as caught:
        load_settings(env_file=None)
    assert "DEEPSEEK_API_KEY" in caught.value.message


def test_key_is_read_and_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-value")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert isinstance(settings.deepseek_api_key, SecretStr)
    assert "sk-value" not in repr(settings)
    assert "sk-value" not in str(settings.deepseek_api_key)


def test_defaults_are_declared_in_one_place(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-value")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert str(settings.database_path) == "var/deal-radar.db"
    assert settings.log_level == "info"
