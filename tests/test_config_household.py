"""Tests for the starting household config."""

import dataclasses
from pathlib import Path
from typing import Any

import pytest
import yaml

from household_planner.config import (
    ConfigError,
    EmergencyFundConfig,
    EstateChargeSettings,
    EventHousehold,
    EventSchema,
    LiquidBalances,
    LoanConfig,
    MemberConfig,
    RentConfig,
    SpendingConfig,
    StartingHousehold,
    is_optional,
    load_event_household,
)
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, Timing
from tests.example_fixture import EARLIER_EXAMPLE

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_PATH = EARLIER_EXAMPLE
SCHEMA = EventSchema(EventConfig, Timing, REGISTRY.config_types())


def _example_raw() -> dict[str, Any]:
    """Return the example household file as a plain mapping."""
    return yaml.safe_load(EXAMPLE_PATH.read_text(encoding="utf-8"))


def _write(path: Path, content: Any) -> Path:
    """Write content to a YAML file and return its path."""
    path.write_text(yaml.safe_dump(content), encoding="utf-8")
    return path


def _as_lists(value: Any) -> Any:
    """Replace tuples with lists so loaded config compares with raw YAML."""
    if isinstance(value, dict):
        return {k: _as_lists(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [_as_lists(v) for v in value]
    return value


def test_missing_estate_charge_enabled_is_off(tmp_path: Path) -> None:
    """Check that a household file may leave the estate charge switch out, which is off."""
    raw = _example_raw()
    raw["estate_charge"].pop("enabled", None)
    loaded = load_event_household(_write(tmp_path / "household.yaml", raw), SCHEMA)

    assert loaded.household.estate_charge.enabled is False


def test_example_household_loads() -> None:
    """Check that the example file fills every starting household section."""
    household = load_event_household(EXAMPLE_PATH, SCHEMA).household
    raw = _example_raw()

    sections = _as_lists(dataclasses.asdict(household))
    for item in dataclasses.fields(SpendingConfig):
        if is_optional(item):
            assert sections["spending"].pop(item.name) is None
    assert sections["starting_balances"].pop("isa_mix") is None
    for member in sections["members"]:
        assert member.pop("pension_mix") is None
        job = member.pop("current_job")
        if job is not None:
            assert job["end"] is None
            member["current_job"] = {
                k: v
                for k, v in job["config"].items()
                if v is not None and not (k == "amount_basis" and v == "start_month")
            }
    assert sections.pop("rent") is None
    for item in dataclasses.fields(LoanConfig):
        if is_optional(item) and item.name not in raw["mortgage"]:
            assert sections["mortgage"].pop(item.name) is None
    for item in sections["spending"]["items"]:
        if item.get("end") is None:
            item.pop("end", None)
        growth = item["growth"]
        if growth.get("driver") == "cpi":
            growth.pop("driver")
        if growth.get("variation_std") == 0.0:
            growth.pop("variation_std")
    for pot in sections["savings_pots"]:
        for name in ("start", "end", "growth"):
            if pot.get(name) is None:
                pot.pop(name, None)
    if "enabled" not in raw["estate_charge"]:
        assert sections["estate_charge"].pop("enabled") is False
    assert sections.pop("pension_tax_rate") == 0.15
    assert sections == {name: raw[name] for name in sections}
    assert [member.id for member in household.members] == ["primary", "partner"]


def test_example_uses_only_event_format_sections() -> None:
    """Check that the example file has only the event-based sections."""
    sections = {f.name for f in dataclasses.fields(StartingHousehold) if not is_optional(f)}

    assert set(_example_raw()) == sections | {
        "start_month",
        "simulation_months",
        "shared_events",
        "scenarios",
        "mortgage",
    }


@pytest.mark.parametrize(
    "cls",
    [
        MemberConfig,
        LiquidBalances,
        SpendingConfig,
        EmergencyFundConfig,
        EstateChargeSettings,
        LoanConfig,
        RentConfig,
        StartingHousehold,
        EventHousehold,
    ],
)
def test_household_config_has_no_defaults(cls: type) -> None:
    """Check that every household value must be supplied."""
    for field in dataclasses.fields(cls):
        if cls is EstateChargeSettings and field.name == "enabled":
            assert field.default is False
            continue
        if cls is StartingHousehold and field.name == "pension_tax_rate":
            assert field.default == 0.15
            continue
        if is_optional(field):
            assert field.default is None, field.name
            continue
        assert field.default is dataclasses.MISSING, field.name
        assert field.default_factory is dataclasses.MISSING, field.name


def test_household_is_frozen() -> None:
    """Check that loaded household values cannot be changed."""
    household = load_event_household(EXAMPLE_PATH, SCHEMA).household
    assert household.mortgage is not None

    with pytest.raises(dataclasses.FrozenInstanceError):
        household.mortgage.initial_rate = 0.01


def test_loads_from_folder_outside_repository(tmp_path: Path) -> None:
    """Check that a household file in an external folder loads with its own values."""
    assert not tmp_path.resolve().is_relative_to(REPO_ROOT)
    raw = _example_raw()
    raw["spending"]["living_monthly_gbp"] = 1500.0
    path = _write(tmp_path / "household.yaml", raw)

    household = load_event_household(str(path), SCHEMA).household
    assert household.spending.living_monthly_gbp == 1500.0


@pytest.mark.parametrize(
    ("section", "missing"),
    [
        (None, "members"),
        (None, "shared_events"),
        ("mortgage", "initial_rate"),
        ("starting_balances", "cash_gbp"),
    ],
)
def test_missing_key_raises(tmp_path: Path, section: str | None, missing: str) -> None:
    """Check that a missing section or key raises an error naming it."""
    raw = _example_raw()
    del (raw if section is None else raw[section])[missing]
    path = _write(tmp_path / "household.yaml", raw)

    with pytest.raises(ConfigError, match=f"{missing}: missing required key"):
        load_event_household(path, SCHEMA)


def test_old_sections_are_rejected(tmp_path: Path) -> None:
    """Check that a section from the old format is rejected as unknown."""
    path = _write(tmp_path / "household.yaml", _example_raw() | {"jobs": {}})

    with pytest.raises(ConfigError, match="jobs: unknown key"):
        load_event_household(path, SCHEMA)


@pytest.mark.parametrize(
    ("section", "key", "value", "message"),
    [
        ("mortgage", "initial_rate", None, "mortgage.initial_rate: must be a finite number"),
        ("mortgage", "remaining_months", 2.5, "mortgage.remaining_months: must be an integer"),
        ("estate_charge", "index_type", "other", "index_type: must be rpi, cpi, or fixed_pct"),
    ],
)
def test_invalid_value_raises(
    tmp_path: Path, section: str, key: str, value: object, message: str
) -> None:
    """Check that an invalid value raises an error naming its key."""
    raw = _example_raw()
    raw[section][key] = value
    path = _write(tmp_path / "household.yaml", raw)

    with pytest.raises(ConfigError, match=message):
        load_event_household(path, SCHEMA)


def test_members_must_be_present_and_unique(tmp_path: Path) -> None:
    """Check that a household needs members with unique ids."""
    raw = _example_raw()
    path = _write(tmp_path / "household.yaml", raw | {"members": []})
    with pytest.raises(ConfigError, match="at least one member"):
        load_event_household(path, SCHEMA)

    raw["members"][1]["id"] = "primary"
    path = _write(tmp_path / "household.yaml", raw)
    with pytest.raises(ConfigError, match="member ids must be unique"):
        load_event_household(path, SCHEMA)
