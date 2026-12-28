"""The Rates and housing tab: interest rates and house prices read from their saved fits."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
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
    points,
    rate,
    sources,
    summarize,
    weakest,
)
from app.models.inflation import (
    EXAMPLE_FOLDER,
    EXAMPLE_NOTE,
    EngineFutures,
    fixed_cpi,
    linked_fits,
)
from household_planner import interest_rates_model as rates_model
from household_planner.calendar import MONTHS_PER_YEAR, Calendar
from household_planner.config import ConfigSet
from household_planner.draws import DrawSource
from household_planner.fits import DataSource, FitError, SavedFit, ValidationResult
from household_planner.house_prices import (
    DEFAULT_AREA,
    DEFAULT_PROPERTY_TYPE,
    HousePriceProcess,
    driver_id,
)
from household_planner.house_prices_model import (
    DATA_FOLDER,
    HouseSeries,
    load_house_prices,
    real_growth,
)
from household_planner.inflation_model import INDEPENDENT, Series, load_series
from household_planner.macro import InflationProcess, Macro, build_processes, cash_isa_monthly_rate
from household_planner.rates import (
    BANK_RATE,
    LTV_PREMIUM,
    MORTGAGE_SPREAD,
    SAVINGS_SPREAD,
    InterestRatesProcess,
)
from household_planner.tax_and_mortgage import ltv_rate_spread

_FITTED_PATHS = 2_000
_FITTED_YEARS = 10
_LTV = rates_model.REFERENCE_LTV / 100.0
REFERENCE = f"{rate(_LTV)} loan-to-value"
"""The loan-to-value that the shown mortgage rate applies to."""
NOTE = "The planner's simulation uses these same processes, seed, and number of futures."
_KINDS = {
    "all": "all property types",
    "detached": "detached homes",
    "semi_detached": "semi-detached homes",
    "terraced": "terraced homes",
    "flat": "flats",
}


def _fixed_mortgage(config: ConfigSet) -> Range:
    market = config.market
    spread = float(ltv_rate_spread(np.array(_LTV)))
    low, typical, high = np.clip(
        np.asarray(market.mortgage_rate_triangle) + spread, *market.mortgage_rate_bounds
    )
    return Range(float(typical), float(low), float(high))


def _fixed_savings(config: ConfigSet) -> Range:
    return Range((1.0 + cash_isa_monthly_rate(config.market)) ** MONTHS_PER_YEAR - 1.0)


def _fixed_housing(config: ConfigSet) -> Range:
    return Range(config.market.home_value_growth_mean / (1.0 + fixed_cpi(config).typical) - 1.0)


BANK_RATE_DRIVER = Driver(
    "policy",
    "Bank Rate",
    "Bank Rate",
    "Bank Rate",
    "Bank of England Bank Rate (IUDBEDR)",
    "Bank Rate is the Bank of England's policy rate, and mortgage and savings rates are built "
    "on it. It moves slowly back toward a long-run average, tends to rise when CPI inflation is "
    "above its target, and never falls below 0%. It gives a plausible range rather than a "
    "precise forecast, understates rare jumps, and does not cover the double-digit rates of the "
    "1970s and 1980s.",
    lambda c: Range(c.market.central_bank_rate_initial),
    high_is_bad=True,
)
MORTGAGE_DRIVER = Driver(
    "mortgage",
    "Mortgage rates",
    f"The mortgage rate at {REFERENCE}",
    "mortgage rates",
    "Bank of England quoted 2-year fixed rates",
    f"Mortgage rates are Bank Rate plus a spread that depends on the loan-to-value. The figures "
    f"here are the 2-year fixed rate at {REFERENCE}, and each remortgage takes the rate for its "
    "own loan-to-value. Other fixed terms are not modeled, and the range can be wider than history "
    "because the spread moves on its own.",
    _fixed_mortgage,
    high_is_bad=True,
    basis=f"at {REFERENCE}",
)
SAVINGS_DRIVER = Driver(
    "savings",
    "Cash savings rate",
    "The cash savings rate",
    "the cash savings rate",
    "Bank of England variable cash ISA rate (IUMB6VL)",
    "The cash savings rate is Bank Rate minus a spread, which can widen when Bank Rate is high. "
    "It is the average quoted variable cash ISA rate, which is below the best rates on offer, "
    "and its history is short.",
    _fixed_savings,
)
HOUSING_DRIVER = Driver(
    "housing",
    "House prices",
    "House price growth after inflation",
    "house price growth",
    "UK House Price Index",
    "House price growth after CPI inflation is estimated for an area and property type, and the "
    "simulation adds CPI back to it. With little local data, the estimate leans on a wider area. "
    "It describes an area's average rather than one home, has no link to interest rates, and "
    "its long-run range is wider than history.",
    _fixed_housing,
    basis="growth after inflation",
)


def _home(config: ConfigSet | None) -> str:
    home = config.household.household.mortgage if config is not None else None
    area = (home.area if home is not None else None) or DEFAULT_AREA
    kind = (home.property_type if home is not None else None) or DEFAULT_PROPERTY_TYPE
    return driver_id(area, kind)


def inputs_of(config: ConfigSet | None) -> tuple[object, ...]:
    """Return the inputs that the rates and house price futures depend on."""
    return () if config is None else (config.market, _home(config))


@cache
def _examples() -> Mapping[str, list[float]]:
    path = EXAMPLE_FOLDER / FITS_FOLDER / "history.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _example(source: DataSource) -> np.ndarray | None:
    if source.version != "synthetic-1":
        return None
    values = _examples().get(source.source)
    return (
        np.asarray(values, dtype=float) if values and len(values) == source.observations else None
    )


@cache
def _areas() -> Mapping[str, str]:
    meta = yaml.safe_load((DATA_FOLDER / "metadata.yaml").read_text(encoding="utf-8"))
    return {code: entry["name"] for code, entry in meta["datasets"]["uk_hpi"]["areas"].items()}


def _series_name(driver: str) -> str:
    _, area, kind = driver.split(".")
    return f"{_areas().get(area, f'area {area}')}, {_KINDS.get(kind, kind)}"


def _chosen(request: FuturesRequest) -> tuple[dict[str, SavedFit], str | None]:
    """Return the fits this tab runs and the house price series it shows."""
    fits = request.fits
    chosen = {name: fits[name] for name in InterestRatesProcess.drivers if name in fits}
    family = [name for name in fits if name.startswith(HousePriceProcess.driver_prefix)]
    home = None
    if family:
        home = _home(request.config)
        if home not in fits and all(_example(fits[name].data[0]) is not None for name in family):
            home = family[0]
        if home not in fits:
            raise FitError(
                f"The home's area and property type need the saved fit '{home}'. "
                "Save that fit or change the home's house price area and property type."
            )
        chosen[home] = fits[home]
    return chosen, home


class _Run:
    """The engine's inflation, interest rate, and house price processes for one set of paths."""

    def __init__(
        self,
        request: FuturesRequest,
        fits: Mapping[str, SavedFit],
        n_paths: int,
        linked: bool = False,
    ) -> None:
        assert request.config is not None
        self.draws = DrawSource(request.seed, n_paths)
        inflation = {n: request.fits[n] for n in InflationProcess.drivers if n in request.fits}
        calendar = Calendar(request.period.start)
        chosen = inflation | dict(fits)
        if linked:
            prefix = HousePriceProcess.driver_prefix
            chosen = {
                name: fit
                for name, fit in linked_fits(request.fits, chosen).items()
                if name in fits or not name.startswith(prefix)
            }
        self.macro = Macro(request.config.market, self.draws, n_paths, chosen, calendar)
        self.rates = self.macro.interest_rates
        self.housing: HousePriceProcess | None = self.macro.processes.get(HousePriceProcess.name)

    def step(self, month: int) -> None:
        """Move every process to `month`."""
        self.draws.set_month(month)
        inflation = self.macro.inflation(month)
        if self.housing is not None:
            self.housing.step(month, inflation)

    def values(self) -> dict[str, np.ndarray]:
        """Return this year's value of each driver."""
        found: dict[str, np.ndarray] = {}
        if self.rates is not None:
            found["policy"] = self.rates.bank_rate
            found["mortgage"] = self.rates.reference_mortgage_rate
            found["savings"] = self.rates.savings_rate
        if self.housing is not None:
            found["housing"] = self.housing.real
        return found


