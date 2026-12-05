"""Этап верификации лимитов: прицельный обход бесплатной витрины.

Экономика (требование владельца): верифицируем только free/unlimited-добычу,
в порядке давности последней проверки, с потолком целей на прогон.
Наблюдения пишутся с цитатами, проверенными кодом, — тот же контур
недоверия, что и у предложений.
"""

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import structlog

from llm_deal_radar.domain import LimitConfidence
from llm_deal_radar.extraction.limit_parse import parse_limits_answer
from llm_deal_radar.extraction.verify import check_quote
from llm_deal_radar.storage.limits import LimitObservation, insert_limit_observation

logger = structlog.get_logger(__name__)

TARGET_TYPES = ("free_api", "trial_credits", "free_preview", "subscription")
MAX_TARGETS_PER_RUN = 8
MAX_SEARCH_RESULTS = 4
MIN_SUBJECT_TOKEN_CHARS = 4

USER_REPORT_HOSTS = ("reddit.com", "github.com", "news.ycombinator.com", "x.com", "twitter.com")

KNOWN_AGGREGATORS = (
    "freellm.net",
    "ayautomate.com",
    "llmpricing.dev",
    "omegai.me",
    "apifox.com",
    "models.dev",
)


def provider_domain_matches(url: str, provider: str) -> bool:
    """OFFICIAL — только с домена самого провайдера, не с агрегатора."""
    token = provider.lower().replace(" ", "").replace("-", "")
    host = url.lower().split("/")[2] if "//" in url else url.lower()
    if any(host.endswith(agg) or "." + agg in host for agg in KNOWN_AGGREGATORS):
        return False
    variants = {token, token.replace("ai", ""), token + "ai"}
    return any(v and v in host for v in variants)



def foreign_provider_domain(url: str, target: "VerificationTarget") -> bool:
    """Домен чужого провайдера — данные о ЕГО хостинге, не о предмете цели.

    Страница cloudflare.com про gemma описывает лимиты Cloudflare Workers AI,
    а не Google — для цели Google/gemma это чужие данные, даже если модель
    упомянута. Агрегаторы и reddit провайдерскими доменами не считаются.
    """
    from urllib.parse import urlparse

    from llm_deal_radar.sources.pages.registry import PRICING_PAGES

    host = (urlparse(url).hostname or "").lower()
    target_token = target.provider.lower().split()[0]
    for page in PRICING_PAGES:
        page_host = (urlparse(page.url).hostname or "").lower()
        if not page_host or not (host == page_host or host.endswith("." + page_host)):
            continue
        owner_token = page.provider.lower().split()[0]
        return owner_token != target_token
    return False


def subject_present(text: str, target: "VerificationTarget") -> bool:
    """Страница без упоминания предмета или провайдера — чужая, не доказательство."""
    low = text.lower()
    for token in {target.model_id, target.product_name, target.provider}:
        clean = (token or "").strip().lower()
        if len(clean) >= MIN_SUBJECT_TOKEN_CHARS and clean in low:
            return True
    return False


@dataclass(frozen=True)
class VerificationTarget:
    offer_id: int
    provider: str
    model_id: str
    product_name: str
    offer_type: str


def select_verification_targets(
    connection: sqlite3.Connection, limit: int = MAX_TARGETS_PER_RUN
) -> list[VerificationTarget]:
    """Добыча витрины в порядке давности проверки: сначала никогда не проверенные."""
    rows = connection.execute(
        """
        SELECT o.id, o.provider, o.model_id, o.product_name, o.offer_type,
               MAX(lo.checked_at) AS last_checked,
               COALESCE(json_extract(
                   (SELECT s.payload_json FROM offer_snapshots s
                    WHERE s.offer_id = o.id ORDER BY s.id DESC LIMIT 1),
                   '$.unlimited'
               ), 0) AS is_unlimited
        FROM offers o
        LEFT JOIN limit_observations lo ON lo.offer_id = o.id
        WHERE o.offer_type IN ('free_api', 'trial_credits', 'free_preview', 'subscription')
          AND o.provider NOT IN ('Metabase')
        GROUP BY o.id
        ORDER BY last_checked IS NOT NULL, is_unlimited DESC, last_checked ASC
        LIMIT ?
        """,
        (limit,),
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
    ]


