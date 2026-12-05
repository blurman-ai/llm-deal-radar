"""Приёмка task-0009: выгодность считает код, не LLM."""

from llm_deal_radar.domain.quality import quality_for
from llm_deal_radar.domain.value import (
    GROUP_FREE,
    GROUP_PAID,
    GROUP_UNLIMITED,
    api_value_metric,
    blended_price_per_million,
    cost_group,
    subscription_value_metric,
)


def test_blended_three_to_one() -> None:
    assert blended_price_per_million(1.0, 5.0) == (3.0 + 5.0) / 4.0


def test_blended_cache_aware() -> None:
    plain = blended_price_per_million(2.0, 8.0)
    cached = blended_price_per_million(2.0, 8.0, cached_input_price=0.2, cache_share=0.5)
    assert cached is not None and plain is not None and cached < plain


def test_api_metric_divides_by_quality() -> None:
    assert api_value_metric(4.0, 80.0) == 4.0 / 80.0
    assert api_value_metric(0.0, 80.0) == 0.0
    assert api_value_metric(4.0, None) is None
    assert api_value_metric(None, 80.0) is None


def test_subscription_metric() -> None:
    assert subscription_value_metric(200.0, 20.0) == 10.0
    assert subscription_value_metric(None, 20.0) is None
    assert subscription_value_metric(200.0, 0.0) is None


def test_cost_groups() -> None:
    assert cost_group(True, 5.0, None, "paid_api") is GROUP_UNLIMITED
    assert cost_group(False, 0.0, None, "paid_api") is GROUP_FREE  # цена сильнее типа
    assert cost_group(False, None, None, "free_api") is GROUP_FREE  # free_api без цены — free
    assert cost_group(False, None, None, "trial_credits") is GROUP_FREE
    assert cost_group(False, None, None, "free_preview") is GROUP_FREE
    assert cost_group(False, 5.0, None, "free_api") is GROUP_PAID  # цена сильнее типа
    assert cost_group(False, None, 20.0, "subscription") is GROUP_PAID
    assert cost_group(False, None, None, "paid_api") is GROUP_PAID


def test_quality_seed_lookup() -> None:
    assert quality_for("SWE-2.1") is not None
    assert quality_for("openai/gpt-5.2") is not None
    assert quality_for("no-such-model-xyz") is None
