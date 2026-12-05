"""Горячие предложения: качество × объём ÷ цена входа.

Расчёт полностью детерминирован. LLM может извлечь число из источника, но не
оценивает выгодность. Под «объёмом» для временно бесплатной модели используется
стоимость эталонной месячной нагрузки по пост-промо цене, если она названа.
"""

import re
from dataclasses import dataclass
from datetime import date
from statistics import median

from llm_deal_radar.domain.offers import (
    BENEFIT_OFFER_TYPES,
    PRICE_REFERENCE_OFFER_TYPES,
    SUBSCRIPTION_FAMILY_TYPES,
)
from llm_deal_radar.domain.value import blended_price_per_million

REFERENCE_TOKENS_PER_MONTH = 100_000_000
TOKENS_PER_MILLION = 1_000_000
DEFAULT_QUALITY = 70.0
MIN_HOT_SCORE = 2.0
MIN_ANOMALY_RATIO = 2.0
MAX_HOT_DEALS = 5

ALLOWANCE_RES = (
    re.compile(
        r"\$(\d+(?:\.\d+)?)\s*(?:/mo|/month|per month|monthly)\s+[^;$]{0,80}\ballowance\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\ballowance\b[^;$]{0,80}\$(\d+(?:\.\d+)?)\s*(?:/mo|/month|per month|monthly)",
        re.IGNORECASE,
    ),
)
PAID_PLAN_RE = re.compile(
    r"\b(self-serve plans?|paid plans?|paid plan|subscription required|requires? a paid)\b",
    re.IGNORECASE,
)
NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

PROVIDER_ALIASES = {
    "cognition": "devin",
    "cognitionai": "devin",
}
BOTH_PRICES_REQUIRED = "both prices are required"


@dataclass(frozen=True)
class HotOfferFacts:
    offer_key: str
    provider: str
    model_id: str
    product_name: str
    offer_type: str
    subscription_price: float | None
    input_price: float | None
    output_price: float | None
    included_value_usd_per_month: float | None
    regular_input_price_usd_per_million: float | None
    regular_output_price_usd_per_million: float | None
    access_price_usd_per_month: float | None
    quality: float | None
    unlimited: bool
    ends_at: str | None
    conditions: str | None
    quote: str | None
    evidence_url: str | None
    evidence_official: bool


@dataclass(frozen=True)
class HotDeal:
    offer_key: str
    provider: str
    model_id: str
    product_name: str
    offer_type: str
    score: float
    anomaly_ratio: float
    median_score: float
    access_price: float
    monthly_value: float
    quality_factor: float
    quality: float | None
    value_basis: str
    access_basis: str
    access_inferred: bool
    ends_at: str | None
    conditions: str | None
    quote: str | None
    evidence_url: str | None
    evidence_official: bool


@dataclass(frozen=True)
class HotRanking:
    deals: tuple[HotDeal, ...]
    median_score: float


def included_value_from_conditions(conditions: str | None) -> float | None:
    """Явная месячная долларовая квота вида “$100/mo … allowance”."""
    if not conditions:
        return None
    for pattern in ALLOWANCE_RES:
        match = pattern.search(conditions)
        if match:
            return float(match.group(1))
    return None


def provider_family(provider: str) -> str:
    key = NON_ALNUM_RE.sub("", provider.lower())
    if key in PROVIDER_ALIASES:
        return PROVIDER_ALIASES[key]
    return key


