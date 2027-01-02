"""Tests for storing rent housing in the starting setup."""

from pathlib import Path
from typing import Any

import pytest
import yaml

from household_planner.config import (
    ConfigError,
    EventSchema,
    RentConfig,
    load_event_household,
)
from household_planner.config_io import event_household_from_mapping, event_household_to_mapping
from household_planner.config_migration import migrate_household
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, Timing
from household_planner.events.scenario import resolve_scenarios
from tests.example_fixture import EARLIER_EXAMPLE

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_PATH = EARLIER_EXAMPLE
SCHEMA = EventSchema(EventConfig, Timing, REGISTRY.config_types())
RENT = {"monthly_gbp": 1400.0}


def _example_raw() -> dict[str, Any]:
    """Return the example household file as a plain mapping."""
    return yaml.safe_load(EXAMPLE_PATH.read_text(encoding="utf-8"))


def _rent_raw() -> dict[str, Any]:
    """Return the example with rent in place of the mortgage."""
    raw = _example_raw()
    del raw["mortgage"]
    raw["rent"] = dict(RENT)
    return raw


def _write(path: Path, content: Any) -> Path:
    """Write content to a YAML file and return its path."""
    path.write_text(yaml.safe_dump(content), encoding="utf-8")
    return path


def test_example_stays_a_mortgage_household() -> None:
    """Check that the synthetic example still loads as a mortgage household."""
    household = load_event_household(EXAMPLE_PATH, SCHEMA).household

    assert household.rent is None
    assert household.mortgage is not None
    assert household.mortgage.purchase_price_gbp == 272_566.0
    assert household.mortgage.monthly_payment_gbp == 931.06


def test_rent_household_loads_without_mortgage_fields(tmp_path: Path) -> None:
    """Check that a rent file needs only the monthly rent."""
    household = load_event_household(_write(tmp_path / "household.yaml", _rent_raw()), SCHEMA)

    assert household.household.mortgage is None
    assert household.household.rent == RentConfig(1400.0)


def test_rent_together_with_mortgage_is_an_error(tmp_path: Path) -> None:
    """Check that a file cannot set both rent and a mortgage."""
    raw = _example_raw() | {"rent": dict(RENT)}
    path = _write(tmp_path / "household.yaml", raw)

    with pytest.raises(ConfigError, match="rent: cannot be set together with mortgage"):
        load_event_household(path, SCHEMA)


def test_rent_written_as_a_mortgage_payment_is_an_error(tmp_path: Path) -> None:
    """Check that rent is not loaded from a mortgage payment without loan fields."""
    raw = _rent_raw()
    del raw["rent"]
    raw["mortgage"] = {"monthly_payment_gbp": 1400.0}
    path = _write(tmp_path / "household.yaml", raw)

    with pytest.raises(ConfigError, match="purchase_price_gbp: missing required key"):
        load_event_household(path, SCHEMA)


def test_negative_rent_is_an_error(tmp_path: Path) -> None:
    """Check that rent cannot be below 0."""
    raw = _rent_raw()
    raw["rent"]["monthly_gbp"] = -1.0
    path = _write(tmp_path / "household.yaml", raw)

    with pytest.raises(ConfigError, match="rent.monthly_gbp: must be 0 or more"):
        load_event_household(path, SCHEMA)


def test_zero_rent_loads(tmp_path: Path) -> None:
    """Check that a rent of 0 is stored."""
    raw = _rent_raw()
    raw["rent"]["monthly_gbp"] = 0.0
    household = load_event_household(_write(tmp_path / "household.yaml", raw), SCHEMA).household

    assert household.rent == RentConfig(0.0)


def test_export_and_load_keep_rent_and_mortgage_households() -> None:
    """Check that export and a later load keep each housing type unchanged."""
    mortgage = load_event_household(EXAMPLE_PATH, SCHEMA)
    rent = event_household_from_mapping(_rent_raw(), SCHEMA)

    assert event_household_from_mapping(event_household_to_mapping(mortgage), SCHEMA) == mortgage
    exported = event_household_to_mapping(rent)
    assert "mortgage" not in exported
    assert exported["rent"] == RENT
    assert event_household_from_mapping(exported, SCHEMA) == rent


def test_mortgage_override_on_a_rent_household_is_an_error() -> None:
    """Check that a rent household cannot take a mortgage override."""
    raw = _rent_raw()
    raw["scenarios"][0]["overrides"] = [{"key": "mortgage.monthly_payment_gbp", "value": 1400.0}]

    with pytest.raises(ConfigError, match="a rent household has no mortgage"):
        resolve_scenarios(event_household_from_mapping(raw, SCHEMA))


def test_rent_override_changes_the_stored_rent() -> None:
    """Check that a rent household can override the monthly rent."""
    raw = _rent_raw()
    raw["scenarios"][0]["overrides"] = [{"key": "rent.monthly_gbp", "value": 1500.0}]
    first, *_ = resolve_scenarios(event_household_from_mapping(raw, SCHEMA))

    assert first.household.rent == RentConfig(1500.0)
    assert first.household.mortgage is None


def test_mortgage_overrides_still_apply() -> None:
    """Check that existing mortgage scenario overrides keep working."""
    raw = _example_raw()
    raw["scenarios"][0]["overrides"] = [
        {"key": "mortgage.purchase_price_gbp", "value": 410_000.0},
        {"key": "mortgage.remortgage.fixed_until", "value": 18},
    ]
    first, *_ = resolve_scenarios(event_household_from_mapping(raw, SCHEMA))

    assert first.household.mortgage is not None
    assert first.household.mortgage.purchase_price_gbp == 410_000.0
    assert first.household.mortgage.remortgage is not None
    assert first.household.mortgage.remortgage.fixed_until == 18
    assert first.household.rent is None


def test_earlier_mortgage_file_still_converts_as_a_mortgage() -> None:
    """Check that conversion keeps an earlier mortgage household as a mortgage."""
    from test_config_migration import _earlier

    loaded = event_household_from_mapping(migrate_household(_earlier()), SCHEMA)

    assert loaded.household.rent is None
    assert loaded.household.mortgage is not None
    assert loaded.household.mortgage.purchase_price_gbp == 272_566.0