class RatesFutures:
    """Simulated interest rate and house price futures from the engine's processes."""

    def __init__(self, note: str = NOTE) -> None:
        self.note = note
        self._last: tuple[FuturesRequest, dict[str, Futures]] | None = None

    def __call__(self, driver: str, request: FuturesRequest) -> Futures | None:
        if self._last is None or self._last[0] is not request:
            self._last = (request, self._run(request))
        return self._last[1].get(driver)

    def _run(self, request: FuturesRequest) -> dict[str, Futures]:
        fits, home = _chosen(request)
        if not fits or request.config is None:
            return {}
        period = request.period
        calendar = Calendar(period.start)
        run = _Run(request, fits, request.n_paths, linked=True)
        paths: dict[str, list[np.ndarray]] = {}
        for month in range(period.months):
            run.step(month)
            if month % MONTHS_PER_YEAR == 0:
                for name, value in run.values().items():
                    paths.setdefault(name, []).append(value)
        starts = np.arange(0, period.months, MONTHS_PER_YEAR)
        weights = np.minimum(MONTHS_PER_YEAR, period.months - starts)
        months = tuple(calendar.month_at(int(start)) for start in starts)
        found = {}
        for name, yearly in paths.items():
            values = np.array(yearly)
            note = self.note
            if name == "housing" and home is not None:
                average = np.expm1(np.average(np.log1p(values), axis=0, weights=weights))
                note = f"Shows growth after inflation for {_series_name(home)}. {note}"
            else:
                average = np.average(values, axis=0, weights=weights)
            if name == "mortgage":
                note = f"Shows the 2-year fixed rate at {REFERENCE}. {note}"
            found[name] = Futures(months, bands(values), summarize(average), request.n_paths, note)
        return found


