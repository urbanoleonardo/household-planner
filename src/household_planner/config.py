"""Frozen config dataclasses and their YAML loaders."""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import MISSING, Field, dataclass, fields, is_dataclass, replace
from pathlib import Path
from types import NoneType, UnionType
from typing import Any, Union, get_args, get_origin, get_type_hints

import yaml

DEFAULT_CONFIG_FOLDER = Path(__file__).resolve().parents[2] / "configs"


class ConfigError(ValueError):
    """Raised when a config file is incomplete or malformed.

    Attributes:
        scenario: Name of the scenario the error is in, if any.
        event_id: Id of the event the error is in, if any.
        key: Config key the error is about, if known.
    """

    def __init__(
        self,
        message: str,
        scenario: str | None = None,
        event_id: str | None = None,
        key: str | None = None,
    ) -> None:
        super().__init__(message)
        self.scenario = scenario
        self.event_id = event_id
        self.key = key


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
    rsu_value_multiplier_mean: float
    rsu_value_multiplier_std: float
    rsu_value_multiplier_bounds: tuple[float, float]
    usd_to_gbp: float
    fixed_bills_cpi_multiplier: float
    weeks_per_month: float


def is_optional(item: Field[Any]) -> bool:
    """Return whether a config file may leave out a dataclass field, which then has a default."""
    return item.default is not MISSING


GROWTH_MODES = ("fixed", "linked")
GROWTH_DRIVERS = ("cpi",)
"""Economic drivers that linked growth can follow."""


@dataclass(frozen=True)
class GrowthSetting:
    """How an amount grows each year.

    Attributes:
        mode: `fixed` for a set yearly rate, or `linked` to follow a driver.
        rate: Yearly growth for `fixed`, or the margin added to the driver for `linked`.
        driver: Economic driver followed by `linked`. Ignored by `fixed`.
        variation_std: Standard deviation of personal variation. 0 turns it off.
    """

    mode: str
    rate: float
    driver: str = "cpi"
    variation_std: float = 0.0


@dataclass(frozen=True)
class SpendingItem:
    """A named monthly spending amount that starts at month 0.

    Attributes:
        id: Identifier, unique among spending items and savings pots.
        name: Label for display.
        monthly_gbp: Monthly amount at the start of the simulation.
        growth: How `monthly_gbp` grows from the start of the simulation.
        end: First month the item is no longer spent, or `None` to spend it through the end.
    """

    id: str
    name: str
    monthly_gbp: float
    growth: GrowthSetting
    end: int | None = None


@dataclass(frozen=True)
class SavingsPot:
    """A named monthly saving toward a target. The pot earns no return.

    Attributes:
        id: Identifier, unique among spending items and savings pots.
        name: Label for display.
        monthly_gbp: Most added in a month, at the start of the simulation.
        target_gbp: Balance at which the pot stops filling.
        start: First month of saving, or `None` for month 0.
        end: First month saving stops, or `None` to save through the end.
        growth: Optional growth of `monthly_gbp` from the start of the simulation.
    """

    id: str
    name: str
    monthly_gbp: float
    target_gbp: float
    start: int | None = None
    end: int | None = None
    growth: GrowthSetting | None = None


@dataclass(frozen=True)
class SpendingConfig:
    """Monthly household spending and occasional one-off costs.

    Each `_growth` setting is optional. Without it, that item keeps its original behavior.
    `items` are named spending amounts that start at month 0.
    """

    living_monthly_gbp: float
    living_floor_monthly_gbp: float
    living_noise_std_gbp: float
    fixed_bills_monthly_gbp: float
    discretionary_monthly_gbp: float
    shock_annual_probability: float
    shock_min_gbp: float
    shock_max_gbp: float
    items: tuple[SpendingItem, ...]
    living_growth: GrowthSetting | None = None
    fixed_bills_growth: GrowthSetting | None = None
    discretionary_growth: GrowthSetting | None = None
    shock_growth: GrowthSetting | None = None


@dataclass(frozen=True)
class EmergencyFundConfig:
    """Cash reserve targets and the level counted as cash stress."""

    initial_target_gbp: float
    later_target_gbp: float
    switch_month: int
    cash_stress_threshold_gbp: float


@dataclass(frozen=True)
class EstateChargeSettings:
    """Monthly estate charge and how it rises each year.

    `enabled` turns the charge on in ordinary spending. A missing value is off.
    """

    initial_monthly_gbp: float
    index_type: str
    fixed_annual_pct: float
    annual_reset_month: int
    enabled: bool = False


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


Rule = tuple[Callable[[Any], bool], str]
"""A check on one value and the problem reported when it fails."""

POSITIVE: Rule = (lambda v: v > 0, "must be above 0.")
NON_NEGATIVE: Rule = (lambda v: v >= 0, "must be 0 or more.")
SHARE: Rule = (lambda v: 0 <= v <= 1, "must be between 0 and 1.")
MONTH_OF_YEAR: Rule = (lambda v: 0 <= v <= 11, "must be between 0 and 11.")
CORRELATION: Rule = (lambda v: -1 <= v <= 1, "must be between -1 and 1.")
ORDERED: Rule = (lambda v: v[0] <= v[1], "must have the low value first.")


