"""task-0015: бюджет проверяется до платного вызова, не после."""

import pytest

from llm_deal_radar.pipeline.pages import BudgetExceededError, RunBudget


def test_zero_budget_blocks_before_spend() -> None:
    budget = RunBudget(0.0)
    with pytest.raises(BudgetExceededError):
        budget.reserve(0.01)
    assert budget.spent_usd == 0.0, "ни цента не потрачено при нулевом бюджете"


def test_call_costlier_than_remainder_rejected_before_network() -> None:
    budget = RunBudget(0.05)
    budget.reserve(0.03)
    budget.settle(0.03, 0.03)
    with pytest.raises(BudgetExceededError):
        budget.reserve(0.03)  # остатка 0.02 не хватает на вызов за 0.03
    assert budget.reserved_usd == 0.0


def test_reservation_prevents_double_spend_of_same_remainder() -> None:
    budget = RunBudget(0.05)
    budget.reserve(0.03)
    with pytest.raises(BudgetExceededError):
        budget.reserve(0.03), "второй параллельный вызов не тратит тот же остаток"
    budget.settle(0.03, 0.02)
    budget.reserve(0.03)  # фактический остаток 0.03 — ровно хватает


def test_settle_releases_unused_reservation() -> None:
    budget = RunBudget(0.05)
    budget.reserve(0.04)
    budget.settle(0.04, 0.01)
    budget.reserve(0.04)
    assert budget.reserved_usd == 0.04
