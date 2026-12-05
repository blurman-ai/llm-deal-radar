"""task-0012: FREE_UNLIMITED только при подтверждении, иначе честное понижение."""

from llm_deal_radar.web.catalog import unlimited_confidence


def obs(metric: str, value: str, text: str, confidence: str) -> dict[str, str]:
    return {
        "metric": metric,
        "value": value,
        "value_text": text,
        "confidence": confidence,
        "limit_kind": "hard",
    }


def test_unverified_unlimited_not_confirmed() -> None:
    assert unlimited_confidence(True, []) == "unverified", "заявка без наблюдений — не полка"


def test_contradicting_quota_downgrades() -> None:
    observations = [obs("rpd", "20", "", "official")]
    assert unlimited_confidence(True, observations) == "contradicted"


def test_official_unlimited_confirmed() -> None:
    observations = [obs("fair_use", "", "unlimited usage", "official")]
    assert unlimited_confidence(True, observations) == "confirmed"


def test_reported_unlimited_is_weak() -> None:
    observations = [obs("fair_use", "", "unlimited", "reported")]
    assert unlimited_confidence(True, observations) in {"confirmed", "unverified"}