def invalid_value(config: Any, rules: Mapping[str, Rule]) -> tuple[str, str] | None:
    """Return the first field that breaks its rule and the problem, or `None`."""
    for key, (check, problem) in rules.items():
        if not check(getattr(config, key)):
            return key, problem
    return None


def check_event_values(
    config: Any, rules: Mapping[str, Rule], scenario: str, event_id: str, prefix: str = "config"
) -> None:
    """Check an event's values against its rules.

    Raises:
        ConfigError: If a value breaks its rule.
    """
    problem = invalid_value(config, rules)
    if problem:
        key = f"{prefix}.{problem[0]}"
        message = f"scenario '{scenario}', event '{event_id}', {key}: {problem[1]}"
        raise ConfigError(message, scenario, event_id, key)


GROWTH_RULES: dict[str, Rule] = {
    "mode": (lambda v: v in GROWTH_MODES, "must be fixed or linked."),
    "rate": (lambda v: v > -1, "must be above -1."),
    "driver": (lambda v: v in GROWTH_DRIVERS, f"must be one of: {', '.join(GROWTH_DRIVERS)}."),
    "variation_std": NON_NEGATIVE,
}


def check_event_growth(
    growth: GrowthSetting | None, scenario: str, event_id: str, key: str = "growth"
) -> None:
    """Check an event's optional growth setting.

    Raises:
        ConfigError: If a value of the setting is invalid.
    """
    if growth is not None:
        check_event_values(growth, GROWTH_RULES, scenario, event_id, f"config.{key}")


def check_market_priors(
    priors: MarketPriors, where: str = "market", scenario: str | None = None
) -> None:
    """Check the ranges of the market assumptions.

    Raises:
        ConfigError: If a value is out of range.
    """
    names = [f.name for f in fields(MarketPriors)]
    rules: dict[str, Rule] = {name: NON_NEGATIVE for name in names if name.endswith("_std")}
    rules |= {name: ORDERED for name in names if name.endswith("_bounds")}
    rules |= {
        "macro_correlation": CORRELATION,
        "isa_macro_loading": (
            lambda v: abs(v * priors.macro_correlation) <= 1,
            "times macro_correlation must be between -1 and 1.",
        ),
        "min_remaining_term_months": POSITIVE,
        "usd_to_gbp": POSITIVE,
        "weeks_per_month": POSITIVE,
        "isa_tail_df": (lambda v: v > 2, "must be above 2."),
        "mortgage_rate_triangle": (
            lambda v: v[0] <= v[1] <= v[2] and v[0] < v[2],
            "must rise from low to high.",
        ),
        "mortgage_rate_mapping_bounds": (
            lambda v: 0 <= v[0] <= v[1] <= 1,
            "must be ordered and between 0 and 1.",
        ),
    }
    problem = invalid_value(priors, rules)
    if problem:
        raise located_error(where, *problem, scenario=scenario)


def load_market_priors(path: str | Path) -> MarketPriors:
    """Load market assumptions from a YAML file.

    Args:
        path: Path to the YAML file, inside or outside the repository.

    Returns:
        The market assumptions in the file.

    Raises:
        ConfigError: If the file is not a mapping, a key is missing or unknown, or a value has
            the wrong type, shape, or range.
    """
    path = Path(path).expanduser()
    return market_priors_from_mapping(_read_yaml_mapping(path), str(path))


RETIRED_MARKET_KEYS = frozenset({"spillover_tax_rate"})
"""Market keys that older files may still set. Their values are ignored."""


def market_priors_from_mapping(raw: object, where: str = "market") -> MarketPriors:
    """Build market assumptions from a plain mapping with the layout of a market file.

    Args:
        raw: The mapping of market keys to values. Retired keys are ignored.
        where: Name of the input used in error messages.

    Returns:
        The market assumptions in the mapping.

    Raises:
        ConfigError: If the input is not a mapping, a key is missing or unknown, or a value has
            the wrong type, shape, or range.
    """
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: expected a mapping of config keys.")
    keys = [f.name for f in fields(MarketPriors)]
    raw = {key: value for key, value in raw.items() if key not in RETIRED_MARKET_KEYS}
    _check_keys(raw, keys, where)

    hints = get_type_hints(MarketPriors)
    values: dict[str, Any] = {}
    for key in keys:
        label = f"{where}: '{key}'"
        if hints[key] is int:
            values[key] = _integer(raw[key], label)
        elif get_origin(hints[key]) is tuple:
            values[key] = _numbers(raw[key], label)
            shape = get_args(hints[key])
            if shape[-1] is not Ellipsis and len(values[key]) != len(shape):
                count = {2: "two", 3: "three"}[len(shape)]
                raise ConfigError(f"{label} must have {count} values.")
        else:
            values[key] = _number(raw[key], label)

    priors = MarketPriors(**values)
    check_market_priors(priors, where)
    return priors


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