def verification_queries(target: VerificationTarget) -> tuple[str, ...]:
    subject = target.model_id or target.product_name or target.provider
    return (
        f'"{subject}" "free tier" rate limits',
        f'"{subject}" requests per day quota',
        f"{target.provider} {target.product_name} free tier limits",
    )


def observation_from_item(
    item: dict[str, Any],
    target: VerificationTarget,
    source_url: str,
    evidence_id: int | None,
    run_id: int,
) -> LimitObservation | None:
    quote = str(item.get("quote") or "").strip()
    if not quote:
        return None
    host_kind = "declared"
    confidence = LimitConfidence.OFFICIAL
    if (
        any(host in source_url for host in USER_REPORT_HOSTS)
        or str(item.get("limit_kind")) == "observed"
        or not provider_domain_matches(source_url, target.provider)
    ):
        host_kind = "observed"
        confidence = LimitConfidence.REPORTED
    raw_value = item.get("value")
    try:
        value = float(raw_value) if raw_value is not None else None
    except (TypeError, ValueError):
        value = None
    return LimitObservation(
        offer_id=target.offer_id,
        metric=str(item.get("metric") or "other"),
        value=value,
        value_text=str(item.get("value_text")) if item.get("value_text") is not None else None,
        unit=str(item.get("unit")) if item.get("unit") else None,
        window=str(item.get("window")) if item.get("window") else None,
        scope=str(item.get("scope")) if item.get("scope") else None,
        plan=str(item.get("plan") or target.product_name or "") or None,
        model_id=str(item.get("model_id") or target.model_id or "") or None,
        endpoint=None,
        limit_kind=host_kind,
        confidence=confidence,
        source_url=source_url,
        source_type="user_report" if confidence is LimitConfidence.REPORTED else "official_doc",
        excerpt=quote[:500],
        evidence_id=evidence_id,
        verification_run_id=run_id,
    )


def verify_target_with_pages(
    connection: sqlite3.Connection,
    target: VerificationTarget,
    pages: list[tuple[str, str]],
    answer_for: dict[str, str],
    run_id: int,
    at: datetime,
) -> int:
    """Ядро без сети: pages = [(url, text)], answer_for: url → ответ модели.

    Цитаты проверяются кодом; неподтверждённые лимиты не пишутся.
    """
    written = 0
    for url, text in pages:
        answer = answer_for.get(url, "")
        for item in parse_limits_answer(answer):
            quote = str(item.get("quote") or "")
            if check_quote(quote, text).name != "FOUND":
                logger.info("limit_quote_rejected", url=url[:80], quote=quote[:60])
                continue
            observation = observation_from_item(item, target, url, None, run_id)
            if observation is None:
                continue
            insert_limit_observation(connection, observation, at)
            written += 1
    return written


@dataclass(frozen=True)
class VerificationSummary:
    targets: int
    observations: int
    pages_fetched: int
    cost_usd: float
    failed_targets: int = 0



# Официальные страницы лимитов — проверены HTTP 200 05.12.2026. Идут первыми
# кандидатами для своего провайдера: первичный источник сильнее поисковой выдачи.
OFFICIAL_LIMIT_PAGES: dict[str, str] = {
    "google": "https://ai.google.dev/gemini-api/docs/rate-limits",
    "openrouter": "https://openrouter.ai/docs/api-reference/limits",
    "cloudflare": "https://developers.cloudflare.com/workers-ai/platform/limits/",
}


def pick_verification_pages(
    results: list[tuple[str, str]], provider: str, max_pages: int = 2
) -> list[str]:
    """Официальный домен провайдера впереди, затем пользовательские площадки."""
    provider_token = provider.lower().split()[0] if provider else ""

    def score(item: tuple[str, str]) -> tuple[int, float]:
        url = item[0].lower()
        if provider_token and provider_token in url:
            return (0, 0.0)
        if any(host in url for host in USER_REPORT_HOSTS):
            return (1, 0.0)
        return (2, 0.0)

    ordered = sorted(results, key=score)
    return [url for url, _ in ordered[:max_pages]]


