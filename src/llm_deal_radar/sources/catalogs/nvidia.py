import json
from typing import Any

from llm_deal_radar.domain.catalogs import CatalogOffer, CatalogParseResult

ENDPOINT = "https://integrate.api.nvidia.com/v1/chat/completions"
NVIDIA_DATA_LIST_MISSING = "NVIDIA NIM response has no data list"


def parse_nvidia(text: str) -> CatalogParseResult:
    document: Any = json.loads(text)
    entries = document.get("data")
    if not isinstance(entries, list):
        raise TypeError(NVIDIA_DATA_LIST_MISSING)
    offers: list[CatalogOffer] = []
    for entry in entries:
        if not isinstance(entry, dict) or "id" not in entry:
            continue
        model_id = str(entry["id"])
        offers.append(
            CatalogOffer(
                provider="NVIDIA NIM",
                model_id=model_id,
                product_name=model_id,
                endpoint=ENDPOINT,
                input_price=None,
                output_price=None,
                normalized_price_unit="usd_per_million_tokens",
                source_price_unit="unknown",
                source_input_price=None,
                source_output_price=None,
                context_tokens=None,
                tool_calling=None,
                reasoning=None,
                offer_type=None,
                extra={"owned_by": entry.get("owned_by")},
            )
        )
    return CatalogParseResult(entries_seen=len(entries), offers=tuple(offers))
