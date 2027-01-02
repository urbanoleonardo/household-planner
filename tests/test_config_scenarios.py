"""Tests for scenarios and loading a config set from a folder."""

import dataclasses
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml

from household_planner.config import (
    ConfigError,
    EventScenario,
    EventSchema,
    load_config_set,
    load_event_household,
    load_market_priors,
)
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, Timing
from household_planner.events.scenario import load_scenarios
from tests.example_fixture import EARLIER_EXAMPLE

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIGS = REPO_ROOT / "configs"
HOUSEHOLD_PATH = EARLIER_EXAMPLE
MARKET_PATH = CONFIGS / "example_market.yaml"
SCHEMA = EventSchema(EventConfig, Timing, REGISTRY.config_types())


def _example_raw() -> dict[str, Any]:
    """Return the example household file as a plain mapping."""
    return yaml.safe_load(HOUSEHOLD_PATH.read_text(encoding="utf-8"))


def _write(path: Path, content: Any) -> Path:
    """Write content to a YAML file and return its path."""
    path.write_text(yaml.safe_dump(content), encoding="utf-8")
    return path


def test_example_scenarios_load() -> None:
    """Check that the example has offer A and offer B, each with and without the income cap."""
    scenarios = load_scenarios(HOUSEHOLD_PATH)

    jobs = [next(e for e in s.events if e.id == "primary_job") for s in scenarios]
    caps = [bool(s.view(120).income_caps) for s in scenarios]
    assert [(job.name, cap) for job, cap in zip(jobs, caps, strict=True)] == [
        ("Offer A", True),
        ("Offer A", False),
        ("Offer B", True),
        ("Offer B", False),
    ]
    for scenario in scenarios:
        scenario.view(120)


def test_scenario_config_is_frozen_without_defaults() -> None:
    """Check that scenario settings are required and cannot be changed."""
    for field in dataclasses.fields(EventScenario):
        assert field.default is dataclasses.MISSING, field.name
        assert field.default_factory is dataclasses.MISSING, field.name

    scenario = load_event_household(HOUSEHOLD_PATH, SCHEMA).scenarios[0]
    with pytest.raises(dataclasses.FrozenInstanceError):
        scenario.name = "Other"


def test_new_scenario_needs_only_yaml(tmp_path: Path) -> None:
    """Check that a new scenario can be added in YAML alone."""
    raw = _example_raw()
    raw["scenarios"].append(
        {
            "name": "No holiday",
            "events": [],
            "remove_events": [],
            "overrides": [{"key": "spending.items.holiday", "value": None}],
        }
    )
    path = _write(tmp_path / "household.yaml", raw)

    added = load_scenarios(path)[-1]

    assert added.name == "No holiday"
    assert "holiday" not in {item.id for item in added.household.spending.items}


def test_missing_scenario_key_raises(tmp_path: Path) -> None:
    """Check that a missing scenario key raises an error naming it."""
    raw = _example_raw()
    del raw["scenarios"][0]["overrides"]
    path = _write(tmp_path / "household.yaml", raw)

    with pytest.raises(ConfigError, match="overrides: missing required key"):
        load_scenarios(path)


def test_empty_and_duplicate_scenarios_raise(tmp_path: Path) -> None:
    """Check that an empty scenario list or a repeated name raises an error."""
    raw = _example_raw()
    path = _write(tmp_path / "household.yaml", raw | {"scenarios": []})
    with pytest.raises(ConfigError, match="at least one scenario"):
        load_scenarios(path)

    raw["scenarios"][1]["name"] = raw["scenarios"][0]["name"]
    path = _write(tmp_path / "household.yaml", raw)
    with pytest.raises(ConfigError, match="repeats an earlier scenario name"):
        load_scenarios(path)


def test_config_set_defaults_to_repository_configs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that the default folder is the repository's configs folder."""
    monkeypatch.chdir(tmp_path)

    config_set = load_config_set(SCHEMA)

    assert config_set.household == load_event_household(CONFIGS / "example_household.yaml", SCHEMA)
    assert config_set.market == load_market_priors(MARKET_PATH)


@pytest.mark.parametrize("prefix", ["", "example_"])
def test_config_set_loads_from_folder_outside_repository(tmp_path: Path, prefix: str) -> None:
    """Check that both files load from an external folder with their own values."""
    assert not tmp_path.resolve().is_relative_to(REPO_ROOT)
    household = _example_raw()
    household["starting_balances"]["cash_gbp"] = 1234.0
    market = yaml.safe_load(MARKET_PATH.read_text(encoding="utf-8")) | {
        "rpi_wedge_pre_reform": 0.015
    }
    _write(tmp_path / f"{prefix}household.yaml", household)
    _write(tmp_path / f"{prefix}market.yaml", market)

    config_set = load_config_set(SCHEMA, str(tmp_path))

    assert config_set.household.household.starting_balances.cash_gbp == 1234.0
    assert config_set.market.rpi_wedge_pre_reform == 0.015


def test_config_set_rejects_missing_folder_or_file(tmp_path: Path) -> None:
    """Check that a missing folder or file raises a clear error."""
    with pytest.raises(ConfigError, match="config folder not found"):
        load_config_set(SCHEMA, tmp_path / "absent")

    shutil.copy(HOUSEHOLD_PATH, tmp_path / "household.yaml")
    with pytest.raises(ConfigError, match="no market.yaml"):
        load_config_set(SCHEMA, tmp_path)


def test_config_set_rejects_duplicate_files(tmp_path: Path) -> None:
    """Check that having both names for one file raises a clear error."""
    shutil.copy(HOUSEHOLD_PATH, tmp_path / "household.yaml")
    shutil.copy(HOUSEHOLD_PATH, tmp_path / "example_household.yaml")

    with pytest.raises(ConfigError, match="keep only one of household.yaml"):
        load_config_set(SCHEMA, tmp_path)
