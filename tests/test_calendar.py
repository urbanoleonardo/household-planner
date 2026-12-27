"""Tests for the calendar and the household start month."""

import dataclasses
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml

from household_planner.calendar import Calendar, CalendarMonth
from household_planner.config import ConfigError, EventSchema, load_event_household
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, Timing
from household_planner.events.scenario import load_scenarios, resolve_scenarios

CONFIGS = Path(__file__).resolve().parents[1] / "configs"
EXAMPLE_PATH = CONFIGS / "example_household.yaml"
SCHEMA = EventSchema(EventConfig, Timing, REGISTRY.config_types())
CALENDAR = Calendar(CalendarMonth(2030, 5))


def _example_raw() -> dict[str, Any]:
    """Return the example household file as a plain mapping."""
    return yaml.safe_load(EXAMPLE_PATH.read_text(encoding="utf-8"))


def _write(path: Path, content: Any) -> Path:
    """Write content to a YAML file and return its path."""
    path.write_text(yaml.safe_dump(content), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("offset", "expected"),
    [
        (0, CalendarMonth(2030, 5)),
        (7, CalendarMonth(2030, 12)),
        (8, CalendarMonth(2031, 1)),
        (-1, CalendarMonth(2030, 4)),
        (-5, CalendarMonth(2029, 12)),
        (-17, CalendarMonth(2028, 12)),
        (119, CalendarMonth(2040, 4)),
        (120, CalendarMonth(2040, 5)),
        (300, CalendarMonth(2055, 5)),
    ],
)
def test_converts_offsets_to_months_and_back(offset: int, expected: CalendarMonth) -> None:
    """Check conversion in both directions, before the start and after the horizon."""
    assert CALENDAR.month_at(offset) == expected
    assert CALENDAR.offset_of(expected) == offset


def test_calendar_month_is_ordered_and_printable() -> None:
    """Check that calendar months sort in time order and print as YYYY-MM."""
    assert CalendarMonth(2030, 12) < CalendarMonth(2031, 1)
    assert str(CalendarMonth(2030, 5)) == "2030-05"


@pytest.mark.parametrize(("year", "month"), [(2030, 0), (2030, 13), (2030.5, 1), (2030, True)])
def test_invalid_calendar_month_raises(year: Any, month: Any) -> None:
    """Check that an invalid calendar month is rejected."""
    with pytest.raises((TypeError, ValueError)):
        CalendarMonth(year, month)


def test_non_integer_offset_raises() -> None:
    """Check that an offset must be a whole number of months."""
    with pytest.raises(TypeError, match="offset must be an integer"):
        CALENDAR.month_at(1.5)


def test_every_scenario_carries_the_shared_calendar() -> None:
    """Check that each resolved scenario carries the calendar of the start month."""
    config = load_event_household(EXAMPLE_PATH, SCHEMA)
    scenarios = resolve_scenarios(config)

    assert config.start_month == "2030-01"
    assert len(scenarios) > 1
    assert all(s.calendar == Calendar(CalendarMonth(2030, 1)) for s in scenarios)


def test_unquoted_start_month_loads(tmp_path: Path) -> None:
    """Check that YAML reads an unquoted start month as text."""
    text = EXAMPLE_PATH.read_text(encoding="utf-8").replace('"2030-01"', "2031-06")
    path = tmp_path / "household.yaml"
    path.write_text(text, encoding="utf-8")

    assert load_scenarios(path)[0].calendar.start == CalendarMonth(2031, 6)


def test_missing_start_month_raises(tmp_path: Path) -> None:
    """Check that a missing start month raises a located error."""
    raw = _example_raw()
    del raw["start_month"]

    with pytest.raises(ConfigError, match="start_month: missing required key") as caught:
        load_scenarios(_write(tmp_path / "household.yaml", raw))
    assert caught.value.key == "start_month"


@pytest.mark.parametrize(
    "value",
    [
        None,
        2030,
        "",
        "2030",
        "2030-1",
        "2030-00",
        "2030-13",
        "0000-01",
        "2030-01-01",
        " 2030-01",
        "2030-01\n",
        date(2030, 1, 1),
        {"year": 2030, "month": 1},
    ],
)
def test_invalid_start_month_raises(tmp_path: Path, value: object) -> None:
    """Check that an invalid start month raises a located error."""
    path = _write(tmp_path / "household.yaml", _example_raw() | {"start_month": value})

    with pytest.raises(ConfigError, match="start_month: must be a month") as caught:
        load_scenarios(path)
    assert caught.value.key == "start_month"


def test_resolution_checks_the_start_month() -> None:
    """Check that an invalid start month set in memory is rejected when resolving."""
    config = dataclasses.replace(load_event_household(EXAMPLE_PATH, SCHEMA), start_month="soon")

    with pytest.raises(ConfigError) as caught:
        resolve_scenarios(config)
    assert caught.value.key == "start_month"


@pytest.mark.parametrize(
    ("changes", "key"),
    [
        ({"start_month": "2031-01"}, "start_month"),
        ({"overrides": [{"key": "start_month", "value": "2031-01"}]}, "overrides[0].key"),
        ({"overrides": [{"key": "start_month.year", "value": 2031}]}, "overrides[0].key"),
    ],
)
def test_start_month_cannot_change_per_scenario(
    tmp_path: Path, changes: dict[str, Any], key: str
) -> None:
    """Check that a scenario cannot set or override the start month."""
    raw = _example_raw()
    raw["scenarios"][0].update(changes)

    with pytest.raises(ConfigError) as caught:
        load_scenarios(_write(tmp_path / "household.yaml", raw))
    assert (caught.value.scenario, caught.value.key) == (raw["scenarios"][0]["name"], key)


def test_start_month_leaves_simulation_offsets_unchanged(tmp_path: Path) -> None:
    """Check that moving the start month keeps the configured simulation offsets."""
    raw = _example_raw()
    path = _write(tmp_path / "household.yaml", raw | {"start_month": "2030-07"})
    before = load_scenarios(EXAMPLE_PATH)[0]
    after = load_scenarios(path)[0]

    assert before.calendar != after.calendar
    assert after.household == before.household
    assert after.events == before.events
    reset = after.household.estate_charge.annual_reset_month
    assert reset == raw["estate_charge"]["annual_reset_month"]
    assert after.calendar.offset_of(after.calendar.month_at(reset)) == reset
