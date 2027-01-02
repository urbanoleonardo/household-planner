"""Tests for the typed simulation result."""

import dataclasses

import pytest

from household_planner.result import OUTPUT_BASIS, OutputBasis, SimulationResult

WEALTH = (
    "end_liquid",
    "end_pension",
    "end_home_equity",
    "end_child_savings",
    "end_wealth_p10",
    "end_wealth_p50",
    "end_wealth_p90",
)
HOUSING = (
    "ltv_within_threshold_pct",
    "remortgage_payment_p50",
    "home_budget_1",
    "home_budget_2",
    "home_budget_3",
    "could_not_buy_pct",
)


def _result() -> SimulationResult:
    """Return a result with invented values and no housing outputs."""
    return SimulationResult(name="Example", low_cash_pct=1.5, **dict.fromkeys(WEALTH, 1000))


def test_result_keeps_existing_output_names() -> None:
    """Check that the result has the scenario name and the summary outputs."""
    names = [f.name for f in dataclasses.fields(SimulationResult)]

    assert names[0] == "name"
    optional = ("monthly", "per_path", "market_paths")
    reporting = ("members", "savings", "unpaid", "home_prices")
    assert set(names[1:]) == {*WEALTH, "low_cash_pct", *HOUSING, *optional, *reporting}


def test_every_output_has_a_basis() -> None:
    """Check that each output is labeled as nominal, today's money, or a percentage."""
    outputs = {f.name for f in dataclasses.fields(SimulationResult)} - {
        "name",
        "monthly",
        "per_path",
        "market_paths",
        "members",
        "savings",
        "unpaid",
        "home_prices",
    }

    assert set(OUTPUT_BASIS) == outputs
    assert all(isinstance(basis, OutputBasis) for basis in OUTPUT_BASIS.values())
    assert OUTPUT_BASIS["end_wealth_p50"] is OutputBasis.TODAYS_MONEY
    assert OUTPUT_BASIS["remortgage_payment_p50"] is OutputBasis.NOMINAL
    assert OUTPUT_BASIS["ltv_within_threshold_pct"] is OutputBasis.PERCENTAGE
    assert OUTPUT_BASIS["low_cash_pct"] is OutputBasis.PERCENTAGE


def test_housing_outputs_can_be_empty() -> None:
    """Check that housing outputs default to empty."""
    result = _result()

    for name in HOUSING:
        assert getattr(result, name) is None, name


def test_result_is_frozen() -> None:
    """Check that a result cannot be changed."""
    with pytest.raises(dataclasses.FrozenInstanceError):
        _result().end_wealth_p50 = 0
