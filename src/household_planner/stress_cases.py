"""Run the four named stress cases beside the Monte Carlo wealth range.

Each case is a separate simulation of the same household, period, path count, seed, and
saved-fit set as the quoted range. A market case replays the accepted path. Job loss pauses
the highest-paid job for six months. See `docs/modeling/stress-cases.md` and
`docs/modeling/temporary-job-loss.md`.
"""

from __future__ import annotations

import csv
import math
import re
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from xml.etree import ElementTree

import numpy as np

from household_planner.calendar import MONTHS_PER_YEAR, Calendar
from household_planner.config import ConfigError, MarketPriors
from household_planner.config_io import REPOSITORY_ROOT
from household_planner.engine import run_simulation
from household_planner.events.base import JobPause
from household_planner.events.scenario import ResolvedScenario
from household_planner.fits import SavedFit
from household_planner.house_prices_model import UNITED_KINGDOM
from household_planner.inflation_model import load_series
from household_planner.interest_rates_model import (
    BANK_RATE_SERIES,
    MORTGAGE_SERIES,
    SAVINGS_SERIES,
    load_rates,
)
from household_planner.investment_model import load_exchange_rate, load_french, load_gilt_yield
from household_planner.macro import CPI, RPI_GAP_POST_REFORM, RPI_GAP_PRE_REFORM, RPI_REFORM, Fits
from household_planner.market_paths import (
    GILT_YIELD,
    HOUSE_PRICES_NOMINAL,
    REFERENCE_MORTGAGE_RATE,
    RPI,
    SAVINGS_RATE,
    USD_TO_GBP,
)
from household_planner.rates import BANK_RATE
from household_planner.result import MarketPercentiles, SimulationResult
from household_planner.uk_averages import read_sheet

CRASH = "2008-style crash"
INFLATION = "2022-style inflation"
JOB_LOSS = "job loss"
BANK = "Bank of England stress path"
CASES = (CRASH, INFLATION, JOB_LOSS, BANK)

RATE_FLOOR = 0.0
CRASH_REFERENCE = "2007-09"
CRASH_MONTHS = 36
INFLATION_REFERENCE = "2021-12"
INFLATION_MONTHS = 24
BANK_QUARTERS = 20
BANK_MONTHS = 60
JOB_LOSS_MONTHS = 6

HPI_FILE = "UK-HPI-full-file-YYYY-MM.csv"
"""Name pattern of the monthly UK House Price Index full file."""
_HPI_NAME = re.compile(r"UK-HPI-full-file-(\d{4}-(?:0[1-9]|1[0-2]))\.csv")
DEVELOPED_FILE = "Developed_3_Factors_CSV.zip"
US_LARGE_CAP_FILE = "Portfolios_Formed_on_ME_CSV.zip"
EXCHANGE_FILE = "XUDLUSS.csv"
BANK_FILE = "variable-paths-for-the-2025-bank-capital-stress-test.xlsx"

EQUITY_DEVELOPED = "equity_developed"
EQUITY_US = "equity_us_large_cap"

_READ_ERRORS = (
    OSError,
    ValueError,
    KeyError,
    IndexError,
    csv.Error,
    zipfile.BadZipFile,
    ElementTree.ParseError,
)

_HISTORICAL = {
    CRASH: (CRASH_REFERENCE, CRASH_MONTHS, False),
    INFLATION: (INFLATION_REFERENCE, INFLATION_MONTHS, True),
}


@dataclass(frozen=True)
class StressCaseResult:
    """One stress case's ending typical total wealth.

    Attributes:
        case: The case name.
        scenario: The scenario that was run.
        end_wealth_p50: Median ending total wealth, in whole pounds of today's money.
    """

    case: str
    scenario: str
    end_wealth_p50: int


@dataclass(frozen=True)
class MarketStarts:
    """The ordinary run's starting market levels, as annual decimals or pounds per dollar."""

    bank_rate: float
    reference_mortgage_rate: float
    savings_rate: float
    gilt_yield: float
    usd_to_gbp: float


