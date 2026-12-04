"""Прогон спайка: сетка → поиск → загрузка → извлечение → проверка цитат.

Состояния кандидата объявлены одним перечнем; переход пишет только этот модуль.
"""

import argparse
import json
import pathlib
import re
import sys
import time
from urllib.parse import urlsplit, urlunsplit

import grid
import llm
import pages
import search
import verify

STATES = (
    "found",          # пришёл из выдачи
    "signal",         # найдено в ленте, но страницу не загрузить (редирект Google News)
    "fetch_failed",   # страница не загрузилась, причина — код
    "skipped",        # загружена, но в тексте нет признаков предложения
    "extracted",      # модель ответила, предложений нет
    "verified",       # есть предложение с цитатой, найденной в тексте
    "unverified",     # цитата не нашлась
    "model_failed",   # модель не ответила, причина — код
)

OFFER_WORDS = (
    "free", "unlimited", "promo", "discount", "credit", "price", "% off",
    "off-peak", "trial", "no credit card", "included",
)

KNOWN_DOMAINS = (
    "devin.ai", "cursor.com", "opencode.ai", "openrouter.ai", "deepseek.com",
    "groq.com", "mistral.ai", "cerebras.ai", "nvidia.com", "cloudflare.com",
    "cline.bot", "kilo.ai", "z.ai", "kimi.com", "minimax.io", "qwen.ai",
    "sambanova.ai", "google.dev", "anthropic.com", "openai.com",
)


def norm_url(url: str) -> str:
    parts = urlsplit(url)
    query = "&".join(
        pair for pair in parts.query.split("&") if pair and not pair.startswith(("utm_", "ref=", "fbclid"))
    )
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path, query, ""))


