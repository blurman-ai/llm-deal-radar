import json
from typing import Any

from llm_deal_radar.domain.catalogs import (
    CatalogOffer,
    CatalogParseResult,
    decimal_value,
    per_million,
    price_type,
)

ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
UNIT = "usd_per_token"
OPENROUTER_DATA_LIST_MISSING = "OpenRouter response has no data list"


def parse_openrouter(text: str) -> CatalogParseResult:
    document: Any = json.loads(text)
    entries = document.get("data")
    if not isinstance(entries, list):
        raise TypeError(OPENROUTER_DATA_LIST_MISSING)
    offers: list[CatalogOffer] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        pricing = entry.get("pricing")
        if not isinstance(pricing, dict):
            continue
        source_input = decimal_value(pricing.get("prompt"))
        source_output = decimal_value(pricing.get("completion"))
        if source_input is None or source_output is None:
            continue
        input_price = per_million(source_input, UNIT)
        output_price = per_million(source_output, UNIT)
        supported = entry.get("supported_parameters")
        architecture = entry.get("architecture")
        offers.append(
            CatalogOffer(
                provider="OpenRouter",
                model_id=str(entry["id"]),
                product_name=str(entry.get("name") or entry["id"]),
                endpoint=ENDPOINT,
                input_price=input_price,
                output_price=output_price,
                normalized_price_unit="usd_per_million_tokens",
                source_price_unit=UNIT,
                source_input_price=source_input,
                source_output_price=source_output,
                context_tokens=entry.get("context_length")
                if isinstance(entry.get("context_length"), int)
                else None,
                tool_calling="tools" in supported if isinstance(supported, list) else None,
                reasoning="reasoning" in supported if isinstance(supported, list) else None,
                offer_type=price_type(input_price, output_price),
                extra={
                    "canonical_slug": entry.get("canonical_slug"),
                    "input_modalities": architecture.get("input_modalities")
                    if isinstance(architecture, dict)
                    else None,
                    "output_modalities": architecture.get("output_modalities")
                    if isinstance(architecture, dict)
                    else None,
                },
            )
        )
    return CatalogParseResult(entries_seen=len(entries), offers=tuple(offers))