def run_verification_stage(  # noqa: C901, PLR0912 — линейный обход целей со стражами страниц
    connection: sqlite3.Connection,
    run_id: int,
    at: datetime,
    today: str,
    api_key: str | None,
    budget: object,
    max_targets: int = MAX_TARGETS_PER_RUN,
    only_offer_id: int | None = None,
) -> VerificationSummary:
    """Сетевой обход: поиск лимитов по целям витрины, загрузка, извлечение.

    Сбой одной цели не роняет этап: остальные проверяются, ошибка идёт в лог.
    """
    if not api_key or max_targets <= 0:
        return VerificationSummary(
            targets=0, observations=0, pages_fetched=0, cost_usd=0.0, failed_targets=0
        )
    from llm_deal_radar.extraction.limit_deepseek import extract_limits_deepseek
    from llm_deal_radar.sources.deepseek_fetch import fetch_page
    from llm_deal_radar.sources.deepseek_search import search_deepseek

    if only_offer_id is not None:
        row = connection.execute(
            "SELECT id, provider, model_id, product_name, offer_type FROM offers WHERE id = ?",
            (only_offer_id,),
        ).fetchone()
        targets = (
            [
                VerificationTarget(
                    offer_id=int(row["id"]),
                    provider=str(row["provider"]),
                    model_id=str(row["model_id"] or ""),
                    product_name=str(row["product_name"] or ""),
                    offer_type=str(row["offer_type"]),
                )
            ]
            if row is not None
            else []
        )
    else:
        targets = select_verification_targets(connection, max_targets)
    observations = 0
    pages_fetched = 0
    cost = 0.0
    failed_targets = 0
    for target in targets:
        subject = target.model_id or target.product_name or target.provider
        try:
            found: list[tuple[str, str]] = []
            for query in verification_queries(target)[:2]:
                for result in search_deepseek(query, api_key, MAX_SEARCH_RESULTS):
                    found.append((result.url, result.title))
                if found:
                    break
            chosen = pick_verification_pages(found, target.provider)
            provider_token = target.provider.lower().split()[0]
            official_page = next(
                (url for token, url in OFFICIAL_LIMIT_PAGES.items() if token in provider_token),
                None,
            )
            if official_page and official_page not in chosen:
                chosen = [official_page] + chosen[:1]
            for url in chosen:
                try:
                    page = fetch_page(url, api_key, None)
                except Exception as exc:  # noqa: BLE001 — сбой страницы не роняет цель
                    logger.info("verification_fetch_failed", url=url[:80], error=str(exc)[:80])
                    continue
                pages_fetched += 1
                cost += page.cost_usd
                if foreign_provider_domain(url, target):
                    logger.info(
                    "verification_page_foreign_provider", url=url[:80], subject=subject[:40]
                )
                    continue
                if not subject_present(page.text, target):
                    logger.info("verification_page_off_subject", url=url[:80], subject=subject[:40])
                    continue
                items, usage = extract_limits_deepseek(api_key, url, page.text, today, subject)
                cost += usage.cost_usd
                answers = {url: json.dumps({"limits": items}, ensure_ascii=False)}
                observations += verify_target_with_pages(
                    connection, target, [(url, page.text)], answers, run_id, at
                )
        except Exception as exc:  # noqa: BLE001 — сбой цели не роняет этап
            failed_targets += 1
            logger.info("verification_target_failed", subject=subject[:40], error=str(exc)[:120])
            continue
    if hasattr(budget, "settle"):
        budget.settle(cost, cost)
    logger.info(
        "verification_stage_finished",
        run_id=run_id,
        targets=len(targets),
        observations=observations,
        cost_usd=cost,
    )
    return VerificationSummary(
        targets=len(targets),
        observations=observations,
        pages_fetched=pages_fetched,
        cost_usd=cost,
        failed_targets=failed_targets,
    )
