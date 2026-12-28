"""The Investments tab: equity and bond returns and the exchange rate from their saved fits."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from functools import cache

import numpy as np
import yaml

from app.fits import FITS_FOLDER
from app.models.driver import (
    Driver,
    DriverTab,
    Fitted,
    Futures,
    FuturesRequest,
    FuturesSource,
    History,
    Parameter,
    Range,
    bands,
    number,
    points,
    sources,
    summarize,
)
from app.models.inflation import EXAMPLE_FOLDER, EXAMPLE_NOTE, EngineFutures
from household_planner.calendar import MONTHS_PER_YEAR, Calendar, SimulationPeriod
from household_planner.config import BOND_INDEX, EQUITY_INDICES, ConfigSet
from household_planner.draws import DrawSource
from household_planner.fits import DataSource, SavedFit, ValidationResult
from household_planner.investment_model import Series, bond_returns, load_gilt_yield
from household_planner.investments import (
    BOND_WALK,
    DEFAULT_INDEX,
    EQUITY_CORRELATION,
    FAT_MODELS,
    INDEX_CURRENCIES,
    USD_GBP,
    InvestmentProcess,
)
from household_planner.macro import build_processes

HISTORY_FILE = "investments_history.yaml"
"""The synthetic yearly history stored with the example investment fits."""
_FITTED_PATHS = 2_000

_EQUITY_LIMITS = (
    "Each month's return is drawn independently around a long-run average anchored on long "
    "history. Returns are in US dollars before fees and are converted to pounds unless a "
    "holding is currency-hedged. The model gives a plausible range rather than a forecast and "
    "understates extreme months and clusters of volatile months."
)
_INDICES = {
    "equity_us_large_cap": (
        "US large-cap equity",
        "US large-cap equity",
        "US large-cap equity",
        "Kenneth French data library, US large-cap stocks",
        "US large-cap equity stands in for the S&P 500. " + _EQUITY_LIMITS,
    ),
    "equity_developed": (
        "Developed-market equity",
        "Developed-market equity",
        "developed-market equity",
        "Kenneth French data library, developed markets",
        "Developed-market equity covers stock markets across developed countries. "
        + _EQUITY_LIMITS,
    ),
}


def _fixed_equity(config: ConfigSet) -> Range:
    return Range(config.market.isa_return_mean)


def _equity(index: str) -> Driver:
    name, subject, phrase, source, plain = _INDICES[index]
    unit = f"% per year in {INDEX_CURRENCIES[index]}"
    return Driver(index, name, subject, phrase, source, plain, _fixed_equity, unit=unit)


EQUITY_DRIVERS = tuple(
    _equity(index) for index in sorted(EQUITY_INDICES, key=lambda i: i != DEFAULT_INDEX)
)
BOND_DRIVER = Driver(
    BOND_INDEX,
    "Bond returns",
    "Bond return",
    "bond returns",
    "Bank of England 10-year gilt yield (IUDMNZC)",
    "Bond returns earn the 10-year gilt yield and lose value when that yield rises. The yield "
    "drifts back toward a long-run average. The model leaves out credit risk and the shape of "
    "the yield curve, and moves independently of equity and the exchange rate.",
    lambda c: None,
)
FX_DRIVER = Driver(
    USD_GBP,
    "Exchange rate",
    "The dollar's change against the pound",
    "the exchange rate",
    "Bank of England USD/GBP spot rate (XUDLUSS)",
    "The value of one US dollar in pounds wanders with no expected direction. A fall in the "
    "dollar lowers the pound value of unhedged dollar holdings and share awards (RSUs). The "
    "model understates extreme months and moves independently of equity and bonds.",
    lambda c: Range(0.0),
    unit="% change per year",
)
DRIVERS = (*EQUITY_DRIVERS, BOND_DRIVER, FX_DRIVER)
_NAMES = {driver.id: driver.name for driver in DRIVERS}

NOTE = "The planner's simulation uses this same investment process, seed, and number of futures."


def _process(
    fits: Mapping[str, SavedFit], draws: DrawSource, period: SimulationPeriod
) -> InvestmentProcess:
    chosen = {name: fits[name] for name in InvestmentProcess.drivers if name in fits}
    return build_processes(chosen, draws, Calendar(period.start))[InvestmentProcess.name]


def _yearly(process: InvestmentProcess, draws: DrawSource, months: int) -> dict[str, np.ndarray]:
    """Return each driver's yearly log return, shaped (years, paths)."""
    ids = [driver.id for driver in DRIVERS]
    years = -(-months // MONTHS_PER_YEAR)
    out = {name: np.zeros((years, process.correlation.shape[0])) for name in ids}
    for month in range(months):
        draws.set_month(month)
        step = process.step(month)
        year = month // MONTHS_PER_YEAR
        for name in ids:
            change = step.fx_change if name == USD_GBP else step.returns[name]
            out[name][year] += np.log1p(change)
    return out


class InvestmentFutures:
    """Simulated investment futures from the engine's investment process."""

    def __init__(self, note: str = NOTE) -> None:
        self.note = note
        self._last: tuple[FuturesRequest, dict[str, Futures]] | None = None

    def __call__(self, driver: str, request: FuturesRequest) -> Futures | None:
        if self._last is None or self._last[0] is not request:
            self._last = (request, self._run(request))
        return self._last[1].get(driver)

    def _run(self, request: FuturesRequest) -> dict[str, Futures]:
        period = request.period
        calendar = Calendar(period.start)
        draws = DrawSource(request.seed, request.n_paths)
        process = _process(request.fits, draws, period)
        logs = _yearly(process, draws, period.months)
        count = len(logs[USD_GBP])
        months = tuple(calendar.month_at(year * MONTHS_PER_YEAR) for year in range(count))
        lengths = np.minimum(period.months - np.arange(count) * MONTHS_PER_YEAR, MONTHS_PER_YEAR)
        scale = (MONTHS_PER_YEAR / lengths)[:, None]
        notes = {USD_GBP: f" Starts at £{process.initial_rate:.2f} per US dollar."}
        if period.months % MONTHS_PER_YEAR:
            partial = " The last, partial year is shown as a yearly rate."
        else:
            partial = ""
        return {
            name: Futures(
                months,
                bands(np.expm1(paths * scale)),
                summarize(np.expm1(paths.sum(axis=0) * MONTHS_PER_YEAR / period.months)),
                request.n_paths,
                self.note + notes.get(name, "") + partial,
            )
            for name, paths in logs.items()
        }


def _futures_source(futures: FuturesSource) -> FuturesSource:
    """Use the investment process where the Models area passes the engine's default source."""
    if not isinstance(futures, EngineFutures):
        return futures
    return InvestmentFutures(EXAMPLE_NOTE if futures.note == EXAMPLE_NOTE else NOTE)


@cache
def _examples() -> Mapping[str, list[float]]:
    path = EXAMPLE_FOLDER / FITS_FOLDER / HISTORY_FILE
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _observed(
    source: DataSource, fit: SavedFit, gilt: Series | None
) -> tuple[tuple[int, ...], np.ndarray] | None:
    """Return the yearly returns a fit's data shows, if that data is stored."""
    if source.version == "synthetic-1" and source.source in _examples():
        values = np.asarray(_examples()[source.source], dtype=float)
        if values.size * MONTHS_PER_YEAR != source.observations:
            return None
        return tuple(source.start.year + i for i in range(values.size)), values
    if gilt is None or gilt.source != source.source or gilt.version != source.version:
        return None
    first, last = str(source.start), str(source.end)
    if first not in gilt.months or last not in gilt.months:
        return None
    start, end = gilt.months.index(first), gilt.months.index(last) + 1
    if start == 0 or end - start != source.observations or end - start < MONTHS_PER_YEAR:
        return None
    duration = float(np.median(fit.draws["duration"]))
    logs = np.log1p(bond_returns(gilt.values[start - 1], gilt.values[start:end], duration))
    whole = logs.size // MONTHS_PER_YEAR * MONTHS_PER_YEAR
    yearly = np.expm1(logs[logs.size - whole :].reshape(-1, MONTHS_PER_YEAR).sum(axis=1))
    ends = gilt.months[end - whole + MONTHS_PER_YEAR - 1 : end : MONTHS_PER_YEAR]
    return tuple(int(month[:4]) for month in ends), yearly


def _settled(fits: Mapping[str, SavedFit], request: FuturesRequest) -> dict[str, np.ndarray]:
    """Return one year of returns drawn from each fitted distribution at its long-run level."""
    bond = fits[BOND_INDEX]
    level = float(np.median(bond.draws["mean"]))
    settled = dict(fits) | {BOND_INDEX: replace(bond, initial_state={"gilt_yield": level})}
    draws = DrawSource(request.seed, _FITTED_PATHS)
    logs = _yearly(_process(settled, draws, request.period), draws, MONTHS_PER_YEAR)
    return {name: np.expm1(paths[0]) for name, paths in logs.items()}


def _history(fit: SavedFit, gilt: Series | None, fitted: np.ndarray) -> History | None:
    found = _observed(fit.data[0], fit, gilt)
    if found is None:
        return None
    years, observed = found
    pooled = bands(fitted.reshape(1, -1))
    return History(years, observed, np.repeat(pooled, observed.size, axis=1), float(fitted.mean()))


def _years(value: float) -> str:
    return f"{value:.2f} years"


def _tails(fit: SavedFit) -> list[Parameter]:
    if fit.model not in FAT_MODELS:
        return []
    label = "Tail shape (lower means more extreme months)"
    return [Parameter.of(label, fit.draws["tail_df"], number)]


def _equity_parameters(fit: SavedFit, correlation: SavedFit, order: list[str]) -> list[Parameter]:
    draws = fit.draws
    found = [
        Parameter.of("Long-run average yearly return", np.expm1(draws["mean"])),
        Parameter.of("Yearly variation", draws["shock_scale"], points),
    ]
    i = order.index(fit.driver)
    for j, other in enumerate(order):
        if other != fit.driver:
            label = f"Correlation with {_NAMES[other]} (-1 to 1)"
            found.append(Parameter.of(label, correlation.draws["correlation"][:, i, j], number))
    return found + _tails(fit)


def _bond_parameters(fit: SavedFit) -> list[Parameter]:
    draws = fit.draws
    found = [Parameter.of("Long-run gilt yield", draws["mean"])]
    if fit.model != BOND_WALK:
        found.append(Parameter.of("Carry-over of the yield from last year", draws["persistence"]))
    found.append(Parameter.of("Yearly variation in the gilt yield", draws["shock_scale"], points))
    found.append(Parameter.of("Bond duration", draws["duration"], _years))
    return found


def _fx_parameters(fit: SavedFit) -> list[Parameter]:
    return [Parameter.of("Yearly variation", fit.draws["shock_scale"], points), *_tails(fit)]


def _readable(check: ValidationResult) -> ValidationResult:
    """Name the equity indices of a correlation check in plain words."""
    keys = {index.removeprefix("equity_"): _NAMES[index] for index in EQUITY_INDICES}
    name = check.name
    for key, shown in keys.items():
        name = name.replace(f"Correlation with {key}", f"Correlation with {shown}")
    head, colon, rest = check.detail.partition(": ")
    pair = head.split(" and ")
    if colon and len(pair) == 2 and all(key in keys for key in pair):
        head = " and ".join(keys[key] for key in pair)
    return replace(check, name=name, detail=head + colon + rest)


def read_investments(
    request: FuturesRequest,
    futures: FuturesSource,
    gilt: Series | None = None,
) -> dict[str, Fitted]:
    """Build the equity, bond, and exchange-rate pages from their saved fits.

    Raises:
        FitError: If the investment fits are incomplete or invalid.
    """
    fits = request.fits
    if not any(name in fits for name in InvestmentProcess.drivers):
        return {}
    order = _process(fits, DrawSource(request.seed, 1), request.period).order
    source = _futures_source(futures)
    correlation = fits[EQUITY_CORRELATION]
    stored = load_gilt_yield() if gilt is None else gilt
    settled = _settled(fits, request)
    pages: dict[str, Fitted] = {}
    for driver in DRIVERS:
        fit = fits[driver.id]
        checks = fit.validation
        if driver.id in EQUITY_INDICES:
            parameters = _equity_parameters(fit, correlation, order)
            checks += tuple(_readable(check) for check in correlation.validation)
        elif driver.id == BOND_INDEX:
            parameters = _bond_parameters(fit)
        else:
            parameters = _fx_parameters(fit)
        pages[driver.id] = Fitted(
            sources((fit,)),
            fit.evidence_strength,
            checks,
            tuple(parameters),
            _history(fit, stored if driver.id == BOND_INDEX else None, settled[driver.id]),
            source(driver.id, request),
            "monthly readings" if len(fit.data) == 1 else "readings",
        )
    return pages


INVESTMENTS = DriverTab(
    "investments", "Investments", DRIVERS, read_investments, InvestmentProcess.drivers
)
