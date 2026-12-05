"""Ворота релевантности: исключения не публикуются и не извлекаются."""

from llm_deal_radar.domain.exclusions import is_excluded


def test_metabase_excluded() -> None:
    assert is_excluded("Metabase", "Metabase AI Service")
    assert is_excluded("metabase", "Open Source")


def test_llm_providers_not_excluded() -> None:
    assert not is_excluded("DeepSeek", "deepseek-chat")
    assert not is_excluded("Devin", "SWE-2.1")
