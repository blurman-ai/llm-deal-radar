import json
import re
from dataclasses import dataclass
from typing import Any

from llm_deal_radar.domain.offers import OfferType

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_MODELS = 20


class ExtractionParseError(ValueError):
    pass


NO_JSON_OBJECT = "no json object in answer"
NO_OFFERS_ARRAY = "no offers array"


@dataclass(frozen=True)
class ExtractedOffer:
    provider: str
    product: str
    models: tuple[str, ...]
    offer_type: OfferType
    input_price_usd_per_million: float | None
    output_price_usd_per_million: float | None
    subscription_price_usd_per_month: float | None
    credits_usd: float | None
    discount_percent: float | None
    unlimited: bool
    fair_use: bool
    card_required: bool | None
    ends_at: str | None
    conditions: str
    quote: str
    included_value_usd_per_month: float | None = None
    regular_input_price_usd_per_million: float | None = None
    regular_output_price_usd_per_million: float | None = None
    access_price_usd_per_month: float | None = None

    def model_label(self) -> str:
        if self.models:
            return self.models[0]
        return self.product

    def payload(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "product": self.product,
            "models": list(self.models),
            "offer_type": self.offer_type.value,
            "input_price_usd_per_million": self.input_price_usd_per_million,
            "output_price_usd_per_million": self.output_price_usd_per_million,
            "subscription_price_usd_per_month": self.subscription_price_usd_per_month,
            "credits_usd": self.credits_usd,
            "discount_percent": self.discount_percent,
            "unlimited": self.unlimited,
            "fair_use": self.fair_use,
            "card_required": self.card_required,
            "ends_at": self.ends_at,
            "conditions": self.conditions,
            "included_value_usd_per_month": self.included_value_usd_per_month,
            "regular_input_price_usd_per_million": self.regular_input_price_usd_per_million,
            "regular_output_price_usd_per_million": self.regular_output_price_usd_per_million,
            "access_price_usd_per_month": self.access_price_usd_per_month,
        }


def _number(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _date_or_none(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if DATE_RE.match(value) else None


def _bool_or_none(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    return None


def parse_offer_item(item: object) -> ExtractedOffer | None:
    """Один элемент ответа модели. Негодная запись отбрасывается, а не чинится."""
    if not isinstance(item, dict):
        return None
    quote = _text(item.get("quote"))
    provider = _text(item.get("provider"))
    if not quote or not provider:
        return None
    raw_type = _text(item.get("offer_type"))
    try:
        offer_type = OfferType(raw_type)
    except ValueError:
        return None
    product = _text(item.get("product"))
    models_raw = item.get("models")
    models: tuple[str, ...] = ()
    if isinstance(models_raw, list):
        models = tuple(str(m).strip() for m in models_raw[:MAX_MODELS] if str(m).strip())
    if not product and models:
        product = models[0]
    if not product:
        return None
    return ExtractedOffer(
        provider=provider,
        product=product,
        models=models,
        offer_type=offer_type,
        input_price_usd_per_million=_number(item.get("input_price_usd_per_million")),
        output_price_usd_per_million=_number(item.get("output_price_usd_per_million")),
        subscription_price_usd_per_month=_number(item.get("subscription_price_usd_per_month")),
        credits_usd=_number(item.get("credits_usd")),
        discount_percent=_number(item.get("discount_percent")),
        unlimited=bool(item.get("unlimited")),
        fair_use=bool(item.get("fair_use")),
        card_required=_bool_or_none(item.get("card_required")),
        ends_at=_date_or_none(item.get("ends_at")),
        conditions=_text(item.get("conditions")),
        quote=quote,
        included_value_usd_per_month=_number(item.get("included_value_usd_per_month")),
        regular_input_price_usd_per_million=_number(
            item.get("regular_input_price_usd_per_million")
        ),
        regular_output_price_usd_per_million=_number(
            item.get("regular_output_price_usd_per_million")
        ),
        access_price_usd_per_month=_number(item.get("access_price_usd_per_month")),
    )


def parse_extraction_answer(answer: str) -> tuple[tuple[ExtractedOffer, ...], int]:
    """Разбор ответа модели: (годные предложения, число отброшенных записей)."""
    start = answer.find("{")
    end = answer.rfind("}")
    if start == -1 or end <= start:
        raise ExtractionParseError(NO_JSON_OBJECT)
    try:
        data: Any = json.loads(answer[start : end + 1])
    except ValueError as exc:
        raise ExtractionParseError(str(exc)[:200]) from exc
    items = data.get("offers") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ExtractionParseError(NO_OFFERS_ARRAY)
    parsed: list[ExtractedOffer] = []
    dropped = 0
    for item in items:
        offer = parse_offer_item(item)
        if offer is None:
            dropped += 1
        else:
            parsed.append(offer)
    return tuple(parsed), dropped