def _load_union(options: tuple[Any, ...], raw: object, where: str) -> Any:
    """Convert a YAML value to the matching option of a union, such as an optional month."""
    choices = [option for option in options if option is not NoneType]
    if raw is None and len(choices) < len(options):
        return None
    if len(choices) == 1:
        return _load_value(choices[0], raw, where)
    for option in choices:
        if is_dataclass(option) and isinstance(raw, dict):
            return _load_section(option, raw, where)
    scalars = [option for option in choices if option in _SCALAR_PARSERS]
    if len(scalars) == 1 and len(scalars) + 1 == len(choices):
        return _SCALAR_PARSERS[scalars[0]](raw, where)
    raise TypeError(f"No config parser for union {options}.")


def _load_value(field_type: Any, raw: object, where: str) -> Any:
    """Convert a YAML value to the type of a config field."""
    if get_origin(field_type) in (Union, UnionType):
        return _load_union(get_args(field_type), raw, where)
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


def _load_section(cls: Any, raw: object, where: str) -> Any:
    """Build a dataclass from a mapping whose keys match its fields.

    Nested dataclasses are read from nested mappings and tuples from lists.
    """
    if not isinstance(raw, dict):
        raise ConfigError(f"{where} must be a mapping of config keys.")
    hints = get_type_hints(cls)
    keys = [f.name for f in fields(cls) if f.name in raw or not is_optional(f)]
    _check_keys(raw, keys, where)
    return cls(**{key: _load_value(hints[key], raw[key], f"{where}.{key}") for key in keys})


def _config_file(folder: Path, kind: str) -> Path:
    """Return the `<kind>.yaml` or `example_<kind>.yaml` file in a folder."""
    candidates = [folder / f"{kind}.yaml", folder / f"example_{kind}.yaml"]
    found = [path for path in candidates if path.exists()]
    if len(found) > 1:
        raise ConfigError(f"{folder}: keep only one of {kind}.yaml and example_{kind}.yaml.")
    if not found:
        raise ConfigError(f"{folder}: no {kind}.yaml or example_{kind}.yaml file.")
    return found[0]


EQUITY_INDICES = ("equity_us_large_cap", "equity_developed")
BOND_INDEX = "bond_returns"
INVESTMENT_INDICES = (*EQUITY_INDICES, BOND_INDEX)
"""Indices an investment holding can follow."""


@dataclass(frozen=True)
class Holding:
    """One index in an account's investment mix.

    Attributes:
        index: One of `INVESTMENT_INDICES`.
        weight: Share of the account held in this index.
        annual_fee: Yearly fund fee.
        hedged: Whether the holding is currency-hedged.
    """

    index: str
    weight: float
    annual_fee: float = 0.0
    hedged: bool = False


HOLDING_RULES: dict[str, Rule] = {
    "index": (
        lambda v: v in INVESTMENT_INDICES,
        f"must be one of: {', '.join(INVESTMENT_INDICES)}.",
    ),
    "weight": (lambda v: 0 < v <= 1, "must be above 0 and at most 1."),
    "annual_fee": (lambda v: 0 <= v < 1, "must be at least 0 and below 1."),
}


def _check_mix(mix: tuple[Holding, ...] | None, key: str, where: str, scenario: str | None) -> None:
    """Check that an optional investment mix is valid and its weights add up to 1."""
    if mix is None:
        return
    for i, holding in enumerate(mix):
        problem = invalid_value(holding, HOLDING_RULES)
        if problem:
            raise located_error(where, f"{key}[{i}].{problem[0]}", problem[1], scenario)
    if not math.isclose(sum(holding.weight for holding in mix), 1.0, abs_tol=1e-9):
        raise located_error(where, key, "weights must add up to 1.", scenario)


@dataclass(frozen=True)
class CurrentJob:
    """The job a member holds when the simulation starts.

    A config file writes the job's settings and `end` side by side.

    Attributes:
        config: The job's settings, of the `job` event's config type.
        end: First month without this job, or `None` to keep it.
    """

    config: Any
    end: Any = None


@dataclass(frozen=True)
class MemberConfig:
    """One adult in the household.

    `pension_mix` optionally sets the pension's investments when saved investment fits run.
    `current_job` optionally holds the member's job at month 0.
    """

    id: str
    name: str
    pension_gbp: float
    pension_mix: tuple[Holding, ...] | None = None
    current_job: CurrentJob | None = None


@dataclass(frozen=True)
class LiquidBalances:
    """Cash and ISA balances at the start of the simulation.

    `isa_mix` optionally sets the ISA's investments when saved investment fits run.
    """

    cash_gbp: float
    isa_gbp: float
    isa_mix: tuple[Holding, ...] | None = None


