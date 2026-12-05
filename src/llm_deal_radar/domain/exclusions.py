"""Исключения из каталога — подтверждённые владельцем ошибки релевантности.

Данные в базе остаются (история неизменна), но предложение не публикуется и
не должно извлекаться снова. Каждая запись — с датой, причиной и проверяющим.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Exclusion:
    provider_pattern: str
    reason: str
    decided_by: str
    decided_at: str


EXCLUSIONS: tuple[Exclusion, ...] = (
    Exclusion(
        "metabase",
        "BI-система, не LLM-провайдер; встроенный ИИ-сервис внутри чужого продукта",
        "владелец + разбор официальных тарифов",
        "05.12.2026",
    ),
)


def is_excluded(provider: str, product: str) -> bool:
    hay = f"{provider} {product}".lower()
    return any(item.provider_pattern in hay for item in EXCLUSIONS)
