"""Smoke tests for the simulation engine."""

import dataclasses
import math

import pytest

from household_planner.config import load_config_set
from household_planner.engine import run_10y_sim
from household_planner.result import SimulationResult

OUTPUTS = {
    "y10_liq",
    "y10_pen",
    "y10_jisa",
    "y10_p10",
    "y10_p50",
    "y10_p90",
    "age6_house",
    "age7_house",
    "age9_house",
    "p_under_85",
    "pmt_p50",
    "crunch_pct",
}


@pytest.mark.parametrize("index", range(4))
def test_engine_returns_all_outputs(index: int) -> None:
    """Check that each example scenario returns the 12 outputs as finite numbers."""
    config = load_config_set()
    scenario = config.household.scenarios[index]

    result = run_10y_sim(config.household, scenario, config.market, n_paths=20)

    assert isinstance(result, SimulationResult)
    values = dataclasses.asdict(result)
    assert values.pop("name") == scenario.name
    assert set(values) == OUTPUTS
    for key, value in values.items():
        assert math.isfinite(value), key


def test_engine_is_deterministic() -> None:
    """Check that the same inputs and seed give identical outputs."""
    config = load_config_set()
    args = (config.household, config.household.scenarios[0], config.market)

    first = run_10y_sim(*args, n_paths=20, seed=7)
    second = run_10y_sim(*args, n_paths=20, seed=7)

    assert first == second


def test_engine_rejects_report_month_outside_horizon() -> None:
    """Check that a report month beyond the simulated months raises a clear error."""
    config = load_config_set()

    with pytest.raises(ValueError, match="report months"):
        run_10y_sim(
            config.household, config.household.scenarios[0], config.market, n_paths=5, months=12
        )
