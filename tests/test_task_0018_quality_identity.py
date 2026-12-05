"""task-0018: оценка качества — по точной идентичности модели, не подстроке."""

from llm_deal_radar.domain.quality import quality_for


def test_variant_does_not_inherit_base_score() -> None:
    rating = quality_for("gpt-5.2-codex-max")
    if rating is not None:
        assert rating.model_pattern != "gpt-5.2", "вариант не наследует оценку базовой модели"


def test_exact_id_matches() -> None:
    rating = quality_for("openai/gpt-5.2")
    assert rating is not None and rating.score == 79.0


def test_close_version_not_confused() -> None:
    rating = quality_for("swe-2.1")
    assert rating is not None and rating.score == 78.0
    rating2 = quality_for("swe-2")
    assert rating2 is not None and rating2.score == 74.0


def test_unknown_model_no_score() -> None:
    assert quality_for("totally-unknown-model-9000") is None


def test_size_variant_not_confused() -> None:
    assert quality_for("gemma-4-26b-a4b-it") is None or quality_for(
        "gemma-4-26b-a4b-it"
    ) is not quality_for("llama-4-maverick")
