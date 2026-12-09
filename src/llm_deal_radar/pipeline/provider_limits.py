"""Проверка лимитов по провайдеру: одна официальная страница — все бесплатные предложения.

Поштучная проверка (verification.py) тратит поиск и загрузку на каждое
предложение; у провайдера же одна страница лимитов на все модели. Здесь она
загружается раз, лимиты извлекаются с цитатой, цитата проверяется кодом, и
наблюдение ложится на бесплатные предложения провайдера: лимит с моделью — на
эту модель, лимит без модели — на все. Платный план на бесплатные не переносится.

Пишет только `storage.limits.insert_limit_observation`.
"""

import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Protocol

import structlog

from llm_deal_radar.domain import LimitConfidence
from llm_deal_radar.domain.naming import model_key, provider_key
from llm_deal_radar.extraction.verify import QuoteVerdict, check_quote
from llm_deal_radar.pipeline.pages import BudgetExceededError
from llm_deal_radar.pipeline.verification import VerificationTarget, observation_from_item
from llm_deal_radar.storage.limits import insert_limit_observation

logger = structlog.get_logger(__name__)

# «with $10 credits», «once you bought $10» — план за деньги, даже если называется free.
PAID_PLAN = re.compile(
    r"paid|pay[- ]as[- ]you[- ]go|enterprise|paying|developer tier|tier [1-9]|\$\s?\d|bought"
)
RECHECK_AFTER = timedelta(days=3)
PAGE_ESTIMATE_USD = 0.01


@dataclass(frozen=True)
class ProviderLimitPage:
    key: str
    provider: str
    url: str


# Официальные страницы — проверены HTTP 200 09.12.2026. Ключ — domain.naming.provider_key.
PROVIDER_LIMIT_PAGES: tuple[ProviderLimitPage, ...] = (
    ProviderLimitPage(
        "google", "Google AI Studio", "https://ai.google.dev/gemini-api/docs/rate-limits"
    ),
    ProviderLimitPage("groq", "Groq", "https://console.groq.com/docs/rate-limits"),
    ProviderLimitPage(
        "cloudflare",
        "Cloudflare Workers AI",
        "https://developers.cloudflare.com/workers-ai/platform/pricing/",
    ),
    ProviderLimitPage(
        "sambanova", "SambaNova", "https://docs.sambanova.ai/docs/en/models/rate-limits"
    ),
    ProviderLimitPage("cohere", "Cohere", "https://docs.cohere.com/docs/rate-limits"),
    ProviderLimitPage("openrouter", "OpenRouter", "https://openrouter.ai/collections/free-models"),
    ProviderLimitPage(
        "kilo", "Kilo Gateway", "https://kilo.ai/docs/getting-started/rate-limits-and-costs"
    ),
    ProviderLimitPage("requesty", "Requesty", "https://docs.requesty.ai/features/free-models"),
    ProviderLimitPage(
        "ovhcloud",
        "OVHcloud AI Endpoints",
        "https://docs.ovhcloud.com/en/guides/public-cloud/ai-machine-learning/ai-endpoints-capabilities",
    ),
)


@dataclass(frozen=True)
class ProviderLimitsSummary:
    pages: int
    observations: int
    cost_usd: float
    failed_pages: int


class Budget(Protocol):
    def reserve(self, estimate_usd: float) -> None: ...
    def settle(self, estimate_usd: float, actual_usd: float) -> None: ...


@dataclass(frozen=True)
class ProviderLimitsRun:
    run_id: int
    at: datetime
    max_pages: int
    budget: Budget | None = None


@dataclass(frozen=True)
class ProviderLimitsTools:
    """Сеть снаружи ядра: тесты подставляют свои функции."""

    fetch: Callable[[str], tuple[str, float]]
    extract: Callable[[str, str, str], tuple[list[dict[str, Any]], float]]


def free_targets(connection: sqlite3.Connection, key: str) -> list[VerificationTarget]:
    rows = connection.execute(
        "SELECT id, provider, model_id, product_name, offer_type FROM offers"
        " WHERE offer_type IN ('free_api', 'trial_credits', 'free_preview')"
    ).fetchall()
    return [
        VerificationTarget(
            offer_id=int(row["id"]),
            provider=str(row["provider"]),
            model_id=str(row["model_id"] or ""),
            product_name=str(row["product_name"] or ""),
            offer_type=str(row["offer_type"]),
        )
        for row in rows
        if provider_key(str(row["provider"])) == key
    ]