PROPERTY_TYPES = ("all", "detached", "semi_detached", "terraced", "flat")
"""Property types that house price growth can follow."""


LTV_MODES = ("lump_always", "lump_if_under_trigger")
"""Ways the first remortgage can pay the loan down toward the target loan-to-value."""


@dataclass(frozen=True)
class RemortgageConfig:
    """How the current home's mortgage is refinanced.

    Attributes:
        fixed_until: Month when the current fixed rate ends and the first remortgage happens.
        ltv_pot_monthly_gbp: Monthly saving toward the remortgage paydown.
        target_ltv: Loan-to-value aimed for at the first remortgage.
        interval_months: Months later fixed rates last.
        ltv_mode: `lump_always` or `lump_if_under_trigger`.
        lump_trigger_gbp: Largest paydown that `lump_if_under_trigger` makes.
    """

    fixed_until: int
    ltv_pot_monthly_gbp: float
    target_ltv: float
    interval_months: int
    ltv_mode: str
    lump_trigger_gbp: float


@dataclass(frozen=True)
class LoanConfig:
    """The current home and mortgage at the start of the simulation.

    `area` and `property_type` optionally choose the saved house price fit the home follows.
    `remortgage` optionally refinances the mortgage. Without it, the loan keeps its initial
    rate and payment. The home's value starts from `purchase_price_gbp`.
    """

    purchase_price_gbp: float
    current_balance_gbp: float
    initial_rate: float
    remaining_months: int
    monthly_payment_gbp: float
    area: str | None = None
    property_type: str | None = None
    remortgage: RemortgageConfig | None = None


@dataclass(frozen=True)
class RentConfig:
    """Monthly rent at the start of the simulation.

    A rent start has no mortgage, purchase price, or remortgage. The rent is in
    today's money and follows cumulative CPI.
    """

    monthly_gbp: float


COUNTRIES = ("uk",)
"""Keys of the countries whose rules the simulator has, matching `jurisdictions.JURISDICTIONS`."""

DEFAULT_PENSION_TAX_RATE = 0.15
"""Effective tax rate on reported pensions when a household file gives none."""


@dataclass(frozen=True)
class StartingHousehold:
    """The household's situation at month 0 and its baseline spending.

    `country` is the registry key of the country rules used for the whole simulation.
    A household has one housing type: `mortgage` for a home it owns, or `rent` for a
    rented home. The other housing field is `None`.
    `pension_tax_rate` is the effective tax rate taken off every reported pension balance.
    """

    country: str
    members: tuple[MemberConfig, ...]
    starting_balances: LiquidBalances
    spending: SpendingConfig
    emergency_fund: EmergencyFundConfig
    savings_pots: tuple[SavingsPot, ...]
    estate_charge: EstateChargeSettings
    mortgage: LoanConfig | None = None
    rent: RentConfig | None = None
    pension_tax_rate: float = DEFAULT_PENSION_TAX_RATE


@dataclass(frozen=True)
class Override:
    """A replacement for one scalar value of the starting household."""

    key: str
    value: float | int | bool | str | Mapping[str, Any] | None


@dataclass(frozen=True)
class EventScenario:
    """One scenario as written in an event-based household file."""

    name: str
    events: tuple[Any, ...]
    remove_events: tuple[str, ...]
    overrides: tuple[Override, ...]


CURRENT_MONTH = "current"
"""The `start_month` value that starts the simulation in the current month."""
DEFAULT_SIMULATION_MONTHS = 60
"""Length of the simulation when a household file gives none."""
MAX_SIMULATION_MONTHS = 600
"""Longest simulation a household file can ask for."""


@dataclass(frozen=True)
class EventHousehold:
    """All inputs read from one event-based household file.

    Attributes:
        start_month: Calendar month of simulation month 0, shared by every scenario. Either a
            pinned YYYY-MM or `CURRENT_MONTH`.
        simulation_months: Number of simulated months, shared by every scenario.
        household: The starting household.
        shared_events: Events shared by every scenario.
        scenarios: The scenarios in file order.
    """

    start_month: str
    simulation_months: int
    household: StartingHousehold
    shared_events: tuple[Any, ...]
    scenarios: tuple[EventScenario, ...]


@dataclass(frozen=True)
class EventSchema:
    """The dataclasses used to build events.

    Attributes:
        event: Envelope with `id`, `type`, `name`, `timing`, and `config`.
        timing: Timing dataclass of the envelope.
        configs: Config dataclass of each event type.
    """

    event: type[Any]
    timing: type[Any]
    configs: Mapping[str, type[Any]]


def located_error(
    where: str,
    key: str,
    problem: str,
    scenario: str | None = None,
    event_id: str | None = None,
) -> ConfigError:
    """Build a config error that names and records its scenario, event, and key."""
    parts = [where]
    if scenario is not None:
        parts.append(f"scenario '{scenario}'")
    if event_id is not None:
        parts.append(f"event '{event_id}'")
    return ConfigError(f"{', '.join(parts)}, {key}: {problem}", scenario, event_id, key)


