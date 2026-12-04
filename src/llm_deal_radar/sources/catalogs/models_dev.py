import json
from typing import Any

from llm_deal_radar.domain.catalogs import (
    CatalogOffer,
    CatalogParseResult,
    decimal_value,
    per_million,
    price_type,
)

UNIT = "usd_per_million_tokens"
MODELS_DEV_DOCUMENT_INVALID = "models.dev response is not an object"


def parse_models_dev(text: str) -> CatalogParseResult:
    document: Any = json.loads(text)
    if not isinstance(document, dict):
        raise TypeError(MODELS_DEV_DOCUMENT_INVALID)
    entries_seen = 0
    offers: list[CatalogOffer] = []
    for provider_key, provider in document.items():
        if not isinstance(provider, dict):
            continue
        provider_name = str(provider.get("name") or provider_key)
        endpoint = str(provider.get("api") or "unknown")
        models = provider.get("models")
        if not isinstance(models, dict):
            continue
        for model_key, model in models.items():
            if not isinstance(model, dict):
                continue
            entries_seen += 1
            cost = model.get("cost")
            if not isinstance(cost, dict):
                continue
            source_input = decimal_value(cost.get("input"))
            source_output = decimal_value(cost.get("output"))
            if source_input is None or source_output is None:
                continue
            input_price = per_million(source_input, UNIT)
            output_price = per_million(source_output, UNIT)
            limit = model.get("limit")
            offers.append(
                CatalogOffer(
                    provider=provider_name,
                    model_id=str(model.get("id") or model_key),
                    product_name=str(model.get("name") or model_key),
                    endpoint=endpoint,
                    input_price=input_price,
                    output_price=output_price,
                    normalized_price_unit=UNIT,
                    source_price_unit=UNIT,
                    source_input_price=source_input,
                    source_output_price=source_output,
                    context_tokens=limit.get("context")
                    if isinstance(limit, dict) and isinstance(limit.get("context"), int)
                    else None,
                    tool_calling=model.get("tool_call")
                    if isinstance(model.get("tool_call"), bool)
                    else None,
                    reasoning=model.get("reasoning")
                    if isinstance(model.get("reasoning"), bool)
                    else None,
                    offer_type=price_type(input_price, output_price),
                    extra={
                        "provider_key": str(provider_key),
                        "status": model.get("status"),
                        "open_weights": model.get("open_weights"),
                    },
                )
            )
    return CatalogParseResult(entries_seen=entries_seen, offers=tuple(offers))
