"""Frozen config dataclasses and their YAML loaders."""

from __future__ import annotations

import math
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, fields, is_dataclass
from pathlib import Path
from typing import Any, get_type_hints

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


@dataclass(frozen=True)
class JobOffer:
    """Pay and benefits of one job.

    Percentages are decimals, so 0.05 means 5%. Every field is required.
    `configs/example_household.yaml` describes each one.
    """

    name: str
    base_salary_gbp: float
    bonus_target_pct: float
    bonus_std: float
    employee_pension_pct: float
    employer_pension_pct: float
    salary_sacrifice: bool
    paid_parental_leave_weeks: int
    rsu_total_usd: float
    rsu_vest_years: int
    rsu_cliff_months: int
    usd_to_gbp: float
    salary_growth_mean: float
    salary_growth_std: float


@dataclass(frozen=True)
class MortgageState:
    """A mortgage at the start of the simulation.

    Every field is required. `configs/example_household.yaml` describes each one.
    """

    purchase_price_gbp: float
    current_balance_gbp: float
    initial_rate: float
    remortgage_month_offset: int
    remaining_months: int
    monthly_payment_gbp: float
    ltv_pot_monthly_gbp: float


@dataclass(frozen=True)
class JobsConfig:
    """The two job offers being compared and the partner's job."""

    offer_a: JobOffer
    offer_b: JobOffer
    partner: JobOffer


@dataclass(frozen=True)
class HousingConfig:
    """The household's housing inputs."""

    mortgage: MortgageState


@dataclass(frozen=True)
class HouseholdConfig:
    """All inputs read from one household file."""

    jobs: JobsConfig
    housing: HousingConfig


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


def _boolean(value: object, where: str) -> bool:
    """Return a boolean value."""
    if not isinstance(value, bool):
        raise ConfigError(f"{where} must be true or false.")
    return value


def _text(value: object, where: str) -> str:
    """Return a non-empty string."""
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where} must be a non-empty string.")
    return value


_SCALAR_PARSERS: dict[type, Callable[[object, str], Any]] = {
    float: _number,
    int: _integer,
    bool: _boolean,
    str: _text,
}


def _load_section[T](cls: type[T], raw: object, where: str) -> T:
    """Build a dataclass from a mapping whose keys match its fields.

    Nested dataclasses are read from nested mappings.
    """
    if not isinstance(raw, dict):
        raise ConfigError(f"{where} must be a mapping of config keys.")
    hints = get_type_hints(cls)
    keys = [f.name for f in fields(cls)]
    _check_keys(raw, keys, where)

    values: dict[str, Any] = {}
    for key in keys:
        key_where = f"{where}.{key}"
        field_type = hints[key]
        if is_dataclass(field_type):
            values[key] = _load_section(field_type, raw[key], key_where)
        elif field_type in _SCALAR_PARSERS:
            values[key] = _SCALAR_PARSERS[field_type](raw[key], key_where)
        else:
            raise TypeError(f"No config parser for {cls.__name__}.{key}.")
    return cls(**values)


def load_household(path: str | Path) -> HouseholdConfig:
    """Load household inputs from a YAML file.

    Args:
        path: Path to the YAML file, inside or outside the repository.

    Returns:
        The household's jobs, under `offer_a`, `offer_b`, and `partner`, and its housing inputs.

    Raises:
        ConfigError: If the file is not a mapping, a key is missing or unknown, or a value has
            the wrong type.
    """
    path = Path(path).expanduser()
    raw = _read_yaml_mapping(path)
    sections = [f.name for f in fields(HouseholdConfig)]
    _check_keys(raw, sections, str(path))
    hints = get_type_hints(HouseholdConfig)
    return HouseholdConfig(
        **{name: _load_section(hints[name], raw[name], f"{path}: {name}") for name in sections}
    )
