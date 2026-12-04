"""Выгодность — считается кодом, никогда не LLM (спека value.md).

API: смешанная цена 3:1 вход/выход на 1M токенов, делённая на оценку качества —
меньше, значит выгоднее. Подписка: включённая ценность по ценам API, делённая
на цену подписки — больше, значит выгоднее. Безлимит — отдельная группа-флаг,
не бесконечный множитель. Модель без оценки качества — группа «без оценки».
"""

from dataclasses import dataclass

INPUT_OUTPUT_RATIO = 3.0
RATIO_TOTAL = INPUT_OUTPUT_RATIO + 1.0


def blended_price_per_million(
    input_price: float | None,
    output_price: float | None,
    cached_input_price: float | None = None,
    cache_share: float = 0.0,
) -> float | None:
    """Смешанная цена 1M токенов при потоке 3:1; кэшированный вход дешевле."""
    if input_price is None or output_price is None:
        return None
    effective_input = input_price
    if cached_input_price is not None and cache_share > 0:
        effective_input = input_price * (1 - cache_share) + cached_input_price * cache_share
    return (effective_input * INPUT_OUTPUT_RATIO + output_price) / RATIO_TOTAL


def api_value_metric(blended: float | None, quality: float | None) -> float | None:
    """Цена за единицу качества: blended / quality. Без оценки — None."""
    if blended is None or quality is None or quality <= 0:
        return None
    if blended == 0:
        return 0.0
    return blended / quality


def subscription_value_metric(
    included_value_usd: float | None, subscription_price: float | None
) -> float | None:
    """Во сколько раз включённая ценность по ценам API превышает цену подписки."""
    if included_value_usd is None or subscription_price is None or subscription_price <= 0:
        return None
    return included_value_usd / subscription_price


@dataclass(frozen=True)
class ValueGroup:
    key: str
    title_ru: str


GROUP_UNLIMITED = ValueGroup("unlimited", "безлимит")
GROUP_FREE = ValueGroup("free", "бесплатно")
GROUP_UNRATED = ValueGroup("unrated", "без оценки качества")
GROUP_RATED = ValueGroup("rated", "с оценкой")


def group_of(
    unlimited: bool,  # noqa: FBT001
    blended: float | None,
    quality: float | None,
) -> ValueGroup:
    if unlimited:
        return GROUP_UNLIMITED
    if blended == 0:
        return GROUP_FREE
    if quality is None:
        return GROUP_UNRATED
    return GROUP_RATED