@dataclass(frozen=True)
class HistoricalSeries:
    """Monthly source values used to build a historical stress path.

    Rates and the gilt yield are annual decimals. CPI and RPI are index levels. House prices
    are average prices. Equity values are monthly returns in each index's own currency.
    `usd_to_gbp` is pounds per dollar.
    """

    cpi: Mapping[str, float]
    rpi: Mapping[str, float]
    bank_rate: Mapping[str, float]
    mortgage_rate: Mapping[str, float]
    savings_rate: Mapping[str, float]
    gilt_yield: Mapping[str, float]
    house_prices: Mapping[str, float]
    equity_developed: Mapping[str, float]
    equity_us_large_cap: Mapping[str, float]
    usd_to_gbp: Mapping[str, float]


@dataclass(frozen=True)
class BankOfEnglandScenario:
    """Quarterly levels of the 2025 Bank Capital Stress Test.

    Price and CPI figures are index levels. Bank Rate and the gilt yield are percentages.
    Keys are quarter labels such as `Q4 2024`.
    """

    cpi: Mapping[str, float]
    house_prices: Mapping[str, float]
    uk_equity: Mapping[str, float]
    us_equity: Mapping[str, float]
    bank_rate: Mapping[str, float]
    gilt_yield: Mapping[str, float]


def with_job_loss(scenario: ResolvedScenario, months: int | None = None) -> ResolvedScenario:
    """Return the scenario with its highest-paid job in month 0 paused for six months.

    A tie goes to the member listed first. A scenario with no job in month 0 is unchanged.
    """
    view = scenario.view(scenario.simulation_months if months is None else months)
    jobs = [e for e in view.events if e.type == "job" and e.timing.is_active(0)]
    if not jobs:
        return scenario
    main = min(jobs, key=lambda e: (-e.config.base_salary_gbp, view.members.index(e.config.member)))
    return replace(scenario, job_pause=JobPause(main.id, JOB_LOSS_MONTHS))


def find_hpi_file(folder: Path) -> Path | None:
    """Return the latest monthly UK House Price Index full file in `folder`, if any."""
    if not folder.is_dir():
        return None
    found = [p for p in folder.iterdir() if _HPI_NAME.fullmatch(p.name) and p.is_file()]
    return max(found, default=None)


def hpi_release(path: Path) -> str:
    """Return the `YYYY-MM` release month named by a UK House Price Index full file."""
    match = _HPI_NAME.fullmatch(path.name)
    if match is None:
        raise ConfigError(f"{path.name} is not named {HPI_FILE}.", key="sources")
    return match[1]


def check_source(path: Path) -> None:
    """Check that one downloaded source file can be read and covers every month needed.

    Raises:
        ConfigError: If the file cannot be read or lacks a month or quarter.
    """
    name = path.name
    if name == BANK_FILE:
        bank = load_bank_of_england(path.parent)
        quarters = ("Q4 2024", *_projection_quarters())
        levels = (
            bank.house_prices,
            bank.uk_equity,
            bank.us_equity,
            bank.bank_rate,
            bank.gilt_yield,
        )
        for series in levels:
            _require_quarters(series, quarters)
        earlier = tuple(_previous_year(q) for q in quarters[1:5])
        _require_quarters(bank.cpi, (*earlier, *quarters[1:]))
        return
    series = _read_source(path, CRASH)
    for case, (reference, window, _) in _HISTORICAL.items():
        needed = _window_months(reference, window)
        if name not in (DEVELOPED_FILE, US_LARGE_CAP_FILE):
            needed = (reference, *needed)
        for month in needed:
            _value(series, month, case, name)


def _require_quarters(series: Mapping[str, float], quarters: tuple[str, ...]) -> None:
    for quarter in quarters:
        _quarter(series, quarter, BANK, BANK_FILE)


def _read_source(path: Path, case: str) -> dict[str, float]:
    if path.name == DEVELOPED_FILE:
        return _french(path, ["Mkt-RF", "RF"], "developed equity", case)
    if path.name == US_LARGE_CAP_FILE:
        return _french(path, ["Hi 30"], "US large-cap equity", case)
    if path.name == EXCHANGE_FILE:
        return _exchange(path, case)
    return _house_prices(path, case)


