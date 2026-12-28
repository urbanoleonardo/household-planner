"""The Inflation tab: CPI and RPI read from their saved fits."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import numpy as np
import yaml

from app.fits import FITS_FOLDER, supports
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
    rate,
    sources,
    summarize,
    weakest,
)
from household_planner import correlations
from household_planner.calendar import MONTHS_PER_YEAR, Calendar, SimulationPeriod
from household_planner.config import ConfigSet
from household_planner.draws import DrawSource
from household_planner.events.scenario import resolve_period
from household_planner.fits import DataSource, SavedFit, ValidationResult
from household_planner.inflation_model import Series, load_series, yearly_rates
from household_planner.macro import (
    CPI,
    RPI_REFORM,
    YEARLY_AR1_FAT,
    YEARLY_INDEPENDENT,
    InflationProcess,
    YearlyRate,
    build_processes,
)

EXAMPLE_FOLDER = Path(__file__).parent / "example"
"""A folder whose `fits` hold synthetic example fits that the engine accepts."""
_FITTED_PATHS = 2_000
_FITTED_YEARS = 10


def _years(period: SimulationPeriod) -> int:
    return math.ceil(period.months / MONTHS_PER_YEAR)


def _fixed_cpi(config: ConfigSet) -> np.ndarray:
    path = np.asarray(config.market.cpi_path, dtype=float)
    years = np.minimum(np.arange(_years(resolve_period(config.household))), path.size - 1)
    return path[years]


def fixed_cpi(config: ConfigSet) -> Range:
    """Return the configured CPI assumption over the simulation period."""
    return Range(float(_fixed_cpi(config).mean()))


def fixed_rpi(config: ConfigSet) -> Range:
    """Return the configured RPI assumption over the simulation period."""
    market = config.market
    cpi = _fixed_cpi(config)
    starts = np.arange(cpi.size) * MONTHS_PER_YEAR
    wedge = np.where(
        starts < market.rpi_reform_month_offset,
        market.rpi_wedge_pre_reform,
        market.rpi_wedge_post_reform,
    )
    return Range(float((cpi + wedge).mean()))


CPI_DRIVER = Driver(
    CPI,
    "CPI inflation",
    "CPI",
    "CPI",
    "ONS CPI index (D7BT)",
    "CPI is the main measure of how fast prices rise. Each year's rate drifts back toward a "
    "long-run average and keeps part of last year's movement. It gives a plausible range "
    "rather than a precise forecast, produces low inflation more often than recent history, "
    "and does not cover a 1970s-style period of high inflation.",
    fixed_cpi,
    high_is_bad=True,
)
RPI_DRIVER = Driver(
    "rpi",
    "RPI inflation",
    "RPI",
    "RPI",
    "ONS RPI index (CHAW) and CPIH index (L522)",
    "RPI is modeled as CPI plus a gap. The gap changes after the RPI reform, which phases in "
    "from February 2030 to February 2031. The gap after the reform is learned from CPIH "
    "history, since no observed RPI exists for it yet, and the gap moves independently of CPI.",
    fixed_rpi,
    high_is_bad=True,
    marker=(RPI_REFORM, "RPI reform"),
)


NOTE = "The planner's simulation uses this same inflation process, seed, and number of futures."
EXAMPLE_NOTE = "These are synthetic example futures. The planner's simulation does not use them."


def linked_fits(
    fits: Mapping[str, SavedFit], chosen: Mapping[str, SavedFit]
) -> dict[str, SavedFit]:
    """Return the fits a process runs with, adding every supported fit when correlations run."""
    if correlations.DRIVER not in fits:
        return dict(chosen)
    return {name: fit for name, fit in fits.items() if supports(name)} | dict(chosen)


class EngineFutures:
    """Simulated inflation futures from the engine's inflation process."""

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
        fits = {name: request.fits[name] for name in InflationProcess.drivers}
        process = build_processes(linked_fits(request.fits, fits), draws, calendar)[
            InflationProcess.name
        ]
        cpi: list[np.ndarray] = []
        rpi: list[np.ndarray] = []
        cpi_log = np.zeros(request.n_paths)
        rpi_log = np.zeros(request.n_paths)
        for month in range(period.months):
            draws.set_month(month)
            annual, monthly_rpi = process.step(month)
            cpi_log += np.log1p(annual) / MONTHS_PER_YEAR
            rpi_log += np.log1p(monthly_rpi.monthly)
            if month % MONTHS_PER_YEAR == MONTHS_PER_YEAR - 1 or month == period.months - 1:
                cpi.append(annual)
                rpi.append(monthly_rpi.trailing)
        months = tuple(calendar.month_at(year * MONTHS_PER_YEAR) for year in range(len(cpi)))
        years = period.months / MONTHS_PER_YEAR
        cpi_average = np.expm1(cpi_log / years)
        rpi_average = np.expm1(rpi_log / years)
        return {
            name: Futures(
                months, bands(np.array(paths)), summarize(average), request.n_paths, self.note
            )
            for name, paths, average in (("cpi", cpi, cpi_average), ("rpi", rpi, rpi_average))
        }


