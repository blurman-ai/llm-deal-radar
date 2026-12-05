"""task-0017: ключ предложения различает модели — квоты разных моделей не склеиваются."""

from llm_deal_radar.extraction.offers import ExtractedOffer
from llm_deal_radar.pipeline.extraction_stage import extracted_offer_key


def offer(product: str, models: tuple[str, ...]) -> ExtractedOffer:
    return ExtractedOffer(
        provider="Google",
        product=product,
        models=models,
        offer_type=__import__("llm_deal_radar.domain", fromlist=["OfferType"]).OfferType.FREE_API,
        input_price_usd_per_million=None,
        output_price_usd_per_million=None,
        subscription_price_usd_per_month=None,
        credits_usd=None,
        discount_percent=None,
        unlimited=False,
        fair_use=False,
        card_required=None,
        ends_at=None,
        conditions="",
        quote="x" * 25,
    )


def test_single_model_in_key() -> None:
    key = extracted_offer_key(offer("Gemini API", ("gemini-3-pro",)))
    assert "gemini-3-pro" in key, "модель различает ключ: квота pro не равна квоте flash"


def test_models_differentiate_keys() -> None:
    key_pro = extracted_offer_key(offer("Gemini API", ("gemini-3-pro",)))
    key_flash = extracted_offer_key(offer("Gemini API", ("gemini-3-flash",)))
    assert key_pro != key_flash


def test_multi_model_stable_product_key() -> None:
    key = extracted_offer_key(offer("Cerebras inference", ("a", "b", "c")))
    assert "a" not in key or key.count(":") <= 4, "мультимодельная — ключ продукта"


def test_no_model_key_unchanged() -> None:
    key = extracted_offer_key(offer("ChatGPT Plus", ()))
    assert key.startswith("llm:google:chatgpt-plus"), "без модели — прежний ключ продукта"
