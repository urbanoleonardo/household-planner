"""Smoke tests for the simulation engine."""

import dataclasses
import math

import pytest

from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    MarketPriors,
    load_market_priors,
)
from household_planner.engine import run_10y_sim
from household_planner.events.scenario import ResolvedScenario, load_scenarios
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


SCENARIOS: tuple[ResolvedScenario, ...] = load_scenarios(
    DEFAULT_CONFIG_FOLDER / "example_household.yaml"
)
MARKET: MarketPriors = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")


@pytest.mark.parametrize("index", range(4))
def test_engine_returns_all_outputs(index: int) -> None:
    """Check that each example scenario returns the 12 outputs as finite numbers."""
    scenario = SCENARIOS[index]

    result = run_10y_sim(scenario, MARKET, n_paths=20)

    assert isinstance(result, SimulationResult)
    values = dataclasses.asdict(result)
    assert values.pop("name") == scenario.name
    assert set(values) == OUTPUTS
    for key, value in values.items():
        assert math.isfinite(value), key


def test_engine_is_deterministic() -> None:
    """Check that the same inputs and seed give identical outputs."""
    first = run_10y_sim(SCENARIOS[0], MARKET, n_paths=20, seed=7)
    second = run_10y_sim(SCENARIOS[0], MARKET, n_paths=20, seed=7)

    assert first == second


def test_engine_rejects_events_outside_horizon() -> None:
    """Check that events beyond the simulated months raise a located error."""
    with pytest.raises(ConfigError, match="outside the horizon") as caught:
        run_10y_sim(SCENARIOS[0], MARKET, n_paths=5, months=12)

    assert caught.value.scenario == SCENARIOS[0].name


def test_engine_requires_a_country_event() -> None:
    """Check that a scenario without a country event is rejected."""
    scenario = SCENARIOS[0]
    events = tuple(event for event in scenario.events if event.type != "country")

    with pytest.raises(ConfigError, match="country event is required"):
        run_10y_sim(dataclasses.replace(scenario, events=events), MARKET, n_paths=5)
