import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from llm_deal_radar.domain.offers import OfferType

UNKNOWN = "unknown"
UNSUPPORTED_PRICE_UNIT = "unsupported source price unit"


@dataclass(frozen=True)
class CatalogOffer:
    provider: str
    model_id: str
    product_name: str
    endpoint: str
    input_price: Decimal | None
    output_price: Decimal | None
    normalized_price_unit: str
    source_price_unit: str
    source_input_price: Decimal | None
    source_output_price: Decimal | None
    context_tokens: int | None
    tool_calling: bool | None
    reasoning: bool | None
    offer_type: OfferType | None
    extra: dict[str, Any]

    @property
    def offer_key(self) -> str:
        endpoint = self.endpoint if self.endpoint != UNKNOWN else "no-endpoint"
        return f"catalog:{self.provider.lower()}:{self.model_id.lower()}:{endpoint.lower()}"

    def payload(self) -> str:
        data: dict[str, Any] = {
            "provider": self.provider,
            "model_id": self.model_id,
            "product_name": self.product_name,
            "endpoint": self.endpoint,
            "input_price_usd_per_million": str(self.input_price)
            if self.input_price is not None
            else None,
            "output_price_usd_per_million": str(self.output_price)
            if self.output_price is not None
            else None,
            "normalized_price_unit": self.normalized_price_unit,
            "source_price_unit": self.source_price_unit,
            "source_input_price": str(self.source_input_price)
            if self.source_input_price is not None
            else None,
            "source_output_price": str(self.source_output_price)
            if self.source_output_price is not None
            else None,
            "context_tokens": self.context_tokens,
            "tool_calling": self.tool_calling,
            "reasoning": self.reasoning,
            "offer_type": self.offer_type.value if self.offer_type is not None else UNKNOWN,
            "extra": self.extra,
        }
        return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class CatalogParseResult:
    entries_seen: int
    offers: tuple[CatalogOffer, ...]


def decimal_value(value: object) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float | str):
        return Decimal(str(value))
    return None


def per_million(value: Decimal, source_unit: str) -> Decimal:
    if source_unit == "usd_per_token":
        return (value * Decimal(1_000_000)).normalize()
    if source_unit == "usd_per_million_tokens":
        return value.normalize()
    message = f"{UNSUPPORTED_PRICE_UNIT}: {source_unit}"
    raise ValueError(message)


def price_type(input_price: Decimal | None, output_price: Decimal | None) -> OfferType | None:
    if input_price is None or output_price is None:
        return None
    if input_price == 0 and output_price == 0:
        return OfferType.FREE_API
    return OfferType.PAID_API
