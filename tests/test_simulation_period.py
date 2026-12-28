"""Tests for the simulation period stored in the household config."""

import dataclasses
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml

from household_planner import calendar
from household_planner.calendar import CalendarMonth, SimulationPeriod
from household_planner.config import (
    CURRENT_MONTH,
    ConfigError,
    ConfigSet,
    EventHousehold,
    EventSchema,
    load_config_set,
)
from household_planner.config_io import (
    event_household_from_mapping,
    event_household_to_mapping,
    write_config_set,
)
from household_planner.engine import run_simulation
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, Timing
from household_planner.events.scenario import load_scenarios, resolve_period, resolve_scenarios

SCHEMA = EventSchema(EventConfig, Timing, REGISTRY.config_types())
CONFIG = load_config_set(SCHEMA)
HOUSEHOLD = CONFIG.household
NOW = CalendarMonth(2031, 4)
PERIOD = SimulationPeriod(CalendarMonth(2030, 1), 120)


def _raw(**changes: Any) -> dict[str, Any]:
    """Return the example household mapping with some changes."""
    return event_household_to_mapping(HOUSEHOLD) | changes


def _load(raw: dict[str, Any]) -> EventHousehold:
    """Load a household mapping."""
    return event_household_from_mapping(raw, SCHEMA)


def test_example_period_is_pinned() -> None:
    """Check that the example starts in January 2030 and runs for 120 months."""
    assert resolve_period(HOUSEHOLD, current_month=NOW) == PERIOD
    assert PERIOD.end == CalendarMonth(2039, 12)


@pytest.mark.parametrize(
    ("start", "months", "end"),
    [
        (CalendarMonth(2030, 5), 1, CalendarMonth(2030, 5)),
        (CalendarMonth(2030, 12), 2, CalendarMonth(2031, 1)),
        (CalendarMonth(2030, 1), 600, CalendarMonth(2079, 12)),
    ],
)
def test_period_ends_on_its_last_month(
    start: CalendarMonth, months: int, end: CalendarMonth
) -> None:
    """Check that the end is the last simulated month and converts back to the length."""
    period = SimulationPeriod(start, months)

    assert period.end == end
    assert period.months_through(end) == months


def test_chosen_end_converts_to_a_length() -> None:
    """Check that another end month gives the matching length from the same start."""
    assert PERIOD.months_through(CalendarMonth(2030, 1)) == 1
    assert PERIOD.months_through(CalendarMonth(2031, 6)) == 18


@pytest.mark.parametrize(
    ("end", "message"),
    [
        (CalendarMonth(2029, 12), "the end must be 2030-01 or later"),
        (CalendarMonth(2080, 1), "the end must be 2079-12 or earlier"),
    ],
)
def test_end_outside_the_limits_is_rejected(end: CalendarMonth, message: str) -> None:
    """Check that an end before the start or beyond the longest run is rejected."""
    with pytest.raises(ConfigError, match=message) as caught:
        PERIOD.months_through(end)
    assert caught.value.key == "simulation_months"


def test_missing_period_uses_the_defaults() -> None:
    """Check that a file without a period starts in the current month for 120 months."""
    raw = _raw()
    del raw["start_month"], raw["simulation_months"]

    household = _load(raw)

    assert (household.start_month, household.simulation_months) == (CURRENT_MONTH, 120)
    assert resolve_period(household, current_month=NOW) == SimulationPeriod(NOW, 120)


def test_existing_file_without_a_length_loads_unchanged() -> None:
    """Check that a pinned start without a length keeps 120 months."""
    raw = _raw()
    del raw["simulation_months"]

    assert _load(raw) == HOUSEHOLD


def test_current_month_start_is_shared_by_every_scenario() -> None:
    """Check that every scenario of one resolution gets the same current-month period."""
    household = _load(_raw(start_month="current", simulation_months=24))

    scenarios = resolve_scenarios(household, current_month=NOW)

    assert len(scenarios) > 1
    for scenario in scenarios:
        assert scenario.period == SimulationPeriod(NOW, 24)
        assert scenario.calendar.start == NOW


def test_current_month_defaults_to_the_local_date(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that the local date is read once per resolution."""
    calls: list[date] = []

    class FixedDate(date):
        @classmethod
        def today(cls) -> date:
            calls.append(date(2032, 8, 15))
            return calls[-1]

    monkeypatch.setattr(calendar, "date", FixedDate)
    household = _load(_raw(start_month="current"))

    scenarios = resolve_scenarios(household)

    assert len(calls) == 1
    assert {s.period.start for s in scenarios} == {CalendarMonth(2032, 8)}


def test_load_scenarios_accepts_a_current_month(tmp_path: Path) -> None:
    """Check that loading a file can take a supplied current month."""
    path = tmp_path / "household.yaml"
    path.write_text(yaml.safe_dump(_raw(start_month="current")), encoding="utf-8")

    assert load_scenarios(path, current_month=NOW)[0].period.start == NOW


@pytest.mark.parametrize("months", [1, 600])
def test_length_limits_are_accepted(months: int) -> None:
    """Check that the shortest and longest lengths load."""
    assert _load(_raw(simulation_months=months)).simulation_months == months


@pytest.mark.parametrize("value", [0, -1, 601, 12.0, 1.5, True, None, "12"])
def test_invalid_length_raises(value: object) -> None:
    """Check that an invalid length raises a located error."""
    with pytest.raises(ConfigError, match="simulation_months: must be") as caught:
        _load(_raw(simulation_months=value))
    assert caught.value.key == "simulation_months"


def test_resolution_checks_the_length() -> None:
    """Check that an invalid length set in memory is rejected when resolving."""
    with pytest.raises(ConfigError) as caught:
        resolve_scenarios(dataclasses.replace(HOUSEHOLD, simulation_months=0))
    assert caught.value.key == "simulation_months"


@pytest.mark.parametrize(
    ("changes", "key"),
    [
        ({"simulation_months": 60}, "simulation_months"),
        ({"overrides": [{"key": "simulation_months", "value": 60}]}, "overrides[0].key"),
    ],
)
def test_length_cannot_change_per_scenario(changes: dict[str, Any], key: str) -> None:
    """Check that a scenario cannot set or override the length."""
    raw = _raw()
    raw["scenarios"][0].update(changes)

    with pytest.raises(ConfigError) as caught:
        resolve_scenarios(_load(raw))
    assert (caught.value.scenario, caught.value.key) == (raw["scenarios"][0]["name"], key)


def test_engine_uses_the_scenario_length_unless_given_one() -> None:
    """Check that the engine defaults to the scenario's length and explicit months win."""
    scenario = resolve_scenarios(_load(_raw(simulation_months=132)))[0]
    market = CONFIG.market

    default = run_simulation(scenario, market, n_paths=20)
    longer = run_simulation(scenario, market, n_paths=20, months=132)
    shorter = run_simulation(scenario, market, n_paths=20, months=120)

    assert default == longer
    assert shorter != longer
    assert shorter == run_simulation(resolve_scenarios(HOUSEHOLD)[0], market, n_paths=20)


def test_export_keeps_the_period(tmp_path: Path) -> None:
    """Check that export keeps a current-month start and the length."""
    household = _load(_raw(start_month="current", simulation_months=36))
    config = ConfigSet(household, CONFIG.market)

    path, _ = write_config_set(config, tmp_path)

    saved = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert (saved["start_month"], saved["simulation_months"]) == ("current", 36)
    assert load_config_set(SCHEMA, tmp_path) == config
