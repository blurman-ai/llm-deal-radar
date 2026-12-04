"""Логи: секрет в запись не попадает, незаявленное событие не пишется."""

from __future__ import annotations

import pytest
from pydantic import SecretStr

from llm_deal_radar.observability import EVENTS, UndeclaredEvent, configure, emit


def test_secret_is_masked(capsys: pytest.CaptureFixture[str]) -> None:
    configure("debug")
    emit("app_started", api_key=SecretStr("sk-do-not-print"))
    written = capsys.readouterr().out
    assert "app_started" in written
    assert "sk-do-not-print" not in written
    assert '"***"' in written


def test_long_value_is_shortened(capsys: pytest.CaptureFixture[str]) -> None:
    configure("debug")
    emit("app_started", path="a" * 500)
    written = capsys.readouterr().out
    assert "a" * 500 not in written
    assert "…" in written


def test_undeclared_event_is_refused() -> None:
    assert "app_started" in EVENTS
    with pytest.raises(UndeclaredEvent):
        emit("something_happened")
