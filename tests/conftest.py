"""Общая обвязка тестов: ключ в окружении, иначе настройки не прочитаются."""

from __future__ import annotations

from collections.abc import Iterator

import pytest


@pytest.fixture(autouse=True)
def deepseek_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key-not-a-secret")
    yield