def market_starts(fits: Fits) -> MarketStarts:
    """Return the starting market levels of a fitted run."""
    bank = _initial(fits, BANK_RATE, BANK_RATE)
    spread = _initial(fits, "mortgage_spread", "mortgage_spread")
    savings_spread = _initial(fits, "savings_spread", "savings_spread")
    return MarketStarts(
        bank_rate=bank,
        reference_mortgage_rate=max(RATE_FLOOR, bank + spread),
        savings_rate=max(RATE_FLOOR, bank - savings_spread),
        gilt_yield=_initial(fits, "bond_returns", GILT_YIELD),
        usd_to_gbp=_initial(fits, "usd_gbp", USD_TO_GBP),
    )


def historical_paths(
    case: str,
    series: HistoricalSeries,
    starts: MarketStarts,
    months: int,
    n_paths: int,
    ordinary: Mapping[str, np.ndarray],
) -> dict[str, np.ndarray]:
    """Build the supplied paths for a historical market case.

    Args:
        case: `2008-style crash` or `2022-style inflation`.
        series: Monthly source values, including the reference month.
        starts: The ordinary run's starting levels.
        months: Simulated months.
        n_paths: Simulated futures.
        ordinary: Month-by-month median of each supplied driver on the ordinary run.

    Returns:
        Supplied paths of shape (months, futures).

    Raises:
        ConfigError: If the case is unknown or a required source month is missing.
    """
    if case not in _HISTORICAL:
        raise ConfigError(f"{case}: not a historical stress case.", key="case")
    reference, window, with_savings = _HISTORICAL[case]
    used = min(months, window)
    months_used = _window_months(reference, used)
    paths = {
        CPI: _cpi_rates(series.cpi, months_used, case),
        RPI: _monthly_changes(series.rpi, reference, months_used, case, "RPI"),
        BANK_RATE: _shifted_rate(starts.bank_rate, series.bank_rate, reference, months_used, case),
        REFERENCE_MORTGAGE_RATE: _shifted_rate(
            starts.reference_mortgage_rate, series.mortgage_rate, reference, months_used, case
        ),
        GILT_YIELD: _shifted_rate(
            starts.gilt_yield, series.gilt_yield, reference, months_used, case
        ),
        HOUSE_PRICES_NOMINAL: _monthly_changes(
            series.house_prices, reference, months_used, case, "house prices"
        ),
        EQUITY_DEVELOPED: _levels(series.equity_developed, months_used, case, "developed equity"),
        EQUITY_US: _levels(series.equity_us_large_cap, months_used, case, "US large-cap equity"),
        USD_TO_GBP: _exchange_path(
            starts.usd_to_gbp, series.usd_to_gbp, reference, months_used, case
        ),
    }
    if with_savings:
        paths[SAVINGS_RATE] = _shifted_rate(
            starts.savings_rate, series.savings_rate, reference, months_used, case
        )
    return _finish(paths, ordinary, months, n_paths, case)


def bank_of_england_paths(
    scenario: BankOfEnglandScenario,
    starts: MarketStarts,
    fits: Fits,
    calendar: Calendar,
    months: int,
    n_paths: int,
    ordinary: Mapping[str, np.ndarray],
) -> dict[str, np.ndarray]:
    """Build the supplied paths for the Bank of England stress case."""
    used = min(months, BANK_MONTHS)
    quarters = _projection_quarters()
    start_bank = _quarter(scenario.bank_rate, "Q4 2024", BANK, "Bank Rate") / 100.0
    start_gilt = _quarter(scenario.gilt_yield, "Q4 2024", BANK, "gilt yield") / 100.0
    bank = _held_change(starts.bank_rate, scenario.bank_rate, quarters, start_bank, used)
    gilt = _held_change(starts.gilt_yield, scenario.gilt_yield, quarters, start_gilt, used)
    cpi = _held_cpi(scenario.cpi, quarters, used)
    gap = [_typical_gap(fits, calendar, month) for month in range(used)]
    rpi = [(1.0 + rate + spread) ** (1.0 / MONTHS_PER_YEAR) - 1.0 for rate, spread in zip(cpi, gap)]
    paths = {
        CPI: cpi,
        RPI: rpi,
        BANK_RATE: bank,
        GILT_YIELD: gilt,
        HOUSE_PRICES_NOMINAL: _quarter_growth(
            scenario.house_prices, quarters, used, "house prices"
        ),
        EQUITY_DEVELOPED: _quarter_growth(scenario.uk_equity, quarters, used, "UK equity"),
        EQUITY_US: _quarter_growth(scenario.us_equity, quarters, used, "US equity"),
        USD_TO_GBP: [starts.usd_to_gbp] * used,
    }
    return _finish(paths, ordinary, months, n_paths, BANK)