def _settled(request: FuturesRequest, fits: Mapping[str, SavedFit]) -> dict[str, np.ndarray]:
    """Return values drawn from the fitted distributions after they have settled."""
    if request.config is None:
        return {}
    run = _Run(request, fits, _FITTED_PATHS)
    paths: dict[str, list[np.ndarray]] = {}
    for month in range(2 * _FITTED_YEARS * MONTHS_PER_YEAR):
        run.step(month)
        if month % MONTHS_PER_YEAR == 0 and month >= _FITTED_YEARS * MONTHS_PER_YEAR:
            for name, value in run.values().items():
                paths.setdefault(name, []).append(value)
    return {name: np.array(values) for name, values in paths.items()}


@dataclass(frozen=True)
class Stored:
    """The public series stored with the app."""

    rates: Mapping[str, rates_model.RateSeries]
    houses: Mapping[str, HouseSeries]
    prices: Mapping[str, Series]


@cache
def _stored() -> Stored:
    return Stored(rates_model.load_rates(), load_house_prices(), load_series())


def _match[T: (rates_model.RateSeries, HouseSeries, Series)](
    source: DataSource, series: Iterable[T]
) -> T | None:
    return next(
        (s for s in series if s.source == source.source and s.version == source.version), None
    )


def _observed(fit: SavedFit, stored: Stored) -> np.ndarray | None:
    """Return the yearly values a fit used, if the same data is stored."""
    source = fit.data[0]
    example = _example(source)
    if example is not None:
        return example
    months = rates_model.yearly_months(str(source.end), source.start.year)
    if len(months) != source.observations:
        return None
    if fit.driver.startswith(HousePriceProcess.driver_prefix):
        house = _match(source, stored.houses.values())
        cpi = next((c for s in fit.data[1:] if (c := _match(s, stored.prices.values()))), None)
        if house is None or cpi is None:
            return None
        lookup = dict(zip(*real_growth(house, cpi), strict=True))
        values = np.array([lookup.get(m, np.nan) for m in months])
    else:
        series = _match(source, stored.rates.values())
        if series is None:
            return None
        values = series.at(months)
    return values if np.all(np.isfinite(values)) else None


def _history(fit: SavedFit, stored: Stored, fitted: np.ndarray | None) -> History | None:
    observed = _observed(fit, stored)
    if observed is None or fitted is None:
        return None
    start = fit.data[0].start.year
    years = tuple(start + i for i in range(observed.size))
    pooled = bands(fitted.reshape(1, -1))
    return History(years, observed, np.repeat(pooled, observed.size, axis=1), float(fitted.mean()))


