"""Виды и статусы каталога: перечни, из которых строится схема.

Спеки — `specs/offers.md` и `specs/evidence.md`. Русские подписи статусов
появятся вместе с экраном (task-0010); в базе лежит код вида.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class OfferKind(StrEnum):
    """Тип предложения."""

    FREE_API = "free_api"
    TRIAL_CREDITS = "trial_credits"
    FREE_PREVIEW = "free_preview"
    PAID_API = "paid_api"
    SUBSCRIPTION = "subscription"
    DISCOUNT = "discount"


class ChangeStatus(StrEnum):
    """Статус изменения у снимка предложения."""

    BASE = "base"
    NOVELTY_UNKNOWN = "novelty_unknown"
    NEW = "new"
    CHANGED = "changed"
    UNCHANGED = "unchanged"
    UNAVAILABLE = "unavailable"
    UNCHECKED = "unchecked"


class SourceKind(StrEnum):
    """Вид источника. Спека — `specs/evidence.md`."""

    CATALOG = "catalog"
    PRICING_PAGE = "pricing_page"
    FEED = "feed"
    SEARCH = "search"


class ChangeKind(StrEnum):
    """Событие изменения, которое считается кодом, без участия LLM."""

    NEW = "new"
    CHANGED = "changed"
    PRICE_CUT = "price_cut"
    UNAVAILABLE = "unavailable"


class SourceState(StrEnum):
    """Состояние источника: кандидат → активный → снятый."""

    CANDIDATE = "candidate"
    ACTIVE = "active"
    RETIRED = "retired"


OFFER_KINDS: Final[tuple[str, ...]] = tuple(kind.value for kind in OfferKind)
CHANGE_STATUSES: Final[tuple[str, ...]] = tuple(status.value for status in ChangeStatus)
SOURCE_KINDS: Final[tuple[str, ...]] = tuple(kind.value for kind in SourceKind)
SOURCE_STATES: Final[tuple[str, ...]] = tuple(state.value for state in SourceState)
CHANGE_KINDS: Final[tuple[str, ...]] = tuple(kind.value for kind in ChangeKind)
