from enum import StrEnum


class OfferType(StrEnum):
    FREE_API = "free_api"
    TRIAL_CREDITS = "trial_credits"
    FREE_PREVIEW = "free_preview"
    PAID_API = "paid_api"
    SUBSCRIPTION = "subscription"
    DISCOUNT = "discount"


class ChangeStatus(StrEnum):
    BASE = "БАЗА"
    NOVELTY_UNKNOWN = "НОВИЗНА НЕ УСТАНОВЛЕНА"
    NEW = "НОВАЯ"
    CHANGED = "ИЗМЕНЕНИЕ"
    UNCHANGED = "БЕЗ ИЗМЕНЕНИЙ"
    UNAVAILABLE = "НЕДОСТУПНА"
    UNCHECKED = "НЕ ПРОВЕРЕНА"


class Confidence(StrEnum):
    CONFIRMED = "confirmed"
    REPORTED = "reported"
    CONFLICT = "conflict"


class LimitConfidence(StrEnum):
    """Достоверность наблюдения лимита — вид доказательства, не гарантия."""

    OFFICIAL = "official"
    TESTED = "tested"
    CORROBORATED = "corroborated"
    REPORTED = "reported"
    CONFLICTING = "conflicting"
    UNKNOWN = "unknown"


class LimitObservationState(StrEnum):
    """Контур наблюдения лимита: активно → вытеснено/отозвано."""

    ACTIVE = "active"
    SUPERSEDED = "superseded"
    RETRACTED = "retracted"


# Типы, которые участвуют в витрине подписок и горячих предложений.
# Строки, а не enum: на входе здесь уже прочитанное из БД значение.
SUBSCRIPTION_FAMILY_TYPES = ("subscription", "free_preview", "discount")
BENEFIT_OFFER_TYPES = ("free_preview", "discount")
PRICE_REFERENCE_OFFER_TYPES = ("discount", "paid_api")
