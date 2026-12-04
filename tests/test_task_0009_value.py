"""Приёмка task-0009: выгодность считает код, не LLM."""

from llm_deal_radar.domain.quality import quality_for
from llm_deal_radar.domain.value import (
    GROUP_FREE,
    GROUP_RATED,
    GROUP_UNLIMITED,
    GROUP_UNRATED,
    api_value_metric,
    blended_price_per_million,
    group_of,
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


def test_groups() -> None:
    assert group_of(unlimited=True, blended=5.0, quality=80.0) is GROUP_UNLIMITED
    assert group_of(unlimited=False, blended=0.0, quality=80.0) is GROUP_FREE
    assert group_of(unlimited=False, blended=5.0, quality=None) is GROUP_UNRATED
    assert group_of(unlimited=False, blended=5.0, quality=80.0) is GROUP_RATED


def test_quality_seed_lookup() -> None:
    assert quality_for("SWE-2.1") is not None
    assert quality_for("openai/gpt-5.2") is not None
    assert quality_for("no-such-model-xyz") is None
