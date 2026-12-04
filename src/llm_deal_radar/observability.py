"""Структурные логи: перечень событий в одном месте, поля — признаки.

Правила — `.agents/rules/12-observability.md`. Имя события вне `EVENTS` не
пишется: по свободной фразе «сколько раз случалось X» не сосчитать. Значения
секретов и длинные строки в запись не попадают — затирание стоит до записи,
а не в сборщике.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import MutableMapping
from typing import Any, Final

import structlog
from pydantic import SecretStr

# Перечень имён. Новое событие — новая строка здесь, а не строка в месте вызова.
EVENTS: Final[frozenset[str]] = frozenset(
    {
        "app_started",
        "app_stopping",
        "health_checked",
        "run_started",
        "run_finished",
        "run_failed",
        "run_refused",
    }
)

MASK: Final[str] = "***"
MAX_FIELD_CHARS: Final[int] = 200


class UndeclaredEvent(ValueError):
    """Событие не объявлено в `EVENTS`: писать его нельзя."""

    def __init__(self, event: str) -> None:
        super().__init__(f"событие не объявлено в EVENTS: {event}")
        self.event = event


def configure(level: str = "info") -> None:
    """Настроить запись один раз при старте."""
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            shape_fields,
            structlog.processors.JSONRenderer(ensure_ascii=False),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(_level(level)),
        logger_factory=structlog.PrintLoggerFactory(sys.stdout),
        # Кэш логгера держал бы прежний поток вывода: после смены конфигурации
        # запись уходит в закрытый файл. Цена отказа — один вызов на событие.
        cache_logger_on_first_use=False,
    )


def _level(level: str) -> int:
    """Уровень из перечня: неизвестный — отказ при старте, а не тихое `info`."""
    known = logging.getLevelNamesMapping()
    name = level.upper()
    if name not in known:
        message = f"LOG_LEVEL: неизвестный уровень {level}; известны {sorted(known)}"
        raise ValueError(message)
    return known[name]


def shape_fields(
    _logger: Any, _name: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    """Свернуть значения до признаков: секрет в маску, строка — до потолка."""
    out: MutableMapping[str, Any] = {}
    for key, value in event_dict.items():
        if isinstance(value, SecretStr):
            out[key] = MASK
        elif isinstance(value, str) and len(value) > MAX_FIELD_CHARS:
            out[key] = value[:MAX_FIELD_CHARS] + "…"
        elif isinstance(value, BaseException):
            out[key] = type(value).__name__
        else:
            out[key] = value
    return out


def emit(event: str, *, level: str = "info", **fields: Any) -> None:
    """Записать событие из перечня. Имя вне перечня — ошибка, а не строка в логе."""
    if event not in EVENTS:
        raise UndeclaredEvent(event)
    logger = structlog.get_logger("deal-radar")
    getattr(logger, level)(event, **fields)