def _fitted_paths(fit: SavedFit, seed: int) -> np.ndarray:
    """Return rates drawn from the fitted distribution after it has settled."""
    draws = DrawSource(seed, _FITTED_PATHS)
    process = YearlyRate(fit, draws)
    paths = []
    for year in range(2 * _FITTED_YEARS):
        draws.set_month(year * MONTHS_PER_YEAR)
        paths.append(process.advance())
    return np.array(paths[_FITTED_YEARS:])


def _example_history(source: DataSource) -> np.ndarray | None:
    """Return the synthetic history stored with the example fits."""
    if source.version != "synthetic-1":
        return None
    stored = yaml.safe_load(
        (EXAMPLE_FOLDER / FITS_FOLDER / "history.yaml").read_text(encoding="utf-8")
    )
    rates = stored.get(source.source)
    return np.asarray(rates, dtype=float) if rates and len(rates) == source.observations else None


def _observed(source: DataSource, series: Mapping[str, Series]) -> np.ndarray | None:
    """Return the yearly rates a fit used, if the same data is stored."""
    example = _example_history(source)
    if example is not None:
        return example
    for entry in series.values():
        if entry.source != source.source or entry.version != source.version:
            continue
        months, rates = yearly_rates(entry, source.start.year)
        keep = [str(source.start) <= month <= str(source.end) for month in months]
        chosen = rates[keep]
        return chosen if chosen.size == source.observations else None
    return None


def _history(
    source: DataSource, series: Mapping[str, Series], fitted: np.ndarray
) -> History | None:
    observed = _observed(source, series)
    if observed is None:
        return None
    years = tuple(source.start.year + i for i in range(observed.size))
    pooled = bands(fitted.reshape(1, -1))
    return History(years, observed, np.repeat(pooled, observed.size, axis=1), float(fitted.mean()))


def _parameters(fit: SavedFit, mean: str, suffix: str = "", gap: bool = False) -> list[Parameter]:
    draws = fit.draws
    found = [Parameter.of(mean, draws["mean"], points if gap else rate)]
    if fit.model != YEARLY_INDEPENDENT:
        found.append(Parameter.of(f"Carry-over from last year{suffix}", draws["persistence"]))
    found.append(Parameter.of(f"Yearly variation{suffix}", draws["shock_scale"], points))
    if fit.model == YEARLY_AR1_FAT:
        label = f"Tail shape{suffix} (lower means more extreme years)"
        found.append(Parameter.of(label, draws["tail_df"], number))
    return found


def _prefixed(fit: SavedFit, prefix: str) -> tuple[ValidationResult, ...]:
    return tuple(replace(check, name=f"{prefix}: {check.name}") for check in fit.validation)


def read_inflation(
    request: FuturesRequest,
    futures: FuturesSource,
    series: Mapping[str, Series] | None = None,
) -> dict[str, Fitted]:
    """Build the CPI and RPI pages from their saved fits.

    Raises:
        FitError: If the inflation fits are incomplete or invalid.
    """
    fits = request.fits
    if not any(name in fits for name in InflationProcess.drivers):
        return {}
    chosen = {name: fits[name] for name in InflationProcess.drivers if name in fits}
    build_processes(chosen, DrawSource(request.seed, 1), Calendar(request.period.start))
    cpi, pre, post = (chosen[name] for name in InflationProcess.drivers)
    stored = load_series() if series is None else series
    cpi_paths = _fitted_paths(cpi, request.seed)
    gaps = (pre, post)
    parameters = _parameters(pre, "Gap above CPI before Feb 2030", " before Feb 2030", True)
    parameters += _parameters(post, "Gap above CPI after the reform", " after the reform", True)
    return {
        "cpi": Fitted(
            sources((cpi,)),
            cpi.evidence_strength,
            cpi.validation,
            tuple(_parameters(cpi, "Long-run average")),
            _history(cpi.data[0], stored, cpi_paths),
            futures("cpi", request),
        ),
        "rpi": Fitted(
            sources(gaps),
            weakest(gaps),
            _prefixed(pre, "Before reform") + _prefixed(post, "After reform"),
            tuple(parameters),
            _history(pre.data[0], stored, cpi_paths + _fitted_paths(pre, request.seed)),
            futures("rpi", request),
        ),
    }


INFLATION = DriverTab(
    "inflation", "Inflation", (CPI_DRIVER, RPI_DRIVER), read_inflation, InflationProcess.drivers
)
