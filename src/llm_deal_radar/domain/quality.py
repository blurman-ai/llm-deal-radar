"""Оценки качества: источник-привязка (модель, провайдер, источник оценки).

Сид — ручная выборка публичных сводок (LMArena-style, декабрь 2026); живой
сборщик оценок — отдельная задача. Модель без записи — группа «без оценки».
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class QualityRating:
    model_pattern: str
    score: float
    source: str


SEED_RATINGS: tuple[QualityRating, ...] = (
    QualityRating("swe-2.1", 78.0, "seed:lmsys-2026-12"),
    QualityRating("swe-2", 74.0, "seed:lmsys-2026-12"),
    QualityRating("claude-opus-4.5", 80.0, "seed:lmsys-2026-12"),
    QualityRating("claude-sonnet-4.5", 76.0, "seed:lmsys-2026-12"),
    QualityRating("gpt-5.2", 79.0, "seed:lmsys-2026-12"),
    QualityRating("gpt-5.1-codex", 77.0, "seed:lmsys-2026-12"),
    QualityRating("gemini-3-pro", 78.5, "seed:lmsys-2026-12"),
    QualityRating("gemini-3-flash", 72.0, "seed:lmsys-2026-12"),
    QualityRating("deepseek-v3.2", 73.0, "seed:lmsys-2026-12"),
    QualityRating("deepseek-r1", 71.0, "seed:lmsys-2026-12"),
    QualityRating("qwen3-coder", 70.0, "seed:lmsys-2026-12"),
    QualityRating("kimi-k2", 72.5, "seed:lmsys-2026-12"),
    QualityRating("glm-4.7", 69.0, "seed:lmsys-2026-12"),
    QualityRating("minimax-m2", 68.0, "seed:lmsys-2026-12"),
    QualityRating("llama-4-maverick", 66.0, "seed:lmsys-2026-12"),
    QualityRating("mistral-large-3", 70.5, "seed:lmsys-2026-12"),
    QualityRating("grok-4.1", 74.5, "seed:lmsys-2026-12"),
)


def identity_match(needle: str, pattern: str) -> bool:
    """Совпадение по концу имени с небуквенной границей — без наследования.

    openai/gpt-5.2 и zai-glm-4.7 — та же модель с пространством имён провайдера;
    gpt-5.2-codex-max — уже другая, оценку базовой не получает.
    """
    if not needle.endswith(pattern):
        return False
    if needle == pattern:
        return True
    boundary = needle[-len(pattern) - 1]
    return not boundary.isalnum()


def quality_for(model_id: str) -> QualityRating | None:
    needle = model_id.lower()
    best: QualityRating | None = None
    for rating in SEED_RATINGS:
        if identity_match(needle, rating.model_pattern) and (
            best is None or len(rating.model_pattern) > len(best.model_pattern)
        ):
            best = rating
    return best
