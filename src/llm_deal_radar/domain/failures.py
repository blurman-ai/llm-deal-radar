"""Коды отказа: один перечень на весь сервис.

Причина сбоя — код из этого перечня, а не текст сообщения: по коду считают
(«сколько раз было 429»), по тексту — нет (`.agents/rules/16-clean-contour.md`,
принцип 6). Новый код — новая строка здесь; в схеме `CHECK` строится из неё.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class FailureCode(StrEnum):
    """Почему попытка не удалась."""

    TIMEOUT = "timeout"
    HTTP_429 = "http_429"
    HTTP_ERROR = "http_error"
    PARSE_ERROR = "parse_error"
    BLOCKED = "blocked"
    BUDGET_EXCEEDED = "budget_exceeded"
    NETWORK = "network"
    MODEL_FAILED = "model_failed"
    STORAGE = "storage_error"


FAILURE_CODES: Final[tuple[str, ...]] = tuple(code.value for code in FailureCode)


class StageFailed(Exception):
    """Этап прогона не смог продолжить: код из перечня и короткая причина.

    Подставлять общий код вместо настоящего запрещено (принцип 6): таймаут
    остаётся таймаутом, а не «ошибка».
    """

    def __init__(self, code: FailureCode, detail: str = "") -> None:
        super().__init__(f"{code.value}: {detail}" if detail else code.value)
        self.code = code
        self.detail = detail


class RunRefused(Exception):
    """Прогон не начат: место занято или входные данные не годятся."""

    def __init__(self, code: RefusalCode, detail: str = "") -> None:
        message = f"{code.value}: {detail}" if detail else code.value
        super().__init__(message)
        self.code = code
        self.detail = detail


class RefusalCode(StrEnum):
    """Почему прогон или проверка не начались: один перечень на сервис."""

    RUN_NOT_FOUND = "run_not_found"
    CHECK_NOT_FOUND = "check_not_found"
    BAD_BUDGET = "bad_budget"
    BAD_DEADLINE = "bad_deadline"
    FAILURE_CODE_MISMATCH = "failure_code_mismatch"
    RUN_CLOSED = "run_closed"
    RUN_BROKEN = "run_broken"
    RUN_ALREADY_ACTIVE = "run_already_active"


class RunActive(RunRefused):
    """Уже идёт прогон: второй не создаётся (specs/runs.md, инвариант 1)."""

    def __init__(self, run_id: int) -> None:
        super().__init__(RefusalCode.RUN_ALREADY_ACTIVE, f"идёт прогон {run_id}")
        self.run_id = run_id