def _relocate(
    error: ConfigError, where: str, key: str, scenario: str | None, event_id: str | None
) -> ConfigError:
    """Turn an error from the generic loader into a located error."""
    message = str(error)
    location, _, problem = message.partition(": ")
    if problem.startswith(("missing required key", "unknown key")):
        name = problem.partition(": ")[2].split(",")[0].rstrip(".")
        full = f"{location}.{name}" if location else name
        return located_error(where, full, problem, scenario, event_id)
    location, _, problem = message.partition(" must be ")
    return located_error(where, location or key, f"must be {problem}", scenario, event_id)


def _located_value(
    field_type: Any,
    raw: object,
    key: str,
    where: str,
    scenario: str | None = None,
    event_id: str | None = None,
) -> Any:
    """Load a value and report any error with its location."""
    try:
        return _load_value(field_type, raw, key)
    except ConfigError as error:
        raise _relocate(error, where, key, scenario, event_id) from error


def _located_mapping(
    raw: object,
    keys: Collection[str],
    key: str,
    where: str,
    scenario: str | None = None,
    event_id: str | None = None,
) -> dict[str, Any]:
    """Check a mapping's keys and report any error with its location."""
    if not isinstance(raw, dict):
        raise located_error(where, key, "must be a mapping of config keys.", scenario, event_id)
    prefix = f"{key}." if key else ""
    for name in keys:
        if name not in raw:
            raise located_error(
                where, f"{prefix}{name}", "missing required key.", scenario, event_id
            )
    for name in raw:
        if name not in keys:
            raise located_error(where, f"{prefix}{name}", "unknown key.", scenario, event_id)
    return raw


def _located_housing_mapping(
    raw: object, required: Collection[str], housing_keys: Collection[str], where: str
) -> dict[str, Any]:
    """Check household keys, allowing one of the housing sections."""
    if not isinstance(raw, dict):
        raise located_error(where, "", "must be a mapping of config keys.")
    for name in required:
        if name not in raw:
            raise located_error(where, name, "missing required key.")
    allowed = {*required, *housing_keys}
    for name in raw:
        if name not in allowed:
            raise located_error(where, str(name), "unknown key.")
    return raw


def _load_housing(
    raw: Mapping[str, Any], where: str
) -> tuple[LoanConfig | None, RentConfig | None]:
    """Load the mortgage or the rent of a starting household."""
    has_mortgage = "mortgage" in raw
    has_rent = "rent" in raw
    if has_mortgage and has_rent:
        raise located_error(where, "rent", "cannot be set together with mortgage.")
    if has_rent:
        return None, _located_value(RentConfig, raw["rent"], "rent", where)
    if has_mortgage:
        return _located_value(LoanConfig, raw["mortgage"], "mortgage", where), None
    raise located_error(where, "mortgage", "missing required key.")


def _located_list(raw: object, key: str, where: str, scenario: str | None = None) -> list[Any]:
    """Check that a value is a list."""
    if not isinstance(raw, list):
        raise located_error(where, key, "must be a list.", scenario)
    return raw


def _load_events(
    raw: object, key: str, schema: EventSchema, where: str, scenario: str | None = None
) -> tuple[Any, ...]:
    """Load a list of events, choosing each config dataclass by the event's type."""
    events = []
    seen: set[str] = set()
    for i, item in enumerate(_located_list(raw, key, where, scenario)):
        label = f"{key}[{i}]"
        if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].strip():
            label = item["id"]
        item = _located_mapping(
            item, ("id", "type", "name", "timing", "config"), "", where, scenario, label
        )
        event_id = _located_value(str, item["id"], "id", where, scenario, label)
        if event_id in seen:
            raise located_error(where, "id", "repeats an earlier event id.", scenario, event_id)
        seen.add(event_id)
        type_name = _located_value(str, item["type"], "type", where, scenario, event_id)
        if type_name not in schema.configs:
            raise located_error(
                where, "type", f"unknown event type '{type_name}'.", scenario, event_id
            )
        events.append(
            schema.event(
                id=event_id,
                type=type_name,
                name=_located_value(str, item["name"], "name", where, scenario, event_id),
                timing=_located_value(
                    schema.timing, item["timing"], "timing", where, scenario, event_id
                ),
                config=_located_value(
                    schema.configs[type_name], item["config"], "config", where, scenario, event_id
                ),
            )
        )
    return tuple(events)


def _load_override(raw: object, key: str, where: str, scenario: str) -> Override:
    """Load one override, keeping its raw scalar value for later checking."""
    raw = _located_mapping(raw, ("key", "value"), key, where, scenario)
    target = _located_value(str, raw["key"], f"{key}.key", where, scenario)
    value = raw["value"]
    parts = target.split(".")
    current_job = parts[0] == "members" and parts[2:3] == ["current_job"]
    goal = (parts[0] == "spending" and parts[1:2] == ["items"] and len(parts) >= 3) or (
        parts[0] == "savings_pots" and len(parts) >= 2
    )
    home = parts[:2] == ["mortgage", "remortgage"]
    if (current_job or goal or home) and (value is None or isinstance(value, dict)):
        return Override(target, value)
    if not isinstance(value, float | int | bool | str):
        raise located_error(where, f"{key}.value", "must be a single value.", scenario)
    return Override(target, value)


