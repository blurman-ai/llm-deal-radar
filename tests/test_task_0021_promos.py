"""Приёмка task-0021: лента промо — скоро закончится, безлимит в плане, новое, прошедшее."""

from dataclasses import replace
from datetime import date

from llm_deal_radar.web.catalog import OfferRow
from llm_deal_radar.web.promos import is_promo, promo_feed, unlimited_in_plan

TODAY = date(2026, 12, 9)
BASE = OfferRow(
    offer_key="k",
    offer_id=1,
    unlimited_state="absent",
    provider="Cognition",
    model_id="SWE-2",
    product_name="Devin Desktop",
    offer_type="free_preview",
    change_status="БАЗА",
    input_price=None,
    output_price=None,
    subscription_price=None,
    unlimited=False,
    ends_at=None,
    conditions=None,
    quote=None,
    evidence_url=None,
    checked_at="2026-12-09T06:00:00",
    quality=None,
    quality_source=None,
    blended=None,
    value_metric=None,
    group_key="free",
    conflict=False,
    first_seen="2026-12-01",
    is_new=False,
    section="agents",
    is_dead=False,
    is_unchecked=False,
    is_stale=False,
    limits_compact="",
    limits_detail=(),
    included_value_usd_per_month=None,
    regular_input_price_usd_per_million=None,
    regular_output_price_usd_per_million=None,
    access_price_usd_per_month=None,
    evidence_official=True,
)


def row(key: str, **fields: object) -> OfferRow:
    return replace(BASE, offer_key=key, model_id=key, **fields)


def test_promo_kinds() -> None:
    assert is_promo(row("a"))
    assert not is_promo(row("b", offer_type="paid_api"))
    assert is_promo(
        row("c", offer_type="paid_api", ends_at="2026-12-31", conditions="Introductory pricing")
    )
    assert is_promo(
        row("d", offer_type="subscription", conditions="Free with no end date on Pro plans")
    )
    assert not unlimited_in_plan(row("e", conditions="unlimited Tab completions"))
    assert not unlimited_in_plan(row("f", conditions="Limited-time 50% off, no end date given"))
    assert not unlimited_in_plan(row("g", conditions="unlimited team members"))


def test_feed_sorts_promos_into_blocks_and_merges_sources() -> None:
    rows = [
        row("soon", ends_at="2026-12-13"),
        replace(row("soon", ends_at="2026-12-13"), offer_key="soon2", provider="Cognition AI"),
        row("plan", offer_type="subscription", conditions="Free with no end date on Pro"),
        row("fresh", is_new=True),
        row("quiet"),
        row("gone", ends_at="2026-10-10"),
        row("far", ends_at="2027-06-01", is_new=True),
    ]

    feed = promo_feed(rows, TODAY)

    assert [p.main.model_id for p in feed.ending_soon] == ["soon"]
    assert feed.ending_soon[0].days_left == 4
    assert len(feed.ending_soon[0].variants) == 1
    assert [p.main.model_id for p in feed.unlimited] == ["plan"]
    assert {p.main.model_id for p in feed.new} == {"fresh", "far"}
    assert [p.main.model_id for p in feed.others] == ["quiet"]
    assert [p.main.model_id for p in feed.ended] == ["gone"]