def load_historical_series(sources: str | Path, case: str = CRASH) -> HistoricalSeries:
    """Load the series for the historical cases.

    Public inflation, rate, and gilt series come from `data/`. House prices, equity returns,
    and the exchange rate come from `sources`, which must sit outside the repository.

    Raises:
        ConfigError: If the folder is inside the repository or a required file is missing.
    """
    folder = _external_folder(sources, case)
    inflation = load_series()
    rates = load_rates()
    gilt = load_gilt_yield()
    return HistoricalSeries(
        cpi=_index(inflation["D7BT"].months, inflation["D7BT"].index),
        rpi=_index(inflation["CHAW"].months, inflation["CHAW"].index),
        bank_rate=_index(rates[BANK_RATE_SERIES].months, rates[BANK_RATE_SERIES].rates),
        mortgage_rate=_index(rates[MORTGAGE_SERIES[75]].months, rates[MORTGAGE_SERIES[75]].rates),
        savings_rate=_index(rates[SAVINGS_SERIES].months, rates[SAVINGS_SERIES].rates),
        gilt_yield=_index(gilt.months, gilt.values),
        house_prices=_read_source(_require_file(folder, HPI_FILE, case), case),
        equity_developed=_read_source(_require_file(folder, DEVELOPED_FILE, case), case),
        equity_us_large_cap=_read_source(_require_file(folder, US_LARGE_CAP_FILE, case), case),
        usd_to_gbp=_read_source(_require_file(folder, EXCHANGE_FILE, case), case),
    )


def load_bank_of_england(sources: str | Path) -> BankOfEnglandScenario:
    """Load the published 2025 Bank Capital Stress Test workbook from outside the repository."""
    folder = _external_folder(sources, BANK)
    path = _require_file(folder, BANK_FILE, BANK)
    try:
        macro = read_sheet(path, "Macroeconomic variables")
        yields = read_sheet(path, "Yield curves")
    except _READ_ERRORS as error:
        raise ConfigError(f"{BANK}: cannot read {path.name}.", key="sources") from error
    headers = _header_columns(macro, 2)
    gilt_column = _gilt_column(yields)
    return BankOfEnglandScenario(
        cpi=_quarter_column(macro, headers, "UK CPI"),
        house_prices=_quarter_column(macro, headers, "UK residential property price index"),
        uk_equity=_quarter_column(macro, headers, "UK equity prices"),
        us_equity=_quarter_column(macro, headers, "US equity prices"),
        bank_rate=_quarter_column(macro, headers, "Bank Rate"),
        gilt_yield=_quarter_values(yields, gilt_column),
    )


def run_stress_case(
    case: str,
    scenario: ResolvedScenario,
    priors: MarketPriors,
    fits: Fits,
    *,
    n_paths: int = 50_000,
    months: int | None = None,
    seed: int = 2026,
    sources: str | Path | None = None,
    supplied_paths: Mapping[str, np.ndarray] | None = None,
) -> StressCaseResult:
    """Run one stress case and return its ending typical total wealth.

    A market case needs either `supplied_paths` or a `sources` folder outside the repository.
    Job loss ignores both. The ordinary Monte Carlo result is left unchanged.

    Raises:
        ConfigError: If the case is unknown, a market source is missing, or the result is
            not finite.
    """
    if case not in CASES:
        raise ConfigError(f"{case}: unknown stress case.", scenario.name, key="case")
    length = scenario.simulation_months if months is None else months
    if case == JOB_LOSS:
        result = run_simulation(
            with_job_loss(scenario, length),
            priors,
            n_paths=n_paths,
            months=length,
            seed=seed,
            fits=fits,
        )
        return _quoted(case, scenario.name, result)
    paths = supplied_paths
    if paths is None:
        paths = _built_paths(case, scenario, priors, fits, n_paths, length, seed, sources)
    result = run_simulation(
        scenario,
        priors,
        n_paths=n_paths,
        months=length,
        seed=seed,
        fits=fits,
        supplied_paths=paths,
    )
    return _quoted(case, scenario.name, result)


