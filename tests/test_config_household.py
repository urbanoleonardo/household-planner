"""Tests for the household config."""

import dataclasses
from pathlib import Path
from typing import Any

import pytest
import yaml

from household_planner.config import ConfigError, JobOffer, MortgageState, load_household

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


def test_example_household_loads() -> None:
    """Check that the example file fills the offers, the partner, and the mortgage."""
    household = load_household(EXAMPLE_PATH)

    assert dataclasses.asdict(household) == _example_raw()
    assert household.jobs.offer_a.name == "Offer A"
    assert household.jobs.offer_b.name == "Offer B"
    assert household.jobs.partner.name == "Partner"
    assert isinstance(household.housing.mortgage, MortgageState)


@pytest.mark.parametrize("cls", [JobOffer, MortgageState])
def test_job_and_mortgage_have_no_defaults(cls: type) -> None:
    """Check that every job and mortgage value must be supplied."""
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
