"""Общая обвязка тестов: ключ в окружении, иначе настройки не прочитаются."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
import structlog


@pytest.fixture(autouse=True)
def deepseek_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key-not-a-secret")
    yield


@pytest.fixture(autouse=True)
def reset_logging() -> Iterator[None]:
    """Каждый тест — со своим потоком вывода: конфигурация логов не переносится."""
    yield
    structlog.reset_defaults()