def run_stress_cases(
    scenario: ResolvedScenario,
    priors: MarketPriors,
    fits: Fits,
    *,
    n_paths: int = 50_000,
    months: int | None = None,
    seed: int = 2026,
    sources: str | Path | None = None,
) -> tuple[StressCaseResult, ...]:
    """Run the four stress cases on the same settings as the quoted range."""
    return tuple(
        run_stress_case(
            case,
            scenario,
            priors,
            fits,
            n_paths=n_paths,
            months=months,
            seed=seed,
            sources=sources,
        )
        for case in CASES
    )


def _built_paths(
    case: str,
    scenario: ResolvedScenario,
    priors: MarketPriors,
    fits: Fits,
    n_paths: int,
    months: int,
    seed: int,
    sources: str | Path | None,
) -> dict[str, np.ndarray]:
    if sources is None:
        raise ConfigError(
            f"{case}: market series are missing. Keep them outside the repository.",
            scenario.name,
            key="sources",
        )
    ordinary = _ordinary_medians(scenario, priors, fits, n_paths, months, seed)
    starts = market_starts(fits)
    if case == BANK:
        return bank_of_england_paths(
            load_bank_of_england(sources),
            starts,
            fits,
            scenario.calendar,
            months,
            n_paths,
            ordinary,
        )
    return historical_paths(
        case, load_historical_series(sources, case), starts, months, n_paths, ordinary
    )


def _ordinary_medians(
    scenario: ResolvedScenario,
    priors: MarketPriors,
    fits: Fits,
    n_paths: int,
    months: int,
    seed: int,
) -> dict[str, np.ndarray]:
    result = run_simulation(
        scenario,
        priors,
        n_paths=n_paths,
        months=months,
        seed=seed,
        fits=fits,
        market_paths="percentiles",
    )
    if result.market_paths is None:
        raise ConfigError("The ordinary run did not return market paths.", scenario.name)
    medians: dict[str, np.ndarray] = {}
    for driver, output in result.market_paths.items():
        if isinstance(output, MarketPercentiles):
            medians[driver] = np.asarray(output.p50, dtype=float)
    return medians


def _quoted(case: str, scenario: str, result: SimulationResult) -> StressCaseResult:
    wealth = result.end_wealth_p50
    if not math.isfinite(wealth):
        raise ConfigError(f"{case}: ending typical wealth is not finite.", scenario, key="case")
    return StressCaseResult(case, scenario, int(wealth))


def _finish(
    window: Mapping[str, list[float]],
    ordinary: Mapping[str, np.ndarray],
    months: int,
    n_paths: int,
    case: str,
) -> dict[str, np.ndarray]:
    paths: dict[str, np.ndarray] = {}
    for driver, values in window.items():
        series = list(values)
        if len(series) < months:
            median = ordinary.get(driver)
            if median is None or median.shape != (months,):
                raise ConfigError(
                    f"{case}: the ordinary median path for {driver} is missing.", key="case"
                )
            series.extend(float(median[month]) for month in range(len(series), months))
        array = np.asarray(series, dtype=float)
        if array.shape != (months,) or not np.isfinite(array).all():
            raise ConfigError(f"{case}: {driver} is not a finite path.", key="case")
        paths[driver] = np.repeat(array[:, None], n_paths, axis=1)
    return paths


def _shifted_rate(
    start: float,
    history: Mapping[str, float],
    reference: str,
    months: tuple[str, ...],
    case: str,
) -> list[float]:
    base = _value(history, reference, case, "rate")
    return [
        max(RATE_FLOOR, start + _value(history, month, case, "rate") - base) for month in months
    ]


def _cpi_rates(index: Mapping[str, float], months: tuple[str, ...], case: str) -> list[float]:
    rates = []
    for month in months:
        earlier = _shift(month, -MONTHS_PER_YEAR)
        rates.append(_value(index, month, case, "CPI") / _value(index, earlier, case, "CPI") - 1.0)
    return rates


