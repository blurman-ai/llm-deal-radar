import html
import re
from decimal import Decimal

from llm_deal_radar.domain.catalogs import CatalogOffer, CatalogParseResult
from llm_deal_radar.domain.offers import OfferType

_PROVIDER_RE = re.compile(r"^###\s+(?:\[([^\]]+)\]\([^)]+\)|(.+?))\s*$")
_ROW_RE = re.compile(r"<tr>(.*?)</tr>", re.IGNORECASE)
_CELL_RE = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
MIN_CELLS = 2


def _cell_text(cell: str) -> str:
    with_breaks = re.sub(r"<br\s*/?>", " ", cell, flags=re.IGNORECASE)
    clean = _TAG_RE.sub("", with_breaks)
    return " ".join(html.unescape(clean).split())


def _provider_text(line: str) -> str | None:
    match = _PROVIDER_RE.match(line.strip())
    if match is None:
        return None
    return (match.group(1) or match.group(2)).strip()


def parse_cheahjs(text: str) -> CatalogParseResult:
    provider: str | None = None
    section_offer_type = OfferType.FREE_API
    entries_seen = 0
    offers: list[CatalogOffer] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            section_offer_type = (
                OfferType.TRIAL_CREDITS
                if "trial credit" in stripped.lower()
                else OfferType.FREE_API
            )
        heading_provider = _provider_text(stripped)
        if heading_provider is not None:
            provider = heading_provider
            continue
        for row_match in _ROW_RE.finditer(stripped):
            cells = [_cell_text(cell) for cell in _CELL_RE.findall(row_match.group(1))]
            if len(cells) < MIN_CELLS or cells[0].lower() == "model name":
                continue
            if provider is None:
                continue
            entries_seen += 1
            model_id = cells[0]
            limits = " ".join(cells[1:])
            offers.append(
                CatalogOffer(
                    provider=provider,
                    model_id=model_id,
                    product_name=model_id,
                    endpoint="unknown",
                    input_price=Decimal(0),
                    output_price=Decimal(0),
                    normalized_price_unit="usd_per_million_tokens",
                    source_price_unit="usd_per_million_tokens",
                    source_input_price=Decimal(0),
                    source_output_price=Decimal(0),
                    context_tokens=None,
                    tool_calling=None,
                    reasoning=None,
                    offer_type=section_offer_type,
                    extra={"limits": limits},
                )
            )
    return CatalogParseResult(entries_seen=entries_seen, offers=tuple(offers))
