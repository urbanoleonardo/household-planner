"""Tests for validation of run and config inputs."""

import dataclasses
from pathlib import Path
from typing import Any

import pytest
import yaml

from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    check_market_priors,
    check_starting_household,
    load_market_priors,
)
from household_planner.engine import run_simulation
from household_planner.events import REGISTRY
from household_planner.events.scenario import ResolvedScenario, load_scenarios

MARKET_PATH = DEFAULT_CONFIG_FOLDER / "example_market.yaml"
MARKET = load_market_priors(MARKET_PATH)
SCENARIO = load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")[0]


def _changed(event_id: str, path: str, value: Any) -> ResolvedScenario:
    """Return the example scenario with one event value changed."""
    events = []
    for event in SCENARIO.events:
        if event.id == event_id:
            config = event.config
            outer, _, inner = path.partition(".")
            if inner:
                nested = dataclasses.replace(getattr(config, outer), **{inner: value})
                config = dataclasses.replace(config, **{outer: nested})
            else:
                config = dataclasses.replace(config, **{outer: value})
            event = dataclasses.replace(event, config=config)
        events.append(event)
    return dataclasses.replace(SCENARIO, events=tuple(events))


@pytest.mark.parametrize(
    ("settings", "key"),
    [
        ({"n_paths": 0}, "n_paths"),
        ({"n_paths": -5}, "n_paths"),
        ({"months": 0}, "months"),
        ({"seed": None}, "seed"),
        ({"seed": -1}, "seed"),
    ],
)
def test_invalid_run_settings_are_rejected(settings: dict[str, Any], key: str) -> None:
    """Check that invalid path counts, horizons, and seeds are rejected."""
    with pytest.raises(ConfigError, match=key) as caught:
        run_simulation(SCENARIO, MARKET, **({"n_paths": 2} | settings))

    assert (caught.value.scenario, caught.value.key) == (SCENARIO.name, key)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("cpi_std", -0.01),
        ("isa_return_std", -0.1),
        ("macro_correlation", 1.5),
        ("macro_correlation", -1.1),
        ("cpi_bounds", (0.08, 0.01)),
        ("isa_tail_df", 2),
        ("min_remaining_term_months", 0),
        ("weeks_per_month", 0.0),
        ("mortgage_rate_triangle", (0.05, 0.04, 0.06)),
    ],
)
def test_invalid_market_values_are_rejected(key: str, value: Any) -> None:
    """Check that out-of-range market assumptions are rejected before a run."""
    with pytest.raises(ConfigError, match=key) as caught:
        run_simulation(SCENARIO, dataclasses.replace(MARKET, **{key: value}), n_paths=2)

    assert (caught.value.scenario, caught.value.key) == (SCENARIO.name, key)


def test_market_file_values_are_checked_on_load(tmp_path: Path) -> None:
    """Check that loading a market file rejects an out-of-range value."""
    raw = yaml.safe_load(MARKET_PATH.read_text(encoding="utf-8")) | {"macro_correlation": 2.0}
    path = tmp_path / "market.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")

    with pytest.raises(ConfigError, match="macro_correlation: must be between -1 and 1"):
        load_market_priors(path)
    check_market_priors(MARKET)


@pytest.mark.parametrize(
    ("section", "key", "value"),
    [
        ("mortgage", "remaining_months", 0),
        ("estate_charge", "annual_reset_month", 12),
        ("spending", "living_noise_std_gbp", -1.0),
        ("spending", "shock_max_gbp", 10.0),
        ("starting_balances", "cash_gbp", -1.0),
    ],
)
def test_invalid_household_values_are_rejected(section: str, key: str, value: Any) -> None:
    """Check that out-of-range starting household values are rejected."""
    household = SCENARIO.household
    changed = dataclasses.replace(getattr(household, section), **{key: value})
    household = dataclasses.replace(household, **{section: changed})

    with pytest.raises(ConfigError) as caught:
        check_starting_household(household, "household", SCENARIO.name)

    assert (caught.value.scenario, caught.value.key) == (SCENARIO.name, f"{section}.{key}")


@pytest.mark.parametrize(
    ("event_id", "path", "value"),
    [
        ("primary_job", "salary_growth_std", -0.01),
        ("primary_job", "bonus_std", -0.01),
        ("primary_job", "bonus_month_of_year", 12),
        ("primary_job", "employee_pension_pct", 1.5),
        ("primary_job", "rsu_vest_years", 0),
        ("primary_job", "income_cap.cap_gbp", -1.0),
        ("child_1", "savings_monthly_gbp", -10.0),
        ("home", "remortgage.interval_months", 0),
        ("home", "remortgage.target_ltv", 1.2),
        ("home", "goal.mortgage_term_months", 0),
        ("holiday", "monthly_gbp", -5.0),
        ("savings_pot", "target_gbp", -1.0),
    ],
)
def test_primitives_reject_invalid_values(event_id: str, path: str, value: Any) -> None:
    """Check that each primitive rejects its own out-of-range values with a located error."""
    with pytest.raises(ConfigError) as caught:
        _changed(event_id, path, value).view(120)

    error = caught.value
    assert (error.scenario, error.event_id, error.key) == (
        SCENARIO.name,
        event_id,
        f"config.{path}",
    )


def test_primitive_validation_records_location_directly() -> None:
    """Check that a primitive's own validation sets the error fields."""
    view = SCENARIO.view(120)
    event = next(e for e in view.events if e.id == "holiday")
    bad = dataclasses.replace(event, config=dataclasses.replace(event.config, monthly_gbp=-1.0))

    with pytest.raises(ConfigError) as caught:
        REGISTRY.get("spending_goal").validate(bad, view)

    assert caught.value.event_id == "holiday"
