"""Free LLM API Hub (freellmapihub.com, MIT): бесплатные тарифы с лимитами по провайдерам.

Данные сообщества — не официальный источник. Ключ предложения отделён от
models.dev через `endpoint = free-tier`: модель у того же провайдера там
платная, здесь — бесплатный тариф.
"""

import json
from decimal import Decimal
from typing import Any

from llm_deal_radar.domain.catalogs import CatalogOffer, CatalogParseResult
from llm_deal_radar.domain.offers import OfferType

ENDPOINT = "free-tier"
FREE_TIER_MODEL = "free tier"
MAX_TEXT_CHARS = 300
LIMIT_LABELS = (
    ("requests_per_second", "RPS"),
    ("requests_per_minute", "RPM"),
    ("requests_per_day", "RPD"),
    ("requests_per_month", "req/month"),
    ("tokens_per_day", "TPD"),
    ("tokens_per_month", "tokens/month"),
)


def _short_number(value: object) -> str:
    if not isinstance(value, int | float) or isinstance(value, bool):
        return str(value)
    for size, suffix in ((1_000_000, "M"), (1_000, "K")):
        if value >= size and value % (size // 10) == 0:
            return f"{value / size:g}{suffix}"
    return f"{value:g}"


def compact_free_limits(entry: dict[str, Any]) -> str:
    """«30 RPM · 1K RPD · 200K TPD»; нет структуры — начало текстового описания."""
    limits = entry.get("free_limits")
    if isinstance(limits, dict):
        parts = [
            f"{_short_number(limits[key])} {label}"
            for key, label in LIMIT_LABELS
            if limits.get(key) is not None
        ]
        if parts:
            return " · ".join(parts)
    text = entry.get("rate_limits")
    return str(text)[:MAX_TEXT_CHARS] if text else ""


def limits_scope(entry: dict[str, Any]) -> str:
    limits = entry.get("free_limits")
    return str(limits.get("scope") or "") if isinstance(limits, dict) else ""


def limits_apply_to(entry: dict[str, Any], model: str | None, models: list[str]) -> bool:
    """Лимит с узкой областью («Gemini Decision 1 only», «each of gpt-oss-120b…»)
    не переносится на остальные модели провайдера."""
    scope = limits_scope(entry).lower()
    named = [m for m in models if m.lower() in scope]
    if named:
        return model in named
    return " only" not in scope


def _offer(entry: dict[str, Any], model: str | None, models: list[str]) -> CatalogOffer:
    trial = entry.get("category") == "trial"
    limits = compact_free_limits(entry) if limits_apply_to(entry, model, models) else ""
    price = None if trial else Decimal(0)
    name = str(entry["name"])
    return CatalogOffer(
        provider=name,
        model_id=model or FREE_TIER_MODEL,
        product_name=model or f"{name} free tier",
        endpoint=ENDPOINT,
        input_price=price,
        output_price=price,
        normalized_price_unit="usd_per_million_tokens",
        source_price_unit="usd_per_million_tokens",
        source_input_price=price,
        source_output_price=price,
        context_tokens=None,
        tool_calling=None,
        reasoning=None,
        offer_type=OfferType.TRIAL_CREDITS if trial else OfferType.FREE_API,
        extra={
            "limits": limits,
            "limits_scope": limits_scope(entry)[:MAX_TEXT_CHARS],
            "free_tier": str(entry.get("free_tier") or "")[:MAX_TEXT_CHARS],
            "docs_url": str(entry.get("docs_url") or ""),
            "card_required": entry.get("card_required"),
            "phone_required": entry.get("phone_required"),
        },
    )


def parse_freellmapihub(text: str) -> CatalogParseResult:
    data = json.loads(text)
    providers = data.get("providers") if isinstance(data, dict) else None
    if not isinstance(providers, list):
        return CatalogParseResult(entries_seen=0, offers=())
    offers: list[CatalogOffer] = []
    for entry in providers:
        if not isinstance(entry, dict) or not entry.get("name") or not entry.get("is_text_llm"):
            continue
        models = entry.get("models_free")
        names = [str(m) for m in models if m] if isinstance(models, list) else []
        targets: list[str | None] = list(names) or [None]
        offers.extend(_offer(entry, model, names) for model in targets)
    return CatalogParseResult(entries_seen=len(providers), offers=tuple(offers))
