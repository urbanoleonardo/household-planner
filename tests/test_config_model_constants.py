"""Tests for the model constants in the market config."""

from pathlib import Path
from typing import Any

import pytest
import yaml

from household_planner.config import ConfigError, load_market_priors

EXAMPLE_PATH = Path(__file__).resolve().parents[1] / "configs" / "example_market.yaml"

MODEL_CONSTANTS: dict[str, Any] = {
    "cpi_bounds": (0.005, 0.075),
    "remortgage_valuation_bounds": (0.78, 1.22),
    "home_value_growth_mean": 1.015,
    "home_value_growth_std": 0.038,
    "home_value_growth_bounds": (0.90, 1.15),
    "mortgage_rate_mapping_slope": 1.7,
    "mortgage_rate_mapping_bounds": (0.01, 0.99),
    "mortgage_rate_bounds": (0.030, 0.088),
    "min_remaining_term_months": 12,
    "ltv_report_threshold": 0.8501,
    "cash_isa_rate_floor": 0.015,
    "isa_tail_df": 5,
    "isa_macro_loading": 0.5,
    "rsu_value_multiplier_bounds": (0.30, 1.50),
    "weeks_per_month": 4.33,
}
BOUND_KEYS = [key for key in MODEL_CONSTANTS if key.endswith("_bounds")]


def _write_with(tmp_path: Path, key: str, value: object) -> Path:
    """Write a copy of the example market file with one key replaced."""
    raw = yaml.safe_load(EXAMPLE_PATH.read_text(encoding="utf-8"))
    raw[key] = value
    path = tmp_path / "market.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return path


@pytest.mark.parametrize(("key", "expected"), MODEL_CONSTANTS.items())
def test_example_keeps_previous_engine_constants(key: str, expected: Any) -> None:
    """Check that the example file sets each constant to the value the engine used before."""
    value = getattr(load_market_priors(EXAMPLE_PATH), key)

    assert value == expected
    assert type(value) is type(expected)


@pytest.mark.parametrize("key", BOUND_KEYS)
def test_bounds_load_custom_values(tmp_path: Path, key: str) -> None:
    """Check that a bounds pair loads the values given in the file."""
    path = _write_with(tmp_path, key, [0.2, 0.4])

    assert getattr(load_market_priors(path), key) == (0.2, 0.4)


@pytest.mark.parametrize("key", BOUND_KEYS)
@pytest.mark.parametrize("value", [[0.1], [0.1, 0.2, 0.3]])
def test_bounds_need_two_values(tmp_path: Path, key: str, value: list[float]) -> None:
    """Check that a bounds list without exactly two values raises an error naming its key."""
    path = _write_with(tmp_path, key, value)

    with pytest.raises(ConfigError, match=f"'{key}' must have two values"):
        load_market_priors(path)


@pytest.mark.parametrize("key", ["min_remaining_term_months", "isa_tail_df"])
def test_integer_constants_reject_fractions(tmp_path: Path, key: str) -> None:
    """Check that the integer constants reject a fractional value."""
    path = _write_with(tmp_path, key, 4.5)

    with pytest.raises(ConfigError, match=f"'{key}' must be an integer"):
        load_market_priors(path)
