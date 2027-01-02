"""Smoke tests for the simulation engine."""

import dataclasses
import math
from typing import Any

import pytest

from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    MarketPriors,
    load_market_priors,
)
from household_planner.engine import run_simulation
from household_planner.events.base import EventConfig, Timing
from household_planner.events.scenario import ResolvedScenario, load_scenarios
from household_planner.result import SimulationResult
from tests.example_fixture import EARLIER_EXAMPLE

OUTPUTS = {
    "end_liquid",
    "end_pension",
    "end_home_equity",
    "end_child_savings",
    "end_wealth_p10",
    "end_wealth_p50",
    "end_wealth_p90",
    "home_budget_1",
    "home_budget_2",
    "home_budget_3",
    "ltv_within_threshold_pct",
    "remortgage_payment_p50",
    "low_cash_pct",
    "could_not_buy_pct",
}


SCENARIOS: tuple[ResolvedScenario, ...] = load_scenarios(EARLIER_EXAMPLE)
MARKET: MarketPriors = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")


@pytest.mark.parametrize("index", range(4))
def test_engine_returns_all_outputs(index: int) -> None:
    """Check that each example scenario returns the summary outputs as finite numbers."""
    scenario = SCENARIOS[index]

    result = run_simulation(scenario, MARKET, n_paths=20)

    assert isinstance(result, SimulationResult)
    values = dataclasses.asdict(result)
    assert values.pop("name") == scenario.name
    assert values.pop("monthly") is None
    assert values.pop("per_path") is None
    assert values.pop("market_paths") is None
    members = values.pop("members")
    savings = values.pop("savings")
    assert members and savings is not None
    assert values.pop("unpaid") is not None
    assert values.pop("home_prices") == ()
    assert set(values) == OUTPUTS
    later = {"home_budget_1", "home_budget_2", "home_budget_3", "could_not_buy_pct"}
    for key, value in values.items():
        if key in later:
            assert value is None, key
        else:
            assert math.isfinite(value), key

    longer = run_simulation(scenario, MARKET, n_paths=20, months=120)
    for key in later:
        assert math.isfinite(getattr(longer, key)), key


def test_engine_is_deterministic() -> None:
    """Check that the same inputs and seed give identical outputs."""
    first = run_simulation(SCENARIOS[0], MARKET, n_paths=20, seed=7)
    second = run_simulation(SCENARIOS[0], MARKET, n_paths=20, seed=7)

    assert first == second


@pytest.mark.parametrize("months", [1, 12, 240])
@pytest.mark.parametrize("index", range(4))
def test_engine_runs_other_lengths(index: int, months: int) -> None:
    """Check that each example scenario runs for short and long simulations."""
    result = run_simulation(SCENARIOS[index], MARKET, n_paths=10, months=months)

    assert math.isfinite(result.end_wealth_p50)
    assert (result.ltv_within_threshold_pct is None) == (months < 240)


def _later(event: EventConfig[Any], start: int) -> EventConfig[Any]:
    """Return a copy of an event that starts in a later month."""
    late = dataclasses.replace(event, id=f"late_{event.id}", timing=Timing(start, None))
    if late.type == "new_home":
        late = dataclasses.replace(late, config=dataclasses.replace(late.config, earlier_checks=()))
    return _with_caps(late, start=start, end=None)


def _with_caps(event: EventConfig[Any], **months: int | None) -> EventConfig[Any]:
    """Return an event with its income caps moved to the given months."""
    if event.type != "child":
        return event
    caps = tuple(dataclasses.replace(cap, **months) for cap in event.config.income_caps)
    return dataclasses.replace(event, config=dataclasses.replace(event.config, income_caps=caps))


def test_events_after_the_horizon_change_no_output() -> None:
    """Check that events starting after the simulated months leave every output unchanged."""
    months = 24
    scenario = SCENARIOS[0]
    events = tuple(
        dataclasses.replace(e, timing=Timing(e.timing.start, months)) if e.type == "job" else e
        for e in scenario.events
        if e.type != "new_home"
    )
    events = tuple(_with_caps(e, end=months) for e in events)
    base = dataclasses.replace(scenario, events=events)
    late = tuple(_later(e, months) for e in scenario.events)
    extended = dataclasses.replace(scenario, events=(*events, *late))

    assert run_simulation(extended, MARKET, n_paths=20, months=months) == run_simulation(
        base, MARKET, n_paths=20, months=months
    )


def test_events_after_the_horizon_are_validated() -> None:
    """Check that an invalid event after the simulated months is still rejected."""
    scenario = SCENARIOS[0]
    child = next(e for e in scenario.events if e.type == "child")
    late = _later(child, 200)
    late = dataclasses.replace(
        late, config=dataclasses.replace(child.config, savings_monthly_gbp=-1.0)
    )

    with pytest.raises(ConfigError) as caught:
        run_simulation(
            dataclasses.replace(scenario, events=(*scenario.events, late)), MARKET, n_paths=5
        )
    assert (caught.value.scenario, caught.value.event_id) == (scenario.name, late.id)


def test_engine_rejects_an_unknown_country() -> None:
    """Check that a scenario with an unknown country is rejected."""
    scenario = SCENARIOS[0]
    household = dataclasses.replace(scenario.household, country="fr")

    with pytest.raises(ConfigError, match="unknown country 'fr'"):
        run_simulation(dataclasses.replace(scenario, household=household), MARKET, n_paths=5)
