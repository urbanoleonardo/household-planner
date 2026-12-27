"""Frozen config dataclasses and their YAML loaders."""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

import yaml


class ConfigError(ValueError):
    """Raised when a config file is incomplete or malformed."""


@dataclass(frozen=True)
class MarketPriors:
    """Market and macro assumptions for the forward simulation.

    Rates are annual decimals, so 0.03 means 3%. Valuations and multipliers are ratios, so 1.0
    means no change. Every field is required. `configs/example_market.yaml` describes each one.
    """

    cpi_path: tuple[float, ...]
    cpi_std: float
    rpi_wedge_pre_reform: float
    rpi_wedge_post_reform: float
    rpi_reform_month_offset: int
    remortgage_valuation_mean: float
    remortgage_valuation_std: float
    mortgage_rate_triangle: tuple[float, float, float]
    central_bank_rate_initial: float
    cash_isa_tracker_spread: float
    isa_return_mean: float
    isa_return_std: float
    pension_return_mean: float
    pension_return_std: float
    macro_correlation: float
    spillover_tax_rate: float
    rsu_value_multiplier_mean: float
    rsu_value_multiplier_std: float
    fixed_bills_cpi_multiplier: float


def _read_yaml_mapping(path: Path) -> dict[Any, Any]:
    """Read a YAML file whose top level is a mapping."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: expected a mapping of config keys.")
    return raw


def _check_keys(raw: Mapping[Any, Any], expected: Collection[str], where: str) -> None:
    """Raise if a mapping lacks a required key or has an unknown one."""
    missing = [key for key in expected if key not in raw]
    if missing:
        raise ConfigError(f"{where}: missing required key(s): {', '.join(missing)}.")
    unknown = sorted(str(key) for key in raw if key not in expected)
    if unknown:
        raise ConfigError(f"{where}: unknown key(s): {', '.join(unknown)}.")


def _number(value: object, where: str) -> float:
    """Return a finite number as a float."""
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise ConfigError(f"{where} must be a finite number.")
    return float(value)


def _integer(value: object, where: str) -> int:
    """Return an integer value."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{where} must be an integer.")
    return value


def _numbers(value: object, where: str) -> tuple[float, ...]:
    """Return a non-empty list of numbers as a tuple of floats."""
    if not isinstance(value, list) or not value:
        raise ConfigError(f"{where} must be a non-empty list of numbers.")
    return tuple(_number(item, f"{where}[{i}]") for i, item in enumerate(value))


def load_market_priors(path: str | Path) -> MarketPriors:
    """Load market assumptions from a YAML file.

    Args:
        path: Path to the YAML file, inside or outside the repository.

    Returns:
        The market assumptions in the file.

    Raises:
        ConfigError: If the file is not a mapping, a key is missing or unknown, or a value has
            the wrong type or shape.
    """
    path = Path(path).expanduser()
    raw = _read_yaml_mapping(path)
    keys = [f.name for f in fields(MarketPriors)]
    _check_keys(raw, keys, str(path))

    values: dict[str, Any] = {}
    for key in keys:
        where = f"{path}: '{key}'"
        if key == "rpi_reform_month_offset":
            values[key] = _integer(raw[key], where)
        elif key in ("cpi_path", "mortgage_rate_triangle"):
            values[key] = _numbers(raw[key], where)
        else:
            values[key] = _number(raw[key], where)

    if len(values["mortgage_rate_triangle"]) != 3:
        raise ConfigError(f"{path}: 'mortgage_rate_triangle' must have three values.")
    return MarketPriors(**values)
