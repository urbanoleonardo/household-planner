"""Frozen config dataclasses and their YAML loaders."""

from __future__ import annotations

import math
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, fields, is_dataclass
from pathlib import Path
from typing import Any, get_args, get_origin, get_type_hints

import yaml

DEFAULT_CONFIG_FOLDER = Path(__file__).resolve().parents[2] / "configs"


class ConfigError(ValueError):
    """Raised when a config file is incomplete or malformed."""


@dataclass(frozen=True)
class MarketPriors:
    """Market and macro assumptions for the forward simulation.

    Rates are annual decimals, so 0.03 means 3%. Valuations and multipliers are ratios, so 1.0
    means no change. Fields ending in `_bounds` are (low, high) clipping limits. Every field is
    required. `configs/example_market.yaml` describes each one.
    """

    cpi_path: tuple[float, ...]
    cpi_std: float
    cpi_bounds: tuple[float, float]
    rpi_wedge_pre_reform: float
    rpi_wedge_post_reform: float
    rpi_reform_month_offset: int
    remortgage_valuation_mean: float
    remortgage_valuation_std: float
    remortgage_valuation_bounds: tuple[float, float]
    home_value_growth_mean: float
    home_value_growth_std: float
    home_value_growth_bounds: tuple[float, float]
    mortgage_rate_triangle: tuple[float, float, float]
    mortgage_rate_mapping_slope: float
    mortgage_rate_mapping_bounds: tuple[float, float]
    mortgage_rate_bounds: tuple[float, float]
    min_remaining_term_months: int
    ltv_report_threshold: float
    central_bank_rate_initial: float
    cash_isa_tracker_spread: float
    cash_isa_rate_floor: float
    isa_return_mean: float
    isa_return_std: float
    isa_tail_df: int
    isa_macro_loading: float
    pension_return_mean: float
    pension_return_std: float
    macro_correlation: float
    spillover_tax_rate: float
    rsu_value_multiplier_mean: float
    rsu_value_multiplier_std: float
    rsu_value_multiplier_bounds: tuple[float, float]
    fixed_bills_cpi_multiplier: float
    weeks_per_month: float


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
    bonus_max_pct: float
    bonus_month_of_year: int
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
    partner_bonus_net_share: float


@dataclass(frozen=True)
class StartingBalances:
    """Account balances at the start of the simulation."""

    cash_gbp: float
    isa_gbp: float
    pension_gbp: float
    partner_pension_gbp: float


@dataclass(frozen=True)
class SpendingConfig:
    """Monthly household spending and occasional one-off costs."""

    living_monthly_gbp: float
    living_floor_monthly_gbp: float
    living_noise_std_gbp: float
    fixed_bills_monthly_gbp: float
    discretionary_monthly_gbp: float
    shock_annual_probability: float
    shock_min_gbp: float
    shock_max_gbp: float


@dataclass(frozen=True)
class EmergencyFundConfig:
    """Cash reserve targets and the level counted as cash stress."""

    initial_target_gbp: float
    later_target_gbp: float
    switch_month: int
    cash_stress_threshold_gbp: float


@dataclass(frozen=True)
class EstateChargeSettings:
    """Monthly estate charge and how it rises each year."""

    initial_monthly_gbp: float
    index_type: str
    fixed_annual_pct: float
    annual_reset_month: int


@dataclass(frozen=True)
class GoalPot:
    """A monthly saving toward a goal that stops at a given month."""

    name: str
    monthly_gbp: float
    active_until_month: int


@dataclass(frozen=True)
class SavingsPotConfig:
    """A savings pot filled from monthly surplus up to a target."""

    target_gbp: float
    max_monthly_gbp: float


@dataclass(frozen=True)
class ChildConfig:
    """Parental leave, childcare, and savings for a child."""

    birth_month: int
    parental_leave_months: int
    unpaid_leave_monthly_pay_gbp: float
    childcare_start_month: int
    childcare_end_month: int
    childcare_early_monthly_gbp: float
    childcare_late_monthly_gbp: float
    childcare_fee_change_age_months: int
    childcare_support_monthly_gbp: float
    after_childcare_monthly_gbp: float
    savings_start_month: int
    savings_monthly_gbp: float


@dataclass(frozen=True)
class RemortgageConfig:
    """How the mortgage is refinanced after the first remortgage month."""

    target_ltv: float
    interval_months: int


@dataclass(frozen=True)
class HousingGoalConfig:
    """Inputs for the budget of a future home purchase."""

    contingency_gbp: float
    max_monthly_mortgage_gbp: float
    mortgage_term_months: int
    move_fees_gbp: float
    budget_report_months: tuple[int, ...]


@dataclass(frozen=True)
class HousingConfig:
    """The household's housing inputs."""

    mortgage: MortgageState
    remortgage: RemortgageConfig
    goal: HousingGoalConfig


@dataclass(frozen=True)
class ScenarioConfig:
    """One scenario to simulate for a household."""

    name: str
    offer_key: str
    use_ani_cap: bool
    ani_cap_gbp: float
    ltv_mode: str
    lump_trigger_gbp: float


@dataclass(frozen=True)
class HouseholdConfig:
    """All inputs read from one household file."""

    jobs: JobsConfig
    starting_balances: StartingBalances
    spending: SpendingConfig
    emergency_fund: EmergencyFundConfig
    estate_charge: EstateChargeSettings
    goal_pots: tuple[GoalPot, ...]
    savings_pot: SavingsPotConfig
    child: ChildConfig
    housing: HousingConfig
    scenarios: tuple[ScenarioConfig, ...]


