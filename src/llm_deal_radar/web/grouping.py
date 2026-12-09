"""Группировка витрины: провайдер → модели, дубли одной модели — одна строка.

Только чтение: ключи предложений и данные не меняются, склейка — для глаза.
Как узнаются провайдер и модель — `domain.naming`.
"""

from collections import Counter
from dataclasses import dataclass

from llm_deal_radar.domain.naming import model_key, provider_key
from llm_deal_radar.web.catalog import OfferRow

GROUP_RANK = {"unlimited": 0, "free": 1, "paid": 2}


@dataclass(frozen=True)
class ModelGroup:
    main: OfferRow
    variants: tuple[OfferRow, ...]
    limits: str
    limits_community: bool


@dataclass(frozen=True)
class ProviderGroup:
    key: str
    name: str
    models: tuple[ModelGroup, ...]
    type_counts: tuple[tuple[str, int], ...]
    limits: str
    free_models: int
    unlimited: bool


def matches(row: OfferRow, query: str) -> bool:
    """Все слова запроса есть в провайдере, модели или продукте."""
    haystack = f"{row.provider} {row.model_id} {row.product_name}".lower()
    return all(word in haystack for word in query.lower().split())


def _representative_rank(row: OfferRow) -> tuple[bool, bool, bool, str]:
    official = row.evidence_official
    return (bool(row.limits_compact), official, bool(row.community_limits), row.checked_at)


def _model_group(rows: list[OfferRow]) -> ModelGroup:
    ordered = sorted(rows, key=_representative_rank, reverse=True)
    verified = next((row.limits_compact for row in ordered if row.limits_compact), "")
    community = next((row.community_limits for row in ordered if row.community_limits), "")
    return ModelGroup(
        main=ordered[0],
        variants=tuple(ordered[1:]),
        limits=verified or community,
        limits_community=not verified and bool(community),
    )


def _provider_group(key: str, rows: list[OfferRow]) -> ProviderGroup:
    by_model: dict[tuple[str, str], list[OfferRow]] = {}
    for row in rows:
        by_model.setdefault((model_key(row.model_id), row.offer_type), []).append(row)
    models = sorted(
        (_model_group(group) for group in by_model.values()),
        key=lambda m: (GROUP_RANK.get(m.main.group_key, 3), not m.limits, m.main.model_id.lower()),
    )
    names = Counter(row.provider for row in rows if "," not in row.provider)
    limits = Counter(m.limits for m in models if m.limits)
    return ProviderGroup(
        key=key,
        name=names.most_common(1)[0][0] if names else rows[0].provider,
        models=tuple(models),
        type_counts=tuple(Counter(m.main.offer_type for m in models).most_common()),
        limits=limits.most_common(1)[0][0] if limits else "",
        free_models=sum(1 for m in models if m.main.group_key in {"free", "unlimited"}),
        unlimited=any(m.main.group_key == "unlimited" for m in models),
    )


def group_rows(rows: list[OfferRow]) -> list[ProviderGroup]:
    """Провайдеры с безлимитом и большим числом бесплатных моделей — выше."""
    by_provider: dict[str, list[OfferRow]] = {}
    for row in rows:
        by_provider.setdefault(provider_key(row.provider), []).append(row)
    groups = [_provider_group(key, group) for key, group in by_provider.items()]
    return sorted(groups, key=lambda g: (not g.unlimited, -g.free_models, -len(g.models), g.key))