def _load_event_scenario(raw: object, key: str, schema: EventSchema, where: str) -> EventScenario:
    """Load one scenario of an event-based household file."""
    name = raw.get("name") if isinstance(raw, dict) else None
    label = name if isinstance(name, str) and name.strip() else key
    raw = _located_mapping(raw, ("name", "events", "remove_events", "overrides"), "", where, label)
    name = _located_value(str, raw["name"], "name", where, label)
    overrides = _located_list(raw["overrides"], "overrides", where, name)
    return EventScenario(
        name=name,
        events=_load_events(raw["events"], "events", schema, where, name),
        remove_events=_located_value(
            tuple[str, ...], raw["remove_events"], "remove_events", where, name
        ),
        overrides=tuple(
            _load_override(item, f"overrides[{i}]", where, name) for i, item in enumerate(overrides)
        ),
    )


def load_value(field_type: Any, raw: object, key: str, where: str, scenario: str) -> Any:
    """Load one config value of a scenario and report any error with its location."""
    return _located_value(field_type, raw, key, where, scenario)


_START_MONTH = re.compile(r"([0-9]{4})-([0-9]{2})")


def parse_start_month(value: object, where: str = "config") -> tuple[int, int]:
    """Return the year and month of a start month written as YYYY-MM.

    Raises:
        ConfigError: If the value is not a valid YYYY-MM month.
    """
    match = _START_MONTH.fullmatch(value) if isinstance(value, str) else None
    if match is not None:
        year, month = int(match[1]), int(match[2])
        if year >= 1 and 1 <= month <= 12:
            return year, month
    raise located_error(where, "start_month", "must be a month written as YYYY-MM.")


def check_start_month(value: object, where: str = "config") -> str:
    """Return a start month that is a pinned YYYY-MM or `CURRENT_MONTH`.

    Raises:
        ConfigError: If the value is neither.
    """
    if value == CURRENT_MONTH:
        return CURRENT_MONTH
    try:
        parse_start_month(value, where)
    except ConfigError as error:
        raise located_error(
            where, "start_month", f"must be a month written as YYYY-MM or {CURRENT_MONTH}."
        ) from error
    return str(value)