def targets_for_item(
    item: dict[str, Any], targets: list[VerificationTarget]
) -> list[VerificationTarget]:
    """Лимит модели — её предложениям; лимит без модели — всем; платный план — никому."""
    if PAID_PLAN.search(str(item.get("plan") or "").lower()):
        return []
    model = model_key(str(item.get("model_id") or ""))
    if not model:
        return targets
    return [target for target in targets if model_key(target.model_id) == model]


def apply_page_limits(
    connection: sqlite3.Connection,
    targets: list[VerificationTarget],
    page: tuple[str, str, list[dict[str, Any]]],
    run: ProviderLimitsRun,
) -> int:
    """Ядро без сети: page = (url, text, ответ извлечения)."""
    url, text, items = page
    written = 0
    for item in items:
        if check_quote(str(item.get("quote") or ""), text) is not QuoteVerdict.FOUND:
            continue
        for target in targets_for_item(item, targets):
            observation = observation_from_item(item, target, url, None, run.run_id)
            if observation is None:
                continue
            official = replace(
                observation,
                confidence=LimitConfidence.OFFICIAL,
                limit_kind="declared",
                source_type="official_doc",
            )
            insert_limit_observation(connection, official, run.at)
            written += 1
    return written


def pages_due(
    connection: sqlite3.Connection, at: datetime, max_pages: int
) -> list[ProviderLimitPage]:
    """Давно не проверенные страницы первыми; свежие (моложе трёх дней) — пропуск."""
    edge = (at - RECHECK_AFTER).isoformat()
    due: list[tuple[str, ProviderLimitPage]] = []
    for page in PROVIDER_LIMIT_PAGES:
        row = connection.execute(
            "SELECT MAX(checked_at) AS last FROM limit_observations WHERE source_url = ?",
            (page.url,),
        ).fetchone()
        last = str(row["last"] or "")
        if last < edge:
            due.append((last, page))
    return [page for _, page in sorted(due, key=lambda pair: pair[0])][:max_pages]


def _check_page(
    connection: sqlite3.Connection,
    page: ProviderLimitPage,
    run: ProviderLimitsRun,
    tools: ProviderLimitsTools,
) -> tuple[int, float]:
    """Наблюдений и расход по одной странице; сбой сети — исключение наружу."""
    targets = free_targets(connection, page.key)
    if not targets:
        return 0, 0.0
    if run.budget is not None:
        run.budget.reserve(PAGE_ESTIMATE_USD)
    spent = PAGE_ESTIMATE_USD
    try:
        text, fetch_cost = tools.fetch(page.url)
        items, extract_cost = tools.extract(page.url, text, f"{page.provider} free tier")
        spent = fetch_cost + extract_cost
    finally:
        if run.budget is not None:
            run.budget.settle(PAGE_ESTIMATE_USD, spent)
    return apply_page_limits(connection, targets, (page.url, text, items), run), spent


def run_provider_limits_stage(
    connection: sqlite3.Connection, run: ProviderLimitsRun, tools: ProviderLimitsTools
) -> ProviderLimitsSummary:
    """Сбой страницы не роняет этап: остальные проверяются, ошибка — в лог.

    Сеть, не ответившая, не доказывает отсутствие списания: резерв закрывается
    консервативно, как расход.
    """
    observations = 0
    cost = 0.0
    failed = 0
    pages = pages_due(connection, run.at, run.max_pages)
    for page in pages:
        try:
            written, spent = _check_page(connection, page, run, tools)
        except BudgetExceededError:
            raise
        except Exception as exc:  # noqa: BLE001 — сбой страницы не роняет этап
            failed += 1
            cost += PAGE_ESTIMATE_USD
            logger.info("provider_limits_page_failed", url=page.url, error=str(exc)[:120])
            continue
        observations += written
        cost += spent
    logger.info(
        "provider_limits_stage_finished",
        run_id=run.run_id,
        pages=len(pages),
        observations=observations,
        cost_usd=round(cost, 5),
    )
    return ProviderLimitsSummary(
        pages=len(pages), observations=observations, cost_usd=cost, failed_pages=failed
    )


def deepseek_tools(api_key: str, today: str) -> ProviderLimitsTools:
    from llm_deal_radar.extraction.limit_deepseek import extract_limits_deepseek
    from llm_deal_radar.sources.deepseek_fetch import fetch_page

    def fetch(url: str) -> tuple[str, float]:
        page = fetch_page(url, api_key, None)
        return page.text, page.cost_usd

    def extract(url: str, text: str, subject: str) -> tuple[list[dict[str, Any]], float]:
        items, usage = extract_limits_deepseek(api_key, url, text, today, subject)
        return [dict(item) for item in items], usage.cost_usd

    return ProviderLimitsTools(fetch=fetch, extract=extract)
