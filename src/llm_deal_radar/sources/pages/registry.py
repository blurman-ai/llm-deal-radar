"""Реестр тарифных страниц — данные, а не конфигурация пользователя.

Адреса проверены HTTP 200 05.12.2026; sambanova.ai/pricing отвечает 404,
тарифы живут на cloud.sambanova.ai. Официальные страницы провайдеров:
подтверждённая цитата с них даёт достоверность `confirmed`.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class PricingPage:
    key: str
    provider: str
    name: str
    url: str
    official: bool = True


PRICING_PAGES: tuple[PricingPage, ...] = (
    PricingPage("devin-pricing", "Devin", "Devin pricing", "https://devin.ai/pricing"),
    PricingPage(
        "devin-models-docs",
        "Devin",
        "Devin docs models",
        "https://docs.devin.ai/desktop/chat/models",
    ),
    PricingPage("cursor-pricing", "Cursor", "Cursor pricing", "https://cursor.com/pricing"),
    PricingPage(
        "opencode-zen-docs", "OpenCode", "OpenCode Zen docs", "https://opencode.ai/docs/zen/"
    ),
    PricingPage("groq-pricing", "Groq", "Groq pricing", "https://groq.com/pricing/"),
    PricingPage(
        "cerebras-pricing", "Cerebras", "Cerebras pricing", "https://www.cerebras.ai/pricing"
    ),
    PricingPage(
        "sambanova-pricing",
        "SambaNova",
        "SambaNova Cloud pricing",
        "https://cloud.sambanova.ai/pricing",
    ),
    PricingPage(
        "google-ai-studio-pricing",
        "Google AI Studio",
        "Gemini API pricing",
        "https://ai.google.dev/gemini-api/docs/pricing",
    ),
    PricingPage("mistral-pricing", "Mistral", "Mistral pricing", "https://mistral.ai/pricing"),
    PricingPage(
        "cloudflare-workers-ai-pricing",
        "Cloudflare Workers AI",
        "Workers AI pricing",
        "https://developers.cloudflare.com/workers-ai/platform/pricing/",
    ),
    PricingPage("kilo-pricing", "Kilo", "Kilo pricing", "https://kilo.ai/pricing"),
    PricingPage("cline-pricing", "Cline", "Cline pricing", "https://cline.bot/pricing"),
    PricingPage(
        "deepseek-pricing",
        "DeepSeek",
        "DeepSeek API pricing",
        "https://api-docs.deepseek.com/quick_start/pricing",
    ),
    PricingPage("z-ai-pricing", "Z.ai", "Z.ai pricing", "https://z.ai/pricing"),
    PricingPage(
        "minimax-pricing",
        "MiniMax",
        "MiniMax platform pricing",
        "https://platform.minimax.io/docs/guides/pricing",
    ),
    PricingPage(
        "nvidia-build-models",
        "NVIDIA NIM",
        "NVIDIA build models",
        "https://build.nvidia.com/models",
    ),
)