def score(candidate: dict) -> int:
    hay = f"{candidate['title']} {candidate['snippet']}".lower()
    value = sum(3 for word in OFFER_WORDS if word in hay)
    host = urlsplit(candidate["url"]).netloc.lower()
    if any(host.endswith(domain) for domain in KNOWN_DOMAINS):
        value += 5
    return value


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--queries", type=int, default=8)
    ap.add_argument("--pages", type=int, default=10)
    ap.add_argument("--per-query", type=int, default=10)
    ap.add_argument("--time-range", default="", help="пусто — без фильтра по дате")
    ap.add_argument("--engine", default=None, help="deepseek | feeds | searxng | brave | tavily")
    ap.add_argument("--fetch", default="api", choices=["api", "http", "api_then_http"])
    ap.add_argument("--out", default="runs")
    args = ap.parse_args()

    if args.engine:
        search.ENGINE = args.engine

    started = time.time()
    run_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{search.ENGINE}"
    outdir = pathlib.Path(__file__).parent / args.out / run_id
    outdir.mkdir(parents=True, exist_ok=True)

    queries = grid.build(args.queries)
    candidates: dict[str, dict] = {}
    search_log: list[dict] = []
    for query, source in queries:
        try:
            found = search.search(query, time_range=args.time_range, limit=args.per_query)
            search_log.append(
                {
                    "query": query,
                    "source": source,
                    "results": len(found),
                    "engines": sorted({item["engine"] for item in found if item["engine"]}),
                    "error": None,
                }
            )
        except search.SearchError as e:
            print(f"[{len(search_log)}/{len(queries)}] {source}: {query} -> {e.code}", flush=True)
            search_log.append(
                {"query": query, "source": source, "results": 0, "error": e.code, "detail": e.detail[:200]}
            )
            continue
        print(f"[{len(search_log)}/{len(queries)}] {source}: {query} -> {len(found)}", flush=True)
        for item in found:
            url = norm_url(item["url"])
            if url in candidates:
                continue
            candidates[url] = {**item, "url": url, "query": query, "state": "found", "code": None}

    ranked = sorted(candidates.values(), key=score, reverse=True)
    # Весь пул в отчёт: без него не видно, что поиск нашёл, а отбор выбросил.
    pool = [
        {
            "url": item["url"],
            "title": item["title"],
            "query": item["query"],
            "engine": item.get("engine") or "",
            "published": item.get("published") or "",
            "score": score(item),
            "selected": False,
        }
        for item in ranked
    ]
    # Не больше трёх страниц с одного хоста: иначе одна свалка съедает весь бюджет.
    # Сигналы лент без загружаемой страницы бюджет страниц не тратят.
    selected: list[dict] = []
    per_host: dict[str, int] = {}
    for candidate in ranked:
        if not candidate.get("fetchable", True):
            continue
        host = urlsplit(candidate["url"]).netloc.lower()
        if per_host.get(host, 0) >= 3:
            continue
        per_host[host] = per_host.get(host, 0) + 1
        selected.append(candidate)
        if len(selected) >= args.pages:
            break
    signals = [candidate for candidate in ranked if not candidate.get("fetchable", True)][:20]
    for candidate in signals:
        candidate["state"] = "signal"
        candidate["code"] = "no_fetch"
    chosen = {candidate["url"] for candidate in selected}
    for item in pool:
        item["selected"] = item["url"] in chosen

    fetch_cost = 0.0
    usage_total = {
        "input": 0,
        "output": 0,
        "reasoning": 0,
        "input_cache_hit": 0,
        "input_cache_miss": 0,
    }
    cost_total = 0.0
    for candidate in selected:
        page = None
        api_error = None
        if args.fetch in ("api", "api_then_http"):
            try:
                page = pages.fetch_api(candidate["url"])
            except pages.PageError as e:
                api_error = e
        if page is None:
            try:
                page = pages.fetch(candidate["url"])
            except pages.PageError as e:
                candidate["state"] = "fetch_failed"
                candidate["code"] = f"{api_error.code}+{e.code}" if api_error else e.code
                continue
        fetch_cost += float(page.get("cost") or 0)
        candidate["fetch_via"] = page.get("via")
        candidate["sha256"] = page["sha256"]
        candidate["text_chars"] = len(page["text"])
        (outdir / "pages").mkdir(exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "-", candidate["url"].lower())[:80].strip("-")
        (outdir / "pages" / f"{slug}.txt").write_text(page["text"], encoding="utf-8")

        lowered = page["text"].lower()
        if not any(word in lowered for word in OFFER_WORDS):
            candidate["state"] = "skipped"
            candidate["code"] = "no_offer_words"
            continue

        try:
            result = llm.extract(candidate["url"], page["text"])
        except llm.ModelError as e:
            candidate["state"] = "model_failed"
            candidate["code"] = e.code
            candidate["detail"] = e.detail[:400]
            continue

        for key in usage_total:
            usage_total[key] += int((result["usage"].get(key) or 0))
        cost_total += result["cost"]
        candidate["truncated"] = result["truncated"]

        checked = []
        for offer in result["offers"]:
            verdict = verify.check(offer["quote"], page["text"])
            checked.append({**offer, "verified": verdict["verified"], "verify_reason": verdict["reason"]})
        candidate["offers"] = checked
        candidate["state"] = "verified" if any(o["verified"] for o in checked) else ("unverified" if checked else "extracted")
        candidate["code"] = None

    elapsed = round(time.time() - started, 1)
    search_cost = round(
        (search.SEARCH_PRICE if search.ENGINE == "deepseek" else 0.0) * sum(1 for q in search_log if q["results"]), 6
    )
    report = {
        "run_id": run_id,
        "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "elapsed_sec": elapsed,
        "model": llm.MODEL,
        "search_engine": search.ENGINE,
        "peak_pricing": llm.is_peak(),
        "cost_usd": round(cost_total, 6),
        "model_cost_usd": round(cost_total, 6),
        "search_cost_usd": search_cost,
        "fetch_cost_usd": round(fetch_cost, 6),
        "total_cost_usd": round(cost_total + search_cost + fetch_cost, 6),
        "usage": usage_total,
        "queries": search_log,
        "counts": {
            "queries": len(search_log),
            "query_errors": sum(1 for q in search_log if q["error"]),
            "candidates": len(candidates),
            "signals": len(signals),
            "fetched": sum(1 for c in selected if c["state"] not in ("found", "fetch_failed")),
            "model_calls": sum(1 for c in selected if c["state"] in ("extracted", "verified", "unverified")),
            "verified_offers": sum(1 for c in selected for o in c.get("offers", []) if o["verified"]),
            "unverified_offers": sum(1 for c in selected for o in c.get("offers", []) if not o["verified"]),
        },
        "candidates": selected + signals,
        "pool": pool,
    }
    (outdir / "run.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (outdir / "REPORT.md").write_text(render(report), encoding="utf-8")
    print(
        json.dumps(
            {"run": str(outdir), **report["counts"], "elapsed_sec": elapsed, "total_cost_usd": report["total_cost_usd"]},
            ensure_ascii=False,
        )
    )
    return 0


def render(report: dict) -> str:
    c = report["counts"]
    lines = [
        f"# Прогон {report['run_id']}",
        "",
        f"- модель: `{report['model']}` (ключ платный, HTTP API; тариф "
        f"{'пиковый' if report['peak_pricing'] else 'off-peak'})",
        f"- поиск: `{report['search_engine']}`",
        f"- время: {report['elapsed_sec']} с",
        f"- запросов: {c['queries']} (сбоев {c['query_errors']})",
        f"- кандидатов: {c['candidates']}, загружено: {c['fetched']}, вызовов модели: {c['model_calls']}",
        f"- сигналов без страницы: {c['signals']}",
        f"- предложений: подтверждено {c['verified_offers']}, без цитаты {c['unverified_offers']}",
        f"- токены модели: {report['usage']}, ${report['model_cost_usd']}",
        f"- стоимость: поиск ${report['search_cost_usd']}, загрузка ${report['fetch_cost_usd']}, "
        f"всего ${report['total_cost_usd']}",
        "",
        "## Запросы",
        "",
        "| запрос | откуда | результатов | движки | сбой |",
        "|---|---|---|---|---|",
    ]
    for q in report["queries"]:
        lines.append(
            f"| {q['query']} | {q['source']} | {q['results']} | "
            f"{', '.join(q.get('engines') or [])} | {q['error'] or ''} |"
        )
    lines += ["", "## Кандидаты", "", "| состояние | код | URL | предложений | причина |", "|---|---|---|---|---|"]
    for cand in report["candidates"]:
        if cand["state"] == "signal":
            continue
        lines.append(
            f"| {cand['state']} | {cand['code'] or ''} | {cand['url']} | "
            f"{len(cand.get('offers', []))} | {(cand.get('detail') or '').replace('|', '\\|')[:120]} |"
        )
    lines += [
        "",
        "## Сигналы лент без страницы",
        "",
        "| дата | издание | заголовок |",
        "|---|---|---|",
    ]
    for cand in report["candidates"]:
        if cand["state"] != "signal":
            continue
        lines.append(
            f"| {cand.get('published') or ''} | {cand.get('publisher') or ''} | "
            f"{(cand.get('title') or '').replace('|', '\\|')} |"
        )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
