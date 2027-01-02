"""Tests for the market assumptions config."""

import dataclasses
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml

from household_planner.config import ConfigError, MarketPriors, load_market_priors

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_PATH = REPO_ROOT / "configs" / "example_market.yaml"
FIELD_NAMES = [f.name for f in dataclasses.fields(MarketPriors)]


def _example_raw() -> dict[str, Any]:
    """Return the example market file as a plain mapping."""
    return yaml.safe_load(EXAMPLE_PATH.read_text(encoding="utf-8"))


def _write(path: Path, content: Any) -> Path:
    """Write content to a YAML file and return its path."""
    path.write_text(yaml.safe_dump(content), encoding="utf-8")
    return path


def test_example_market_loads() -> None:
    """Check that the example file fills every field with the expected types."""
    priors = load_market_priors(EXAMPLE_PATH)

    raw = _example_raw()
    expected = {k: tuple(v) if isinstance(v, list) else v for k, v in raw.items()}
    assert dataclasses.asdict(priors) == expected
    assert isinstance(priors.rpi_reform_month_offset, int)
    assert isinstance(priors.mortgage_rate_bounds, tuple)


def test_market_priors_is_frozen() -> None:
    """Check that loaded market assumptions cannot be changed."""
    priors = load_market_priors(EXAMPLE_PATH)

    with pytest.raises(dataclasses.FrozenInstanceError):
        priors.rpi_wedge_pre_reform = 0.02


def test_market_priors_has_no_defaults() -> None:
    """Check that every market assumption must be supplied."""
    for field in dataclasses.fields(MarketPriors):
        assert field.default is dataclasses.MISSING, field.name
        assert field.default_factory is dataclasses.MISSING, field.name


def test_loads_from_folder_outside_repository(tmp_path: Path) -> None:
    """Check that a copy in an external folder loads with its own values."""
    assert not tmp_path.resolve().is_relative_to(REPO_ROOT)
    external = tmp_path / "market.yaml"
    shutil.copy(EXAMPLE_PATH, external)
    example = load_market_priors(EXAMPLE_PATH)
    assert load_market_priors(external) == example

    _write(external, _example_raw() | {"rpi_wedge_pre_reform": 0.015})
    assert load_market_priors(str(external)) == dataclasses.replace(
        example, rpi_wedge_pre_reform=0.015
    )


@pytest.mark.parametrize("key", FIELD_NAMES)
def test_missing_key_raises(tmp_path: Path, key: str) -> None:
    """Check that a missing key raises an error naming that key."""
    raw = _example_raw()
    del raw[key]
    path = _write(tmp_path / "market.yaml", raw)

    with pytest.raises(ConfigError, match=f"missing required key.*{key}"):
        load_market_priors(path)


def test_unknown_key_raises(tmp_path: Path) -> None:
    """Check that an unknown key raises an error naming that key."""
    raw = _example_raw() | {"cpi_stdev": 0.01}
    path = _write(tmp_path / "market.yaml", raw)

    with pytest.raises(ConfigError, match="unknown key.*cpi_stdev"):
        load_market_priors(path)


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("rpi_wedge_pre_reform", None, "finite number"),
        ("rpi_wedge_pre_reform", "high", "finite number"),
        ("rpi_wedge_pre_reform", True, "finite number"),
        ("rpi_wedge_pre_reform", float("nan"), "finite number"),
        ("rpi_reform_month_offset", 12.5, "integer"),
        ("mortgage_rate_bounds", [], "non-empty list"),
        ("mortgage_rate_bounds", [0.02, None], "finite number"),
        ("mortgage_rate_bounds", [0.04, 0.05, 0.06], "two values"),
    ],
)
def test_invalid_value_raises(tmp_path: Path, key: str, value: object, message: str) -> None:
    """Check that a value of the wrong type or shape raises an error naming its key."""
    path = _write(tmp_path / "market.yaml", _example_raw() | {key: value})

    with pytest.raises(ConfigError, match=f"'{key}'.*{message}"):
        load_market_priors(path)


def test_non_mapping_file_raises(tmp_path: Path) -> None:
    """Check that a file without a top-level mapping raises an error."""
    path = _write(tmp_path / "market.yaml", [0.01, 0.02])

    with pytest.raises(ConfigError, match="expected a mapping"):
        load_market_priors(path)


def test_retired_spillover_tax_rate_is_ignored(tmp_path: Path) -> None:
    """Check that an older file with the flat tax rate on bonuses still loads."""
    older = _write(tmp_path / "market.yaml", _example_raw() | {"spillover_tax_rate": 0.42})

    assert load_market_priors(older) == load_market_priors(EXAMPLE_PATH)


def test_earlier_market_file_still_loads() -> None:
    """Check that an earlier file with fixed uncertainty values loads and ignores them."""
    earlier = Path(__file__).parent / "fixtures" / "earlier_example_market.yaml"

    assert load_market_priors(earlier) == load_market_priors(EXAMPLE_PATH)
