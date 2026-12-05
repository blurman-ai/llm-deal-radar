"""Критерии приёмки канона task-0012 для сверки наблюдений лимитов."""

from llm_deal_radar.domain import LimitConfidence
from llm_deal_radar.domain.limit_reconcile import dedupe_reprints, group_confidence


def obs(value: float, url: str, excerpt: str, confidence: str = "reported") -> dict:
    return {
        "value": value,
        "source_url": url,
        "excerpt": excerpt,
        "confidence": confidence,
    }


def test_single_user_report_is_reported() -> None:
    group = [obs(20, "https://reddit.com/r/x/comments/abc/t", "20 requests per day")]
    assert group_confidence(group) == LimitConfidence.REPORTED


def test_two_independent_reports_corroborated() -> None:
    group = [
        obs(20, "https://reddit.com/r/x/comments/abc/t", "20 requests per day"),
        obs(20, "https://github.com/user/repo/issues/5", "20 rpd cap hit"),
    ]
    assert group_confidence(group) == LimitConfidence.CORROBORATED


def test_reprint_is_not_second_confirmation() -> None:
    group = [
        obs(20, "https://reddit.com/r/x/comments/abc/t", "20 requests per day"),
        obs(20, "https://blog.example.com/news", "20 requests per day"),
    ]
    assert group_confidence(group) != LimitConfidence.CORROBORATED


def test_same_thread_different_urls_is_one_source() -> None:
    group = [
        obs(20, "https://reddit.com/r/x/comments/abc/t", "quote one"),
        obs(20, "https://reddit.com/r/x/comments/abc/t/comment1", "quote two"),
    ]
    assert len(dedupe_reprints(group)) == 1


def test_conflicting_reports_kept_as_conflict() -> None:
    group = [
        obs(20, "https://reddit.com/r/x/comments/abc/t", "twenty"),
        obs(50, "https://github.com/user/repo/issues/5", "fifty"),
    ]
    assert group_confidence(group) == LimitConfidence.CONFLICTING


def test_official_alone_is_official() -> None:
    group = [obs(1000, "https://docs.example.com/limits", "1000 requests per day", "official")]
    assert group_confidence(group) == LimitConfidence.OFFICIAL


def test_empty_is_unknown() -> None:
    assert group_confidence([]) == LimitConfidence.UNKNOWN