@dataclass(frozen=True)
class ConfigSet:
    """The household and market inputs read from one folder."""

    household: HouseholdConfig
    market: MarketPriors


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

    hints = get_type_hints(MarketPriors)
    values: dict[str, Any] = {}
    for key in keys:
        where = f"{path}: '{key}'"
        if hints[key] is int:
            values[key] = _integer(raw[key], where)
        elif get_origin(hints[key]) is tuple:
            values[key] = _numbers(raw[key], where)
            shape = get_args(hints[key])
            if shape[-1] is not Ellipsis and len(values[key]) != len(shape):
                count = {2: "two", 3: "three"}[len(shape)]
                raise ConfigError(f"{where} must have {count} values.")
        else:
            values[key] = _number(raw[key], where)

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


def _load_value(field_type: Any, raw: object, where: str) -> Any:
    """Convert a YAML value to the type of a config field."""
    if is_dataclass(field_type):
        return _load_section(field_type, raw, where)
    if get_origin(field_type) is tuple:
        item_type = get_args(field_type)[0]
        if not isinstance(raw, list):
            raise ConfigError(f"{where} must be a list.")
        return tuple(_load_value(item_type, item, f"{where}[{i}]") for i, item in enumerate(raw))
    if field_type in _SCALAR_PARSERS:
        return _SCALAR_PARSERS[field_type](raw, where)
    raise TypeError(f"No config parser for type {field_type}.")


def _load_section[T](cls: type[T], raw: object, where: str) -> T:
    """Build a dataclass from a mapping whose keys match its fields.

    Nested dataclasses are read from nested mappings and tuples from lists.
    """
    if not isinstance(raw, dict):
        raise ConfigError(f"{where} must be a mapping of config keys.")
    hints = get_type_hints(cls)
    keys = [f.name for f in fields(cls)]
    _check_keys(raw, keys, where)
    return cls(**{key: _load_value(hints[key], raw[key], f"{where}.{key}") for key in keys})


def load_household(path: str | Path) -> HouseholdConfig:
    """Load household inputs from a YAML file.

    Args:
        path: Path to the YAML file, inside or outside the repository.

    Returns:
        The household inputs. Jobs are under `offer_a`, `offer_b`, and `partner`.

    Raises:
        ConfigError: If the file is not a mapping, a key is missing or unknown, or a value is
            invalid.
    """
    path = Path(path).expanduser()
    raw = _read_yaml_mapping(path)
    sections = [f.name for f in fields(HouseholdConfig)]
    _check_keys(raw, sections, str(path))
    hints = get_type_hints(HouseholdConfig)
    household = HouseholdConfig(
        **{name: _load_value(hints[name], raw[name], f"{path}: {name}") for name in sections}
    )

    if household.estate_charge.index_type not in ("rpi", "cpi", "fixed_pct"):
        raise ConfigError(f"{path}: estate_charge.index_type must be rpi, cpi, or fixed_pct.")
    if len(household.housing.goal.budget_report_months) != 3:
        raise ConfigError(f"{path}: housing.goal.budget_report_months must have three months.")
    _check_scenarios(household.scenarios, f"{path}: scenarios")
    return household


def _check_scenarios(scenarios: tuple[ScenarioConfig, ...], where: str) -> None:
    """Raise if there are no scenarios or a scenario has an invalid setting."""
    if not scenarios:
        raise ConfigError(f"{where} must list at least one scenario.")
    names: set[str] = set()
    for i, scenario in enumerate(scenarios):
        item = f"{where}[{i}]"
        if scenario.name in names:
            raise ConfigError(f"{item}.name repeats an earlier scenario name.")
        names.add(scenario.name)
        if scenario.offer_key not in ("offer_a", "offer_b"):
            raise ConfigError(f"{item}.offer_key must be offer_a or offer_b.")
        if scenario.ltv_mode not in ("lump_always", "lump_if_under_trigger"):
            raise ConfigError(f"{item}.ltv_mode must be lump_always or lump_if_under_trigger.")


def _config_file(folder: Path, kind: str) -> Path:
    """Return the `<kind>.yaml` or `example_<kind>.yaml` file in a folder."""
    candidates = [folder / f"{kind}.yaml", folder / f"example_{kind}.yaml"]
    found = [path for path in candidates if path.exists()]
    if len(found) > 1:
        raise ConfigError(f"{folder}: keep only one of {kind}.yaml and example_{kind}.yaml.")
    if not found:
        raise ConfigError(f"{folder}: no {kind}.yaml or example_{kind}.yaml file.")
    return found[0]


def load_config_set(folder: str | Path = DEFAULT_CONFIG_FOLDER) -> ConfigSet:
    """Load the household and market files from one folder.

    Each file is named `household.yaml` or `market.yaml`, or keeps the `example_` name used in
    `configs/`.

    Args:
        folder: A local folder holding both files. Defaults to the repository's `configs/`.

    Returns:
        The household and market inputs.

    Raises:
        ConfigError: If the folder is missing, a file is missing or duplicated, or a file is
            invalid.
    """
    folder = Path(folder).expanduser()
    if not folder.is_dir():
        raise ConfigError(f"{folder}: config folder not found.")
    return ConfigSet(
        household=load_household(_config_file(folder, "household")),
        market=load_market_priors(_config_file(folder, "market")),
    )