def _date_or_none(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def active_on(ends_at: str | None, today: date) -> bool:
    ending = _date_or_none(ends_at)
    return ending is None or ending >= today


def requires_paid_plan(conditions: str | None) -> bool:
    return bool(conditions and PAID_PLAN_RE.search(conditions))


def workload_value(input_price: float, output_price: float) -> float:
    blended = blended_price_per_million(input_price, output_price)
    if blended is None:
        raise ValueError(BOTH_PRICES_REQUIRED)
    return blended * REFERENCE_TOKENS_PER_MONTH / TOKENS_PER_MILLION


def _quality_factor(quality: float | None, median_quality: float) -> float:
    if quality is None or quality <= 0:
        return 1.0
    return quality / median_quality


def _access_for(
    fact: HotOfferFacts, subscriptions: list[HotOfferFacts]
) -> tuple[float | None, str, bool]:
    if fact.offer_type == "subscription" and fact.subscription_price is not None:
        return fact.subscription_price, "subscription_price", False
    if fact.access_price_usd_per_month is not None:
        return fact.access_price_usd_per_month, "stated_access_price", False
    if fact.offer_type in BENEFIT_OFFER_TYPES and requires_paid_plan(fact.conditions):
        family = provider_family(fact.provider)
        product = normalized_model(fact.product_name)
        prices = [
            plan.subscription_price
            for plan in subscriptions
            if provider_family(plan.provider) == family
            and plan.subscription_price is not None
            and plan.subscription_price > 0
            and product_family_matches(product, normalized_model(plan.product_name))
        ]
        if prices:
            return min(prices), "cheapest_paid_plan", True
    return None, "none", False


def normalized_model(model_id: str) -> str:
    return NON_ALNUM_RE.sub("", model_id.lower())


def _reference_prices(
    fact: HotOfferFacts, active: list[HotOfferFacts]
) -> tuple[float, float] | None:
    """Консервативная цена объёма: минимум из явных активных цен той же модели.

    Если бесплатное окно кончается, а следующий промо-тариф дешевле list price,
    берём этот тариф; list price остаётся запасной верхней оценкой.
    """
    candidates: list[tuple[float, float]] = []
    if (
        fact.regular_input_price_usd_per_million is not None
        and fact.regular_output_price_usd_per_million is not None
    ):
        candidates.append(
            (
                fact.regular_input_price_usd_per_million,
                fact.regular_output_price_usd_per_million,
            )
        )
    own_model = normalized_model(fact.model_id)
    own_family = provider_family(fact.provider)
    for other in active:
        if other.offer_key == fact.offer_key or other.offer_type not in PRICE_REFERENCE_OFFER_TYPES:
            continue
        if normalized_model(other.model_id) != own_model:
            continue
        if provider_family(other.provider) != own_family:
            continue
        if other.input_price is None or other.output_price is None:
            continue
        if other.input_price <= 0 or other.output_price <= 0:
            continue
        candidates.append((other.input_price, other.output_price))
    if not candidates:
        return None
    return min(candidates, key=lambda prices: workload_value(prices[0], prices[1]))


def _value_for(
    fact: HotOfferFacts, access_price: float, active: list[HotOfferFacts]
) -> tuple[float | None, str]:
    explicit = fact.included_value_usd_per_month
    if explicit is None:
        explicit = included_value_from_conditions(fact.conditions)
    if explicit is not None:
        return explicit, "explicit_allowance"
    reference = _reference_prices(fact, active)
    if reference is not None:
        return workload_value(reference[0], reference[1]), "workload_list_price"
    if fact.offer_type == "subscription":
        return access_price, "subscription_baseline"
    return None, "none"


@dataclass(frozen=True)
class _Prepared:
    fact: HotOfferFacts
    score: float
    access_price: float
    monthly_value: float
    value_basis: str
    access_basis: str
    access_inferred: bool
    quality_factor: float


def _active_facts(facts: list[HotOfferFacts], today: date) -> list[HotOfferFacts]:
    return [
        fact
        for fact in facts
        if fact.offer_type in SUBSCRIPTION_FAMILY_TYPES and active_on(fact.ends_at, today)
    ]


def product_family_matches(benefit_product: str, plan_product: str) -> bool:
    """Подписка — вход только в совместимый продукт, а не в любой продукт провайдера."""
    return bool(
        benefit_product
        and plan_product
        and (benefit_product in plan_product or plan_product in benefit_product)
    )


def _paid_subscriptions(active: list[HotOfferFacts]) -> list[HotOfferFacts]:
    return [
        fact
        for fact in active
        if fact.offer_type == "subscription"
        and fact.subscription_price is not None
        and fact.subscription_price > 0
    ]


def _prepare_fact(
    fact: HotOfferFacts,
    median_quality: float,
    subscriptions: list[HotOfferFacts],
    active: list[HotOfferFacts],
) -> _Prepared | None:
    quality_factor = _quality_factor(fact.quality, median_quality)
    access_price, access_basis, access_inferred = _access_for(fact, subscriptions)
    if access_price is None or access_price <= 0:
        return None
    monthly_value, value_basis = _value_for(fact, access_price, active)
    if monthly_value is None or monthly_value <= 0:
        return None
    return _Prepared(
        fact=fact,
        score=quality_factor * monthly_value / access_price,
        access_price=access_price,
        monthly_value=monthly_value,
        value_basis=value_basis,
        access_basis=access_basis,
        access_inferred=access_inferred,
        quality_factor=quality_factor,
    )


def _hot_deal(item: _Prepared, median_score: float) -> HotDeal:
    fact = item.fact
    return HotDeal(
        offer_key=fact.offer_key,
        provider=fact.provider,
        model_id=fact.model_id,
        product_name=fact.product_name,
        offer_type=fact.offer_type,
        score=item.score,
        anomaly_ratio=item.score / median_score,
        median_score=median_score,
        access_price=item.access_price,
        monthly_value=item.monthly_value,
        quality_factor=item.quality_factor,
        quality=fact.quality,
        value_basis=item.value_basis,
        access_basis=item.access_basis,
        access_inferred=item.access_inferred,
        ends_at=fact.ends_at,
        conditions=fact.conditions,
        quote=fact.quote,
        evidence_url=fact.evidence_url,
        evidence_official=fact.evidence_official,
    )


def rank_hot_deals(facts: list[HotOfferFacts], today: date) -> HotRanking:
    """Выбросы над рыночной медианой; недействующие акции не участвуют."""
    active = _active_facts(facts, today)
    qualities = [fact.quality for fact in active if fact.quality is not None and fact.quality > 0]
    median_quality = median(qualities) if qualities else DEFAULT_QUALITY
    subscriptions = _paid_subscriptions(active)

    prepared: list[_Prepared] = []
    baseline_scores = [1.0]
    for fact in active:
        item = _prepare_fact(fact, median_quality, subscriptions, active)
        if item is None:
            continue
        if fact.offer_type == "subscription":
            baseline_scores.append(item.quality_factor)
        prepared.append(item)

    median_score = float(median(baseline_scores))
    deals = [
        _hot_deal(item, median_score)
        for item in prepared
        if item.score >= MIN_HOT_SCORE and item.score / median_score >= MIN_ANOMALY_RATIO
    ]
    deals.sort(key=lambda deal: deal.score, reverse=True)
    return HotRanking(deals=tuple(deals[:MAX_HOT_DEALS]), median_score=median_score)


def hot_explanation(deal: HotDeal) -> str:
    """Объяснение цены добычи одной строкой — для верхней витрины."""
    if deal.value_basis == "explicit_allowance":
        value_text = f"${deal.monthly_value:.0f}/mo included"
    elif deal.value_basis == "workload_list_price":
        value_text = (
            f"≈${deal.monthly_value:.0f}/mo at 100M tokens "
            "on the nearest active list/post-promo rate"
        )
    else:
        value_text = f"${deal.monthly_value:.0f}/mo baseline value"
    access_text = f"entry ${deal.access_price:.0f}/mo"
    if deal.access_inferred:
        access_text += " (cheapest paid plan)"
    quality_text = (
        f"quality {deal.quality_factor:.2f}"
        if deal.quality is not None
        else f"quality unrated→{deal.quality_factor:.2f}"
    )
    return (
        f"{value_text} ÷ {access_text} × {quality_text} "
        f"= {deal.score:.1f}× vs market median {deal.median_score:.1f}×"
    )