def _parameters(
    fit: SavedFit, mean: str, unit: Callable[[float], str] = points, of: str = ""
) -> list[Parameter]:
    draws = fit.draws
    link = rates_model.LINKS.get(fit.model)
    other = "CPI" if link is rates_model.INFLATION_LINK else "Bank Rate"
    if link is not None:
        mean = f"{mean} when {other} is {rate(link.center)}"
    prefix = f"{of} " if of else ""
    found = [Parameter.of(mean, draws["mean"], unit)]
    if fit.model != INDEPENDENT:
        label = f"{prefix}carry-over from last year"
        found.append(Parameter.of(label[0].upper() + label[1:], draws["persistence"]))
    if link is not None:
        label = f"Response to each 1 pp of {other} above {rate(link.center)}"
        found.append(Parameter.of(label, draws[link.name] / 100.0, points))
    label = f"{prefix}yearly variation"
    found.append(Parameter.of(label[0].upper() + label[1:], draws["shock_scale"], points))
    return found


def _premiums(fit: SavedFit) -> list[Parameter]:
    """Return each other loan-to-value band's long-run premium over the reference band."""
    level = fit.draws["mean"]
    found = []
    for band in sorted(rates_model.MORTGAGE_SERIES):
        if band == rates_model.REFERENCE_LTV:
            continue
        premium = rates_model.ltv_premium(fit.draws, level, np.full(level.shape, band / 100.0))
        found.append(
            Parameter.of(
                f"Premium over {rate(_LTV)} at {rate(band / 100.0)} loan-to-value", premium, points
            )
        )
    return found


def _prefixed(fit: SavedFit, prefix: str) -> tuple[ValidationResult, ...]:
    return tuple(replace(check, name=f"{prefix}: {check.name}") for check in fit.validation)


def _page(
    fits: tuple[SavedFit, ...],
    parameters: list[Parameter],
    history: History | None,
    futures: Futures | None,
    checks: tuple[ValidationResult, ...] | None = None,
) -> Fitted:
    return Fitted(
        sources(fits),
        weakest(fits),
        fits[0].validation if checks is None else checks,
        tuple(parameters),
        history,
        futures,
    )


def read_rates_housing(
    request: FuturesRequest, futures: FuturesSource, stored: Stored | None = None
) -> dict[str, Fitted]:
    """Build the interest rate and house price pages from their saved fits.

    Raises:
        FitError: If the fits are incomplete, invalid, or do not match the home.
    """
    fits, home = _chosen(request)
    if not fits:
        return {}
    build_processes(fits, DrawSource(request.seed, 1), Calendar(request.period.start))
    if isinstance(futures, EngineFutures):
        futures = RatesFutures(EXAMPLE_NOTE if futures.note == EXAMPLE_NOTE else NOTE)
    data = _stored() if stored is None else stored
    settled = _settled(request, fits)

    def history(name: str, fit: SavedFit) -> History | None:
        return _history(fit, data, settled.get(name))

    pages: dict[str, Fitted] = {}
    if BANK_RATE in fits:
        bank, spread, premium = fits[BANK_RATE], fits[MORTGAGE_SPREAD], fits[LTV_PREMIUM]
        savings = fits[SAVINGS_SPREAD]
        mortgage = _parameters(spread, f"Spread above Bank Rate at {REFERENCE}", of="Spread")
        mortgage += _premiums(premium)
        mortgage += _parameters(premium, "", of="Premium")[1:]
        pages["policy"] = _page(
            (bank,),
            _parameters(bank, "Long-run average", rate),
            history("policy", bank),
            futures("policy", request),
        )
        pages["mortgage"] = _page(
            (spread, premium),
            mortgage,
            history("mortgage", spread),
            futures("mortgage", request),
            _prefixed(spread, "Mortgage rate") + _prefixed(premium, "Loan-to-value premium"),
        )
        pages["savings"] = _page(
            (savings,),
            _parameters(savings, "Spread below Bank Rate", of="Spread"),
            history("savings", savings),
            futures("savings", request),
        )
    if home is not None:
        fit = fits[home]
        pages["housing"] = _page(
            (fit,),
            _parameters(fit, "Long-run growth after inflation", rate),
            history("housing", fit),
            futures("housing", request),
        )
    return pages


RATES_HOUSING = DriverTab(
    "rates",
    "Rates and housing",
    (BANK_RATE_DRIVER, MORTGAGE_DRIVER, SAVINGS_DRIVER, HOUSING_DRIVER),
    read_rates_housing,
    (*InterestRatesProcess.drivers, *HousePriceProcess.drivers),
)