def check_simulation_months(value: object, where: str = "config") -> int:
    """Return a valid simulation length in months.

    Raises:
        ConfigError: If the value is not a whole number from 1 to `MAX_SIMULATION_MONTHS`.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise located_error(where, "simulation_months", "must be a whole number of months.")
    if not 1 <= value <= MAX_SIMULATION_MONTHS:
        raise located_error(
            where, "simulation_months", f"must be between 1 and {MAX_SIMULATION_MONTHS} months."
        )
    return value


def load_event_household(path: str | Path, schema: EventSchema) -> EventHousehold:
    """Load a household file in the event-based format.

    Args:
        path: Path to the YAML file, inside or outside the repository.
        schema: The event envelope, timing, and config dataclasses.

    Returns:
        The simulation period, the starting household, the shared events, and the scenarios.

    Raises:
        ConfigError: If the file is invalid. The error records its scenario, event, and key.
    """
    path = Path(path).expanduser()
    return event_household_from_mapping(_read_yaml_mapping(path), schema, str(path))


def _load_members(raw: object, schema: EventSchema, where: str) -> tuple[MemberConfig, ...]:
    """Load the members and their current jobs."""
    members = []
    for i, item in enumerate(_located_list(raw, "members", where)):
        key = f"members[{i}]"
        job = None
        if isinstance(item, dict) and item.get("current_job") is not None:
            job = _load_current_job(item["current_job"], schema, f"{key}.current_job", where)
            item = item | {"current_job": None}
        member = _located_value(MemberConfig, item, key, where)
        if job is not None:
            member = replace(member, current_job=job)
        members.append(member)
    return tuple(members)


def _load_current_job(raw: object, schema: EventSchema, key: str, where: str) -> CurrentJob:
    """Load a current job from its job settings and optional end."""
    if not isinstance(raw, dict):
        raise located_error(where, key, "must be a mapping of config keys.")
    if "job" not in schema.configs:
        raise located_error(where, key, "needs the job event type.")
    settings = {name: value for name, value in raw.items() if name != "end"}
    end_type = get_type_hints(schema.timing)["end"]
    return CurrentJob(
        _located_value(schema.configs["job"], settings, key, where),
        _located_value(end_type, raw.get("end"), f"{key}.end", where),
    )


def event_household_from_mapping(
    raw: object, schema: EventSchema, where: str = "household"
) -> EventHousehold:
    """Build household inputs from a plain mapping with the layout of a household file.

    Args:
        raw: The mapping of household keys to values.
        schema: The event envelope, timing, and config dataclasses.
        where: Name of the input used in error messages.

    Returns:
        The simulation period, the starting household, the shared events, and the scenarios.

    Raises:
        ConfigError: If the mapping is invalid. The error records its scenario, event, and key.
    """
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: expected a mapping of config keys.")
    sections = [f.name for f in fields(StartingHousehold)]
    housing_keys = ("mortgage", "rent")
    raw = _located_housing_mapping(
        {
            "start_month": CURRENT_MONTH,
            "simulation_months": DEFAULT_SIMULATION_MONTHS,
            "pension_tax_rate": DEFAULT_PENSION_TAX_RATE,
        }
        | raw,
        (
            "start_month",
            "simulation_months",
            *(name for name in sections if name not in housing_keys),
            "shared_events",
            "scenarios",
        ),
        housing_keys,
        where,
    )
    start_month = check_start_month(raw["start_month"], where)
    simulation_months = check_simulation_months(raw["simulation_months"], where)
    hints = get_type_hints(StartingHousehold)
    values = {
        name: _located_value(hints[name], raw[name], name, where)
        for name in sections
        if name not in ("members", *housing_keys)
    }
    values["members"] = _load_members(raw["members"], schema, where)
    values["mortgage"], values["rent"] = _load_housing(raw, where)
    household = StartingHousehold(**values)
    if not household.members:
        raise located_error(where, "members", "must list at least one member.")
    ids = [member.id for member in household.members]
    if len(set(ids)) != len(ids):
        raise located_error(where, "members", "member ids must be unique.")
    check_starting_household(household, where)

    shared = _load_events(raw["shared_events"], "shared_events", schema, where, "shared_events")
    items = _located_list(raw["scenarios"], "scenarios", where)
    if not items:
        raise located_error(where, "scenarios", "must list at least one scenario.")
    scenarios = tuple(
        _load_event_scenario(item, f"scenarios[{i}]", schema, where) for i, item in enumerate(items)
    )
    names: set[str] = set()
    for scenario in scenarios:
        if scenario.name in names:
            raise located_error(where, "name", "repeats an earlier scenario name.", scenario.name)
        names.add(scenario.name)
    return EventHousehold(start_month, simulation_months, household, shared, scenarios)


def check_starting_household(
    household: StartingHousehold, where: str, scenario: str | None = None
) -> None:
    """Check the values of a starting household."""
    if household.country not in COUNTRIES:
        known = ", ".join(COUNTRIES)
        raise located_error(
            where, "country", f"unknown country '{household.country}'; use {known}.", scenario
        )
    problem = invalid_value(household, {"pension_tax_rate": SHARE})
    if problem:
        raise located_error(where, *problem, scenario=scenario)
    if household.estate_charge.index_type not in ("rpi", "cpi", "fixed_pct"):
        raise located_error(
            where, "estate_charge.index_type", "must be rpi, cpi, or fixed_pct.", scenario
        )
    sections: list[tuple[str, Any, dict[str, Rule]]] = [
        (f"members.{member.id}", member, {"pension_gbp": NON_NEGATIVE})
        for member in household.members
    ]
    sections += [
        ("starting_balances", household.starting_balances, _non_negative(LiquidBalances)),
        (
            "spending",
            household.spending,
            {name: rule for name, rule in _non_negative(SpendingConfig).items() if name != "items"}
            | {
                "shock_max_gbp": (
                    lambda v: v >= household.spending.shock_min_gbp,
                    "must be at least shock_min_gbp.",
                )
            },
        ),
        ("emergency_fund", household.emergency_fund, _non_negative(EmergencyFundConfig)),
        (
            "estate_charge",
            household.estate_charge,
            {"initial_monthly_gbp": NON_NEGATIVE, "annual_reset_month": MONTH_OF_YEAR},
        ),
    ]
    if household.mortgage is not None and household.rent is not None:
        raise located_error(where, "rent", "cannot be set together with mortgage.", scenario)
    if household.mortgage is None and household.rent is None:
        raise located_error(where, "mortgage", "missing required key.", scenario)
    if household.rent is not None:
        sections.append(("rent", household.rent, {"monthly_gbp": NON_NEGATIVE}))
    if household.mortgage is not None:
        sections.append(
            (
                "mortgage",
                household.mortgage,
                {
                    name: rule
                    for name, rule in _non_negative(LoanConfig).items()
                    if name != "remortgage"
                }
                | {
                    "purchase_price_gbp": POSITIVE,
                    "remaining_months": POSITIVE,
                    "area": (
                        lambda v: v is None or (bool(v.strip()) and "." not in v),
                        "must be an area code without dots.",
                    ),
                    "property_type": (
                        lambda v: v is None or v in PROPERTY_TYPES,
                        f"must be one of: {', '.join(PROPERTY_TYPES)}.",
                    ),
                },
            )
        )
        remortgage = household.mortgage.remortgage
        if remortgage is not None:
            sections.append(
                (
                    "mortgage.remortgage",
                    remortgage,
                    {
                        "fixed_until": NON_NEGATIVE,
                        "ltv_pot_monthly_gbp": NON_NEGATIVE,
                        "target_ltv": SHARE,
                        "interval_months": POSITIVE,
                        "lump_trigger_gbp": NON_NEGATIVE,
                        "ltv_mode": (
                            lambda v: v in LTV_MODES,
                            "must be lump_always or lump_if_under_trigger.",
                        ),
                    },
                )
            )
    sections += [
        (f"spending.{f.name}", growth, GROWTH_RULES)
        for f in fields(SpendingConfig)
        if is_optional(f) and (growth := getattr(household.spending, f.name)) is not None
    ]
    for prefix, section, rules in sections:
        problem = invalid_value(section, rules)
        if problem:
            raise located_error(where, f"{prefix}.{problem[0]}", problem[1], scenario)
    _check_goals(household, where, scenario)
    _check_mix(household.starting_balances.isa_mix, "starting_balances.isa_mix", where, scenario)
    for member in household.members:
        _check_mix(member.pension_mix, f"members.{member.id}.pension_mix", where, scenario)
        job = member.current_job
        if job is not None and getattr(job.config, "member", member.id) != member.id:
            raise located_error(
                where,
                f"members.{member.id}.current_job.member",
                f"must be '{member.id}'.",
                scenario,
            )


def require_mortgage(
    household: StartingHousehold, where: str = "household", scenario: str | None = None
) -> LoanConfig:
    """Return the current mortgage.

    Raises:
        ConfigError: If the household rents and has no mortgage.
    """
    if household.mortgage is None:
        raise located_error(where, "mortgage", "a rent household has no mortgage.", scenario)
    return household.mortgage


def _check_goals(household: StartingHousehold, where: str, scenario: str | None) -> None:
    """Check spending items, savings pots, and that their ids are unique."""
    seen: set[str] = set()
    for i, item in enumerate(household.spending.items):
        key = f"spending.items[{i}]"
        _check_goal_id(item.id, key, seen, where, scenario)
        problem = invalid_value(item, {"monthly_gbp": NON_NEGATIVE})
        if problem:
            raise located_error(where, f"{key}.{problem[0]}", problem[1], scenario)
        problem = invalid_value(item.growth, GROWTH_RULES)
        if problem:
            raise located_error(where, f"{key}.growth.{problem[0]}", problem[1], scenario)
        if item.end is not None and item.end <= 0:
            raise located_error(where, f"{key}.end", "must be after month 0.", scenario)
    for i, pot in enumerate(household.savings_pots):
        key = f"savings_pots[{i}]"
        _check_goal_id(pot.id, key, seen, where, scenario)
        problem = invalid_value(pot, {"monthly_gbp": NON_NEGATIVE, "target_gbp": NON_NEGATIVE})
        if problem:
            raise located_error(where, f"{key}.{problem[0]}", problem[1], scenario)
        start = 0 if pot.start is None else pot.start
        if start < 0:
            raise located_error(where, f"{key}.start", "must be 0 or more.", scenario)
        if pot.end is not None and pot.end <= start:
            raise located_error(where, f"{key}.end", "must be after the start month.", scenario)
        if pot.growth is not None:
            problem = invalid_value(pot.growth, GROWTH_RULES)
            if problem:
                raise located_error(where, f"{key}.growth.{problem[0]}", problem[1], scenario)


def _check_goal_id(
    goal_id: str, key: str, seen: set[str], where: str, scenario: str | None
) -> None:
    """Refuse a blank or repeated spending item or savings pot id."""
    if not goal_id.strip():
        raise located_error(where, f"{key}.id", "must be a non-empty string.", scenario)
    if goal_id in seen:
        raise located_error(where, f"{key}.id", "repeats an earlier id.", scenario)
    seen.add(goal_id)


def _non_negative(cls: type) -> dict[str, Rule]:
    """Return a non-negative rule for every field of a dataclass."""
    return {f.name: NON_NEGATIVE for f in fields(cls) if not is_optional(f)}


MortgageState = LoanConfig
"""Name of `LoanConfig` used by the ledger."""


@dataclass(frozen=True)
class ConfigSet:
    """The household and market inputs read from one folder."""

    household: EventHousehold
    market: MarketPriors


def load_config_set(schema: EventSchema, folder: str | Path = DEFAULT_CONFIG_FOLDER) -> ConfigSet:
    """Load the household and market files from one folder.

    Each file is named `household.yaml` or `market.yaml`, or keeps the `example_` name used in
    `configs/`.

    Args:
        schema: The event envelope, timing, and config dataclasses.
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
        household=load_event_household(_config_file(folder, "household"), schema),
        market=load_market_priors(_config_file(folder, "market")),
    )
