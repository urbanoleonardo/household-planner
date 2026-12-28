"""Tests for the typed simulation result."""

import dataclasses

import pytest

from household_planner.result import OUTPUT_BASIS, OutputBasis, SimulationResult

WEALTH = ("y10_liq", "y10_pen", "y10_jisa", "y10_p10", "y10_p50", "y10_p90")
HOUSING = ("p_under_85", "pmt_p50", "age6_house", "age7_house", "age9_house")


def _result() -> SimulationResult:
    """Return a result with invented values and no housing outputs."""
    return SimulationResult(name="Example", crunch_pct=1.5, **dict.fromkeys(WEALTH, 1000))


def test_result_keeps_existing_output_names() -> None:
    """Check that the result has the scenario name and the 12 existing outputs."""
    names = [f.name for f in dataclasses.fields(SimulationResult)]

    assert names[0] == "name"
    optional = ("monthly", "per_path", "market_paths")
    assert set(names[1:]) == {*WEALTH, "crunch_pct", *HOUSING, *optional}


def test_every_output_has_a_basis() -> None:
    """Check that each output is labeled as nominal, today's money, or a percentage."""
    outputs = {f.name for f in dataclasses.fields(SimulationResult)} - {
        "name",
        "monthly",
        "per_path",
        "market_paths",
    }

    assert set(OUTPUT_BASIS) == outputs
    assert all(isinstance(basis, OutputBasis) for basis in OUTPUT_BASIS.values())
    assert OUTPUT_BASIS["y10_p50"] is OutputBasis.TODAYS_MONEY
    assert OUTPUT_BASIS["pmt_p50"] is OutputBasis.NOMINAL
    assert OUTPUT_BASIS["p_under_85"] is OutputBasis.PERCENTAGE
    assert OUTPUT_BASIS["crunch_pct"] is OutputBasis.PERCENTAGE


def test_housing_outputs_can_be_empty() -> None:
    """Check that housing outputs default to empty."""
    result = _result()

    for name in HOUSING:
        assert getattr(result, name) is None, name


def test_result_is_frozen() -> None:
    """Check that a result cannot be changed."""
    with pytest.raises(dataclasses.FrozenInstanceError):
        _result().y10_p50 = 0
