"""Tests for scenarios and loading a config set from a folder."""

import dataclasses
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml

from household_planner.config import (
    ConfigError,
    ScenarioConfig,
    load_config_set,
    load_household,
    load_market_priors,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIGS = REPO_ROOT / "configs"
HOUSEHOLD_PATH = CONFIGS / "example_household.yaml"
MARKET_PATH = CONFIGS / "example_market.yaml"


def _example_raw() -> dict[str, Any]:
    """Return the example household file as a plain mapping."""
    return yaml.safe_load(HOUSEHOLD_PATH.read_text(encoding="utf-8"))


def _write(path: Path, content: Any) -> Path:
    """Write content to a YAML file and return its path."""
    path.write_text(yaml.safe_dump(content), encoding="utf-8")
    return path


def test_example_scenarios_load() -> None:
    """Check that the example has offer A and offer B, each with and without the ANI cap."""
    scenarios = load_household(HOUSEHOLD_PATH).scenarios

    assert scenarios == tuple(ScenarioConfig(**s) for s in _example_raw()["scenarios"])
    assert [(s.offer_key, s.use_ani_cap) for s in scenarios] == [
        ("offer_a", True),
        ("offer_a", False),
        ("offer_b", True),
        ("offer_b", False),
    ]


def test_scenario_config_is_frozen_without_defaults() -> None:
    """Check that scenario settings are required and cannot be changed."""
    for field in dataclasses.fields(ScenarioConfig):
        assert field.default is dataclasses.MISSING, field.name
        assert field.default_factory is dataclasses.MISSING, field.name

    scenario = load_household(HOUSEHOLD_PATH).scenarios[0]
    with pytest.raises(dataclasses.FrozenInstanceError):
        scenario.use_ani_cap = False


def test_scenario_settings_come_from_yaml(tmp_path: Path) -> None:
    """Check that changed scenario settings in YAML are loaded."""
    raw = _example_raw()
    raw["scenarios"][0] |= {"ltv_mode": "lump_always", "lump_trigger_gbp": 5000.0}
    path = _write(tmp_path / "household.yaml", raw)

    scenario = load_household(path).scenarios[0]

    assert scenario.ltv_mode == "lump_always"
    assert scenario.lump_trigger_gbp == 5000.0


@pytest.mark.parametrize(
    ("key", "value"),
    [("offer_key", "partner"), ("ltv_mode", "never")],
)
def test_invalid_scenario_setting_raises(tmp_path: Path, key: str, value: str) -> None:
    """Check that an unknown offer or LTV mode raises an error naming the key."""
    raw = _example_raw()
    raw["scenarios"][1][key] = value
    path = _write(tmp_path / "household.yaml", raw)

    with pytest.raises(ConfigError, match=f"scenarios\\[1\\].{key} must be"):
        load_household(path)


def test_missing_scenario_key_raises(tmp_path: Path) -> None:
    """Check that a missing scenario key raises an error naming it."""
    raw = _example_raw()
    del raw["scenarios"][0]["use_ani_cap"]
    path = _write(tmp_path / "household.yaml", raw)

    with pytest.raises(ConfigError, match="scenarios\\[0\\]: missing required key.*use_ani_cap"):
        load_household(path)


def test_empty_and_duplicate_scenarios_raise(tmp_path: Path) -> None:
    """Check that an empty scenario list or a repeated name raises an error."""
    raw = _example_raw()
    path = _write(tmp_path / "household.yaml", raw | {"scenarios": []})
    with pytest.raises(ConfigError, match="at least one scenario"):
        load_household(path)

    raw["scenarios"][1]["name"] = raw["scenarios"][0]["name"]
    path = _write(tmp_path / "household.yaml", raw)
    with pytest.raises(ConfigError, match="repeats an earlier scenario name"):
        load_household(path)


def test_config_set_defaults_to_repository_configs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that the default folder is the repository's configs folder."""
    monkeypatch.chdir(tmp_path)

    config_set = load_config_set()

    assert config_set.household == load_household(HOUSEHOLD_PATH)
    assert config_set.market == load_market_priors(MARKET_PATH)


@pytest.mark.parametrize("prefix", ["", "example_"])
def test_config_set_loads_from_folder_outside_repository(tmp_path: Path, prefix: str) -> None:
    """Check that both files load from an external folder with their own values."""
    assert not tmp_path.resolve().is_relative_to(REPO_ROOT)
    household = _example_raw()
    household["starting_balances"]["cash_gbp"] = 1234.0
    market = yaml.safe_load(MARKET_PATH.read_text(encoding="utf-8")) | {"cpi_std": 0.015}
    _write(tmp_path / f"{prefix}household.yaml", household)
    _write(tmp_path / f"{prefix}market.yaml", market)

    config_set = load_config_set(str(tmp_path))

    assert config_set.household.starting_balances.cash_gbp == 1234.0
    assert config_set.market.cpi_std == 0.015


def test_config_set_rejects_missing_folder_or_file(tmp_path: Path) -> None:
    """Check that a missing folder or file raises a clear error."""
    with pytest.raises(ConfigError, match="config folder not found"):
        load_config_set(tmp_path / "absent")

    shutil.copy(HOUSEHOLD_PATH, tmp_path / "household.yaml")
    with pytest.raises(ConfigError, match="no market.yaml"):
        load_config_set(tmp_path)


def test_config_set_rejects_duplicate_files(tmp_path: Path) -> None:
    """Check that having both names for one file raises a clear error."""
    shutil.copy(HOUSEHOLD_PATH, tmp_path / "household.yaml")
    shutil.copy(HOUSEHOLD_PATH, tmp_path / "example_household.yaml")

    with pytest.raises(ConfigError, match="keep only one of household.yaml"):
        load_config_set(tmp_path)
