"""Tests for the household config."""

import dataclasses
from pathlib import Path
from typing import Any

import pytest
import yaml

from household_planner.config import (
    ChildConfig,
    ConfigError,
    EmergencyFundConfig,
    EstateChargeSettings,
    GoalPot,
    HouseholdConfig,
    HousingConfig,
    HousingGoalConfig,
    JobOffer,
    JobsConfig,
    MortgageState,
    RemortgageConfig,
    SavingsPotConfig,
    SpendingConfig,
    StartingBalances,
    load_household,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_PATH = REPO_ROOT / "configs" / "example_household.yaml"


def _example_raw() -> dict[str, Any]:
    """Return the example household file as a plain mapping."""
    return yaml.safe_load(EXAMPLE_PATH.read_text(encoding="utf-8"))


def _write(path: Path, content: Any) -> Path:
    """Write content to a YAML file and return its path."""
    path.write_text(yaml.safe_dump(content), encoding="utf-8")
    return path


def _section(raw: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    """Return the nested mapping at the given keys."""
    for key in keys:
        raw = raw[key]
    return raw


def _as_lists(value: Any) -> Any:
    """Replace tuples with lists so loaded config compares with raw YAML."""
    if isinstance(value, dict):
        return {k: _as_lists(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [_as_lists(v) for v in value]
    return value


def test_example_household_loads() -> None:
    """Check that the example file fills the offers, the partner, and the mortgage."""
    household = load_household(EXAMPLE_PATH)

    assert _as_lists(dataclasses.asdict(household)) == _example_raw()
    assert household.jobs.offer_a.name == "Offer A"
    assert household.jobs.offer_b.name == "Offer B"
    assert household.jobs.partner.name == "Partner"
    assert isinstance(household.housing.mortgage, MortgageState)


def _as_lists(value: Any) -> Any:
    """Replace tuples with lists so loaded config compares with raw YAML."""
    if isinstance(value, dict):
        return {k: _as_lists(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [_as_lists(v) for v in value]
    return value


def test_example_household_loads_remaining_inputs() -> None:
    """Check that the example file fills balances, spending, child, and housing inputs."""
    household = load_household(EXAMPLE_PATH)
    raw = _example_raw()

    assert household.starting_balances.cash_gbp == raw["starting_balances"]["cash_gbp"]
    assert household.spending.living_monthly_gbp == raw["spending"]["living_monthly_gbp"]
    assert household.emergency_fund.switch_month == raw["emergency_fund"]["switch_month"]
    assert household.estate_charge.index_type == raw["estate_charge"]["index_type"]
    assert household.savings_pot.target_gbp == raw["savings_pot"]["target_gbp"]
    assert household.child.birth_month == raw["child"]["birth_month"]
    assert household.goal_pots == tuple(GoalPot(**pot) for pot in raw["goal_pots"])
    assert household.housing.goal.budget_report_months == tuple(
        raw["housing"]["goal"]["budget_report_months"]
    )


def test_empty_goal_pots_load(tmp_path: Path) -> None:
    """Check that a household with no goal pots loads."""
    path = _write(tmp_path / "household.yaml", _example_raw() | {"goal_pots": []})

    assert load_household(path).goal_pots == ()


@pytest.mark.parametrize(
    "cls",
    [
        JobOffer,
        JobsConfig,
        MortgageState,
        StartingBalances,
        SpendingConfig,
        EmergencyFundConfig,
        EstateChargeSettings,
        GoalPot,
        SavingsPotConfig,
        ChildConfig,
        RemortgageConfig,
        HousingGoalConfig,
        HousingConfig,
        HouseholdConfig,
    ],
)
def test_household_config_has_no_defaults(cls: type) -> None:
    """Check that every household value must be supplied."""
    for field in dataclasses.fields(cls):
        assert field.default is dataclasses.MISSING, field.name
        assert field.default_factory is dataclasses.MISSING, field.name


def test_job_and_mortgage_are_frozen() -> None:
    """Check that loaded job and mortgage values cannot be changed."""
    household = load_household(EXAMPLE_PATH)

    with pytest.raises(dataclasses.FrozenInstanceError):
        household.jobs.offer_a.base_salary_gbp = 1.0
    with pytest.raises(dataclasses.FrozenInstanceError):
        household.housing.mortgage.initial_rate = 0.01
    with pytest.raises(dataclasses.FrozenInstanceError):
        household.child.birth_month = 0


def test_loads_from_folder_outside_repository(tmp_path: Path) -> None:
    """Check that a household file in an external folder loads with its own values."""
    assert not tmp_path.resolve().is_relative_to(REPO_ROOT)
    raw = _example_raw()
    raw["jobs"]["partner"]["base_salary_gbp"] = 60000.0
    path = _write(tmp_path / "household.yaml", raw)

    assert load_household(str(path)).jobs.partner.base_salary_gbp == 60000.0


@pytest.mark.parametrize(
    ("keys", "missing"),
    [
        ((), "jobs"),
        ((), "housing"),
        (("jobs",), "offer_a"),
        (("jobs",), "offer_b"),
        (("jobs",), "partner"),
        (("jobs", "offer_a"), "base_salary_gbp"),
        (("housing",), "mortgage"),
        (("housing", "mortgage"), "initial_rate"),
        ((), "child"),
        ((), "goal_pots"),
        (("starting_balances",), "cash_gbp"),
        (("child",), "birth_month"),
        (("housing", "goal"), "budget_report_months"),
    ],
)
def test_missing_key_raises(tmp_path: Path, keys: tuple[str, ...], missing: str) -> None:
    """Check that a missing section or key raises an error naming it."""
    raw = _example_raw()
    del _section(raw, keys)[missing]
    path = _write(tmp_path / "household.yaml", raw)

    with pytest.raises(ConfigError, match=f"missing required key.*{missing}"):
        load_household(path)


def test_unknown_key_raises(tmp_path: Path) -> None:
    """Check that an unknown key raises an error naming its section."""
    raw = _example_raw()
    raw["housing"]["mortgage"]["rate"] = 0.04
    path = _write(tmp_path / "household.yaml", raw)

    with pytest.raises(ConfigError, match="housing.mortgage: unknown key.*rate"):
        load_household(path)


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("name", "", "non-empty string"),
        ("base_salary_gbp", None, "finite number"),
        ("salary_sacrifice", "yes", "true or false"),
        ("rsu_vest_years", 2.5, "integer"),
    ],
)
def test_invalid_value_raises(tmp_path: Path, key: str, value: object, message: str) -> None:
    """Check that a value of the wrong type raises an error naming its key."""
    raw = _example_raw()
    raw["jobs"]["offer_b"][key] = value
    path = _write(tmp_path / "household.yaml", raw)

    with pytest.raises(ConfigError, match=f"jobs.offer_b.{key} must be .*{message}"):
        load_household(path)


def test_non_mapping_section_raises(tmp_path: Path) -> None:
    """Check that a section that is not a mapping raises an error naming it."""
    raw = _example_raw()
    raw["jobs"]["partner"] = None
    path = _write(tmp_path / "household.yaml", raw)

    with pytest.raises(ConfigError, match="jobs.partner must be a mapping"):
        load_household(path)


@pytest.mark.parametrize(
    ("keys", "key", "value", "message"),
    [
        ((), "goal_pots", None, "goal_pots must be a list"),
        ((), "goal_pots", [{"name": "Trip"}], "goal_pots\\[0\\]: missing required key"),
        (("estate_charge",), "index_type", "other", "index_type must be rpi, cpi, or fixed_pct"),
        (("housing", "goal"), "budget_report_months", [60, 72], "must have three months"),
        (("housing", "goal"), "budget_report_months", [60, 72, 84.5], "must be an integer"),
    ],
)
def test_invalid_household_input_raises(
    tmp_path: Path, keys: tuple[str, ...], key: str, value: object, message: str
) -> None:
    """Check that invalid lists and estate charge settings raise clear errors."""
    raw = _example_raw()
    _section(raw, keys)[key] = value
    path = _write(tmp_path / "household.yaml", raw)

    with pytest.raises(ConfigError, match=message):
        load_household(path)
