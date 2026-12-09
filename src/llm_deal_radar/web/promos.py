"""Лента промо: акции, которые надо поймать, а не прайс-лист.

Промо — бесплатное превью, скидка, стартовые кредиты, а также подписка или
платный API с ограниченным сроком или безлимитом внутри плана («SWE-2 бесплатно
и без лимита на Pro за $20»). Только чтение и сортировка того, что уже в каталоге.
"""

import re
from dataclasses import dataclass
from datetime import date

from llm_deal_radar.domain.naming import model_key, provider_key
from llm_deal_radar.web.catalog import OfferRow

PROMO_TYPES = frozenset({"free_preview", "discount", "trial_credits"})
PLAN_TYPES = frozenset({"subscription", "paid_api"})
PROMO_WORDS = re.compile(
    r"promo|introductory|limited[- ]time|launch|trial|% off|discount|free (until|through|for)",
    re.IGNORECASE,
)
# «unlimited Tab completions» — мелочь редактора, а не безлимит модели.
# «free with no end date on Pro» — модель бесплатна внутри плана; «no end date given» — нет.
UNLIMITED = re.compile(
    r"\bunlimited\b(?!\s+(inline|tab|autocomplete|completions|edits|messages|team|members|seats|users))"
    r"|free with no end date|без ограничений",
    re.IGNORECASE,
)
ENDING_SOON_DAYS = 30
SHORT_LIST = 12


@dataclass(frozen=True)
class Promo:
    main: OfferRow
    variants: tuple[OfferRow, ...]
    ends: date | None
    days_left: int | None
    unlimited: bool


@dataclass(frozen=True)
class PromoFeed:
    ending_soon: tuple[Promo, ...]
    new: tuple[Promo, ...]
    unlimited: tuple[Promo, ...]
    others: tuple[Promo, ...]
    ended: tuple[Promo, ...]


def end_date(row: OfferRow) -> date | None:
    try:
        return date.fromisoformat((row.ends_at or "")[:10])
    except ValueError:
        return None


def unlimited_in_plan(row: OfferRow) -> bool:
    text = f"{row.conditions or ''} {row.product_name}"
    return row.unlimited or bool(UNLIMITED.search(text))


def is_promo(row: OfferRow) -> bool:
    if row.offer_type in PROMO_TYPES:
        return True
    if row.offer_type not in PLAN_TYPES:
        return False
    conditions = row.conditions or ""
    return bool(PROMO_WORDS.search(conditions) and row.ends_at) or unlimited_in_plan(row)


def _promo(rows: list[OfferRow], today: date) -> Promo:
    ordered = sorted(rows, key=lambda r: (r.evidence_official, bool(r.conditions)), reverse=True)
    ends = end_date(ordered[0])
    return Promo(
        main=ordered[0],
        variants=tuple(ordered[1:]),
        ends=ends,
        days_left=(ends - today).days if ends else None,
        unlimited=any(unlimited_in_plan(row) for row in ordered),
    )


def collect_promos(rows: list[OfferRow], today: date) -> list[Promo]:
    """Одна акция — одна карточка: провайдер, модель, тип и дата конца совпадают."""
    groups: dict[tuple[str, str, str, str], list[OfferRow]] = {}
    for row in rows:
        if not is_promo(row):
            continue
        key = (
            provider_key(row.provider),
            model_key(row.model_id),
            row.offer_type,
            row.ends_at or "",
        )
        groups.setdefault(key, []).append(row)
    return [_promo(group, today) for group in groups.values()]


def promo_feed(rows: list[OfferRow], today: date) -> PromoFeed:
    promos = collect_promos(rows, today)
    ended = sorted(
        (p for p in promos if p.days_left is not None and p.days_left < 0),
        key=lambda p: p.days_left or 0,
        reverse=True,
    )
    active = [p for p in promos if p.days_left is None or p.days_left >= 0]
    soon = sorted(
        (p for p in active if p.days_left is not None and p.days_left <= ENDING_SOON_DAYS),
        key=lambda p: p.days_left or 0,
    )
    shown = {id(p) for p in soon}
    unlimited = [p for p in active if p.unlimited and id(p) not in shown]
    shown |= {id(p) for p in unlimited}
    new = [p for p in active if p.main.is_new and id(p) not in shown]
    shown |= {id(p) for p in new}
    others = sorted(
        (p for p in active if id(p) not in shown),
        key=lambda p: (p.main.provider.lower(), p.main.model_id.lower()),
    )
    return PromoFeed(
        ending_soon=tuple(soon),
        new=tuple(sorted(new, key=lambda p: p.main.first_seen, reverse=True)),
        unlimited=tuple(unlimited),
        others=tuple(others),
        ended=tuple(ended[:SHORT_LIST]),
    )