def _monthly_changes(
    index: Mapping[str, float],
    reference: str,
    months: tuple[str, ...],
    case: str,
    name: str,
) -> list[float]:
    previous = _value(index, reference, case, name)
    changes = []
    for month in months:
        current = _value(index, month, case, name)
        changes.append(current / previous - 1.0)
        previous = current
    return changes


def _levels(
    values: Mapping[str, float], months: tuple[str, ...], case: str, name: str
) -> list[float]:
    return [_value(values, month, case, name) for month in months]


def _exchange_path(
    start: float,
    history: Mapping[str, float],
    reference: str,
    months: tuple[str, ...],
    case: str,
) -> list[float]:
    level = start
    previous = _value(history, reference, case, "USD/GBP")
    path = []
    for month in months:
        current = _value(history, month, case, "USD/GBP")
        level *= current / previous
        path.append(level)
        previous = current
    return path


def _held_change(
    start: float,
    published: Mapping[str, float],
    quarters: tuple[str, ...],
    published_start: float,
    months: int,
) -> list[float]:
    path: list[float] = []
    for quarter in quarters:
        change = _quarter(published, quarter, BANK, "rate") / 100.0 - published_start
        path.extend([max(RATE_FLOOR, start + change)] * 3)
        if len(path) >= months:
            break
    return path[:months]


def _held_cpi(index: Mapping[str, float], quarters: tuple[str, ...], months: int) -> list[float]:
    path: list[float] = []
    for quarter in quarters:
        earlier = _previous_year(quarter)
        rate = _quarter(index, quarter, BANK, "CPI") / _quarter(index, earlier, BANK, "CPI") - 1.0
        path.extend([rate] * 3)
        if len(path) >= months:
            break
    return path[:months]


def _quarter_growth(
    index: Mapping[str, float], quarters: tuple[str, ...], months: int, name: str
) -> list[float]:
    path: list[float] = []
    previous = _quarter(index, "Q4 2024", BANK, name)
    for quarter in quarters:
        current = _quarter(index, quarter, BANK, name)
        monthly = (current / previous) ** (1.0 / 3.0) - 1.0
        path.extend([monthly] * 3)
        previous = current
        if len(path) >= months:
            break
    return path[:months]


def _typical_gap(fits: Fits, calendar: Calendar, month: int) -> float:
    reform = calendar.offset_of(RPI_REFORM)
    driver = RPI_GAP_POST_REFORM if month > reform else RPI_GAP_PRE_REFORM
    fit = fits.get(driver)
    if fit is None or "mean" not in fit.draws:
        raise ConfigError(f"{BANK}: the fitted RPI gap is missing.", key="fits")
    return float(np.median(fit.draws["mean"]))


def _projection_quarters() -> tuple[str, ...]:
    labels = []
    year, quarter = 2025, 1
    for _ in range(BANK_QUARTERS):
        labels.append(f"Q{quarter} {year}")
        quarter += 1
        if quarter == 5:
            quarter = 1
            year += 1
    return tuple(labels)


def _previous_year(quarter: str) -> str:
    label, year = quarter.split()
    return f"{label} {int(year) - 1}"


def _window_months(reference: str, count: int) -> tuple[str, ...]:
    return tuple(_shift(reference, offset) for offset in range(1, count + 1))


def _shift(month: str, delta: int) -> str:
    year, number = (int(part) for part in month.split("-"))
    index = year * MONTHS_PER_YEAR + number - 1 + delta
    year, number = divmod(index, MONTHS_PER_YEAR)
    return f"{year:04d}-{number + 1:02d}"


def _value(series: Mapping[str, float], month: str, case: str, name: str) -> float:
    if month not in series or not math.isfinite(series[month]):
        raise ConfigError(f"{case}: {name} has no value for {month}.", key="sources")
    return float(series[month])


def _quarter(series: Mapping[str, float], quarter: str, case: str, name: str) -> float:
    if quarter not in series or not math.isfinite(series[quarter]):
        raise ConfigError(f"{case}: {name} has no value for {quarter}.", key="sources")
    return float(series[quarter])


def _initial(fits: Fits, driver: str, key: str) -> float:
    fit = fits.get(driver)
    if not isinstance(fit, SavedFit) or key not in fit.initial_state:
        raise ConfigError(f"fit '{driver}': initial_state.{key} is required.", key="fits")
    return float(fit.initial_state[key])


def _index(months: tuple[str, ...], values: np.ndarray) -> dict[str, float]:
    return {month: float(value) for month, value in zip(months, values, strict=True)}


def _external_folder(sources: str | Path, case: str) -> Path:
    folder = Path(sources).expanduser().resolve()
    if folder.is_relative_to(REPOSITORY_ROOT):
        raise ConfigError(f"{case}: market series must stay outside the repository.", key="sources")
    if not folder.is_dir():
        raise ConfigError(f"{case}: market series folder {folder} is missing.", key="sources")
    return folder


def _require_file(folder: Path, name: str, case: str) -> Path:
    path = find_hpi_file(folder) if name == HPI_FILE else folder / name
    if path is None or not path.is_file():
        raise ConfigError(
            f"{case}: {name} is missing. Download it outside the repository.", key="sources"
        )
    return path


def _house_prices(path: Path, case: str) -> dict[str, float]:
    prices: dict[str, float] = {}
    try:
        with path.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                if row.get("AreaCode") != UNITED_KINGDOM or not row.get("AveragePrice"):
                    continue
                day, month, year = row["Date"].split("/")
                del day
                prices[f"{year}-{month}"] = float(row["AveragePrice"])
    except _READ_ERRORS as error:
        raise ConfigError(f"{case}: cannot read {path.name}.", key="sources") from error
    if not prices:
        raise ConfigError(f"{case}: {path.name} has no UK average prices.", key="sources")
    return prices


def _french(path: Path, columns: list[str], name: str, case: str) -> dict[str, float]:
    try:
        series = load_french(path, columns, name)
    except _READ_ERRORS as error:
        raise ConfigError(f"{case}: cannot read {name}.", key="sources") from error
    return _index(series.months, series.values)


def _exchange(path: Path, case: str) -> dict[str, float]:
    try:
        series = load_exchange_rate(path, "USD/GBP")
    except _READ_ERRORS as error:
        raise ConfigError(f"{case}: cannot read the exchange rate.", key="sources") from error
    return _index(series.months, series.values)


def _header_columns(rows: Mapping[int, Mapping[int, str]], header_row: int) -> dict[str, int]:
    header = rows.get(header_row, {})
    return {name: column for column, name in header.items()}


def _quarter_column(
    rows: Mapping[int, Mapping[int, str]], headers: Mapping[str, int], name: str
) -> dict[str, float]:
    if name not in headers:
        raise ConfigError(f"{BANK}: the workbook has no {name} column.", key="sources")
    return _quarter_values(rows, headers[name])


def _quarter_values(rows: Mapping[int, Mapping[int, str]], column: int) -> dict[str, float]:
    values: dict[str, float] = {}
    for cells in rows.values():
        label = cells.get(1, "")
        raw = cells.get(column)
        if label.startswith("Q") and raw not in (None, ""):
            try:
                values[label] = float(raw)
            except ValueError as error:
                raise ConfigError(f"{BANK}: cannot read {BANK_FILE}.", key="sources") from error
    return values


def _gilt_column(rows: Mapping[int, Mapping[int, str]]) -> int:
    yields = rows.get(2, {})
    start = next(
        (column for column, name in yields.items() if name == "UK government bond yields"), None
    )
    maturities = rows.get(3, {})
    if start is None:
        raise ConfigError(f"{BANK}: the workbook has no UK gilt yields.", key="sources")
    later = [column for column, name in yields.items() if column > start and name]
    end = min(later) if later else max(maturities, default=start) + 1
    for column, maturity in maturities.items():
        if start <= column < end and maturity == "10":
            return column
    raise ConfigError(f"{BANK}: the workbook has no 10-year gilt yield.", key="sources")


__all__ = [
    "BANK",
    "CASES",
    "CRASH",
    "INFLATION",
    "JOB_LOSS",
    "JOB_LOSS_MONTHS",
    "BankOfEnglandScenario",
    "HistoricalSeries",
    "MarketStarts",
    "StressCaseResult",
    "bank_of_england_paths",
    "check_source",
    "find_hpi_file",
    "historical_paths",
    "hpi_release",
    "load_bank_of_england",
    "load_historical_series",
    "market_starts",
    "run_stress_case",
    "run_stress_cases",
    "with_job_loss",
]
