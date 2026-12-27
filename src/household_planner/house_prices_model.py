"""Yearly house price model: closed-form fits, simulation, and validation.

Real house price growth for an area and property type follows a first-order yearly
autoregression. Local or short series are blended with a broader group. Growth rates are annual
decimals. See `docs/modeling/house-prices.md`.
"""

from __future__ import annotations

import argparse
import csv
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

import numpy as np
import yaml

from household_planner.calendar import CalendarMonth
from household_planner.config import MarketPriors, load_market_priors
from household_planner.config_io import REPOSITORY_ROOT
from household_planner.draws import DrawSource
from household_planner.fits import DataSource, SavedFit, ValidationResult, write_fit
from household_planner.inflation_model import (
    MAX_PERSISTENCE,
    Draws,
    Prior,
    Series,
    average_rate,
    fit_ar1,
    fit_independent,
    load_series,
)
from household_planner.macro import Macro

DATA_FOLDER = REPOSITORY_ROOT / "data" / "house_prices"
START_YEAR = 1997
LONG_RECORD_START_YEAR = 1950
BACKTEST_START = 10
HORIZONS = (1, 5)
MEDIAN_TOLERANCE = 0.015
WIDTH_BOUNDS = (0.7, 1.4)
PERSISTENCE_TOLERANCE = 0.2
PIT_BINS = 5
PIT_CRITICAL = 9.488  # 95th percentile of chi-square with 4 degrees of freedom.

AR1_NORMAL = "yearly_ar1_normal"
INDEPENDENT = "yearly_independent_normal"
UNITED_KINGDOM = "K02000001"
PROPERTY_TYPES = {
    "all": "AveragePrice",
    "detached": "DetachedPrice",
    "semi_detached": "SemiDetachedPrice",
    "terraced": "TerracedPrice",
    "flat": "FlatPrice",
}

HOUSE_PRICE_PRIOR = Prior(
    mean=0.02, mean_sd=0.02, persistence=0.5, persistence_sd=0.25, shock_sd=0.06
)
BLEND_YEARS = 15.0
BLEND_PERSISTENCE_SD = 0.2

Fitter = Callable[[np.ndarray, int], Draws]


@dataclass(frozen=True)
class HouseSeries:
    """Yearly house prices of one area and property type.

    Attributes:
        area: ONS area code.
        property_type: One of `PROPERTY_TYPES`.
        months: One month per year, in order.
        prices: Average price in each of those months.
        source: Name of the source.
        release_date: Date the data was released.
        version: Version of the data.
        broader_group: Key of the series this one is blended with, or `None`.
    """

    area: str
    property_type: str
    months: tuple[str, ...]
    prices: np.ndarray
    source: str
    release_date: date
    version: str
    broader_group: str | None = None

    @property
    def key(self) -> str:
        """Id of the series, such as `E12000007.flat`."""
        return f"{self.area}.{self.property_type}"


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _metadata(folder: Path) -> dict:
    return yaml.safe_load((folder / "metadata.yaml").read_text(encoding="utf-8"))["datasets"]


def _area_series(
    area: str,
    rows: list[dict[str, str]],
    broader: str | None,
    entry: Mapping,
    release_date: date,
    version: str,
) -> dict[str, HouseSeries]:
    series = {}
    for kind in PROPERTY_TYPES:
        kept = [row for row in rows if row[kind]]
        if not kept:
            continue
        group = f"{area}.all" if kind != "all" else (f"{broader}.all" if broader else None)
        item = HouseSeries(
            area=area,
            property_type=kind,
            months=tuple(row["month"] for row in kept),
            prices=np.array([float(row[kind]) for row in kept]),
            source=f"{entry['source']['publisher']} UK HPI {area} {kind}",
            release_date=release_date,
            version=version,
            broader_group=group,
        )
        series[item.key] = item
    return series


def load_house_prices(folder: Path = DATA_FOLDER) -> dict[str, HouseSeries]:
    """Load the stored house price series by their keys."""
    entry = _metadata(folder)["uk_hpi"]
    rows = _rows(folder / entry["file"])
    release = date.fromisoformat(entry["release_date"])
    series: dict[str, HouseSeries] = {}
    for area, info in entry["areas"].items():
        own = [row for row in rows if row["area"] == area]
        series |= _area_series(area, own, info["broader_group"], entry, release, entry["version"])
    return series


def load_local_area(
    path: Path,
    area: str,
    broader_group: str,
    release_date: date,
    version: str,
    folder: Path = DATA_FOLDER,
) -> dict[str, HouseSeries]:
    """Read one more area from a downloaded UK HPI full file, on the stored months."""
    entry = _metadata(folder)["uk_hpi"]
    months = sorted({row["month"] for row in _rows(folder / entry["file"])})
    found = {}
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["AreaCode"] == area:
                _, month, year = row["Date"].split("/")
                found[f"{year}-{month}"] = {k: row[c] for k, c in PROPERTY_TYPES.items()}
    rows = [{"month": m} | found[m] for m in months if m in found]
    if not rows or rows[-1]["month"] != months[-1]:
        raise ValueError(f"{path}: no prices for area {area} up to {months[-1]}.")
    return _area_series(area, rows, broader_group, entry, release_date, version)


def real_growth(series: HouseSeries, cpi: Series) -> tuple[tuple[str, ...], np.ndarray]:
    """Return yearly house price growth after CPI inflation, since `START_YEAR`."""
    index = dict(zip(cpi.months, cpi.index, strict=True))
    try:
        levels = np.array([index[m] for m in series.months])
    except KeyError as error:
        raise ValueError(f"{cpi.source} has no value for {error.args[0]}.") from error
    real = series.prices / levels
    growth = real[1:] / real[:-1] - 1.0
    months = series.months[1:]
    keep = np.array([int(m[:4]) >= START_YEAR for m in months])
    return tuple(m for m, k in zip(months, keep, strict=True) if k), growth[keep]


def nominal_growth(real: float | np.ndarray, cpi: float | np.ndarray) -> float | np.ndarray:
    """Turn real house price growth into nominal growth."""
    return (1.0 + real) * (1.0 + cpi) - 1.0


def _annual(folder: Path, entry: Mapping) -> dict[int, float]:
    return {int(r["year"]): float(r["price"]) for r in _rows(folder / entry["file"])}


def splice(older: Mapping[int, float], newer: Mapping[int, float]) -> dict[int, float]:
    """Join an older annual series onto a newer one at the newer one's first year."""
    first = min(newer)
    if first not in older:
        raise ValueError(f"The older series has no value for {first}.")
    scale = newer[first] / older[first]
    return {y: v * scale for y, v in older.items() if y < first} | dict(newer)


def load_long_record(rpi: Series, folder: Path = DATA_FOLDER) -> np.ndarray:
    """Return yearly real UK house price growth since `LONG_RECORD_START_YEAR`."""
    meta = _metadata(folder)
    prices = splice(_annual(folder, meta["ons_table22"]), _annual(folder, meta["uk_hpi_annual"]))
    years = sorted(y for y in prices if y >= LONG_RECORD_START_YEAR - 1)
    labels = np.array([int(m[:4]) for m in rpi.months])
    deflator = np.array([rpi.index[labels == y].mean() for y in years])
    real = np.array([prices[y] for y in years]) / deflator
    return real[1:] / real[:-1] - 1.0


def blend_prior(group: Mapping[str, np.ndarray]) -> Prior:
    """Center a local series' prior on its broader group, worth `BLEND_YEARS` of data."""
    persistence = float(np.mean(group["persistence"]))
    shock = float(np.mean(group["shock_scale"]))
    return Prior(
        mean=float(np.mean(group["mean"])),
        mean_sd=shock / math.sqrt(BLEND_YEARS) / (1.0 - persistence),
        persistence=persistence,
        persistence_sd=BLEND_PERSISTENCE_SD,
        shock_sd=shock,
        shock_weight=BLEND_YEARS,
    )


def local_weight(years: int) -> float:
    """Return the approximate share of the fitted mean that comes from the local data."""
    return years / (years + BLEND_YEARS)


class _Shocks:
    """Normal and uniform draws from a `DrawSource`, one new stream per call."""

    def __init__(self, seed: int, n_paths: int, name: str) -> None:
        self._source = DrawSource(seed, n_paths)
        self._name = name
        self._step = 0

    def _advance(self) -> None:
        self._source.set_month(self._step)
        self._step += 1

    def normal(self, years: int = 1, mean: float = 0.0, std: float = 1.0) -> np.ndarray:
        out = []
        for _ in range(years):
            self._advance()
            out.append(self._source.normal(self._name, mean, std))
        return np.array(out)

    def choice(self, values: np.ndarray, years: int) -> np.ndarray:
        out = []
        for _ in range(years):
            self._advance()
            out.append(values[(self._source.random(self._name) * values.size).astype(int)])
        return np.array(out)


def prior_draws(prior: Prior, n_draws: int, seed: int) -> Draws:
    """Draw parameters from the prior alone, before any data."""
    shocks = _Shocks(seed, n_draws, "house_prices.prior")
    shape = 1.0 + prior.shock_weight / 2.0
    rate = prior.shock_sd**2 * (shape - 1.0)
    gamma = np.square(shocks.normal(round(2 * shape))).sum(axis=0) / 2.0
    scale = np.sqrt(rate / gamma)
    spread = scale / prior.shock_sd
    z_offset, z_persistence = shocks.normal(2)
    offset = prior.mean_sd * (1.0 - prior.persistence) * spread * z_offset
    persistence = prior.persistence + prior.persistence_sd * spread * z_persistence
    ok = (persistence >= 0.0) & (persistence <= MAX_PERSISTENCE)
    return {
        "mean": prior.mean + offset[ok] / (1.0 - persistence[ok]),
        "persistence": persistence[ok],
        "shock_scale": scale[ok],
    }


def simulate_growth(
    draws: Mapping[str, np.ndarray], start: float, years: int, seed: int
) -> np.ndarray:
    """Simulate yearly real growth, one path per parameter draw, shaped (years, paths)."""
    mean, persistence, scale = draws["mean"], draws["persistence"], draws["shock_scale"]
    shocks = _Shocks(seed, mean.size, "house_prices.shock").normal(years)
    paths = np.empty_like(shocks)
    current = np.full(mean.size, start)
    for year in range(years):
        current = mean + persistence * (current - mean) + scale * shocks[year]
        paths[year] = current
    return paths


def crps(samples: np.ndarray, observed: float) -> float:
    """Return the continuous ranked probability score of a sample forecast. Lower is better."""
    ordered = np.sort(samples)
    n = ordered.size
    spread = np.sum((2.0 * np.arange(1, n + 1) - n - 1) * ordered) / n**2
    return float(np.mean(np.abs(ordered - observed)) - spread)


def _persistence(rates: np.ndarray) -> np.ndarray:
    before, after = rates[:-1] - rates[:-1].mean(0), rates[1:] - rates[1:].mean(0)
    return (before * after).sum(0) / (before * before).sum(0)


def _width(values: np.ndarray) -> np.ndarray:
    low, high = np.percentile(values, [10, 90], axis=0)
    return high - low


def _rolling(rates: np.ndarray, years: int) -> np.ndarray:
    logs = np.concatenate([np.zeros((1, *rates.shape[1:])), np.cumsum(np.log1p(rates), axis=0)])
    return np.expm1((logs[years:] - logs[:-years]) / years)


def history_statistics(rates: np.ndarray) -> dict[str, np.ndarray]:
    """Summarize yearly histories shaped (years, paths)."""
    return {
        "Spread": rates.std(axis=0),
        "Largest yearly jump": np.abs(np.diff(rates, axis=0)).max(axis=0),
        "Persistence": _persistence(rates),
        "1-year width in simulated histories": _width(rates),
        "5-year width in simulated histories": _width(_rolling(rates, 5)),
    }


def _check(
    name: str, ok: bool, detail: str, value: float, threshold: float | None = None
) -> ValidationResult:
    return ValidationResult(name, "pass" if ok else "fail", detail, float(value), threshold)


def _span(values: np.ndarray) -> str:
    return " / ".join(f"{v:.2%}" for v in values)


def prior_check(prior: Prior, seed: int, n_draws: int = 4_000) -> ValidationResult:
    """Check that the prior implies plausible growth before fitting."""
    draws = prior_draws(prior, n_draws, seed)
    growth = simulate_growth(draws, prior.mean, 10, seed)[-1]
    low, high = np.percentile(growth, [2.5, 97.5])
    parts = []
    for name, values in draws.items():
        a, b = np.percentile(values, [2.5, 97.5])
        fmt = ".2f" if name == "persistence" else ".2%"
        parts.append(f"{name} {a:{fmt}} to {b:{fmt}}")
    detail = f"95% prior ranges: {'; '.join(parts)}; one-year real growth {low:.2%} to {high:.2%}."
    return _check("Prior check", -0.5 < low and high < 0.6, detail, float(high - low))


def recovery_check(seed: int) -> ValidationResult:
    """Check that known parameters fall inside the 90% interval on synthetic data."""
    truth = {"mean": 0.02, "persistence": 0.5, "shock_scale": 0.06}
    fixed = {k: np.array([v]) for k, v in truth.items()}
    rates = simulate_growth(fixed, truth["mean"], 2_000, seed)[:, 0]
    draws = fit_ar1(rates, HOUSE_PRICE_PRIOR, 2_000, seed)
    inside = []
    for name, value in truth.items():
        low, high = np.percentile(draws[name], [5, 95])
        inside.append(low <= value <= high)
    detail = f"{sum(inside)} of 3 known parameters inside their 90% interval."
    return _check("Parameter recovery", all(inside), detail, sum(inside), 3)


def predictive_checks(rates: np.ndarray, draws: Draws, seed: int) -> list[ValidationResult]:
    """Compare observed statistics with simulated histories of the same length."""
    simulated = history_statistics(simulate_growth(draws, rates[0], rates.size, seed))
    observed = history_statistics(rates[:, None])
    results = []
    for name, value in observed.items():
        low, high = np.percentile(simulated[name], [2.5, 97.5])
        value = float(value[0])
        detail = f"Observed {value:.4f}; 95% of simulated histories {low:.4f} to {high:.4f}."
        ok = bool(low <= value <= high)
        if "width" in name:
            status = "pass" if ok else "warn"
            results.append(ValidationResult(name, status, detail, value, None))
        else:
            results.append(_check(name, ok, detail, value))
    model = float(np.median(simulated["Persistence"]))
    seen = float(observed["Persistence"][0])
    gap = abs(model - seen)
    detail = f"Median simulated persistence {model:.2f}; observed {seen:.2f}."
    results.append(
        _check(
            "Persistence against history",
            gap <= PERSISTENCE_TOLERANCE,
            detail,
            gap,
            PERSISTENCE_TOLERANCE,
        )
    )
    return results


def fixed_assumption_paths(priors: MarketPriors, years: int, n_paths: int, seed: int) -> np.ndarray:
    """Return yearly real home value growth from the engine's current fixed assumptions."""
    source = DrawSource(seed, n_paths)
    macro = Macro(priors, source, n_paths)
    index = [np.ones(n_paths)]
    growth = []
    for month in range(12 * years):
        source.set_month(month)
        cumulative = macro.inflation(month).cumulative
        if month % 12 == 11:
            index.append(cumulative.copy())
            nominal = np.clip(
                source.normal(
                    "housing.home_value_growth",
                    priors.home_value_growth_mean,
                    priors.home_value_growth_std,
                ),
                *priors.home_value_growth_bounds,
            )
            growth.append(nominal / (index[-1] / index[-2]) - 1.0)
    return np.array(growth)


def _binomial_range(n: int, p: float) -> tuple[int, int]:
    pmf = np.array([math.comb(n, k) * p**k * (1 - p) ** (n - k) for k in range(n + 1)])
    cdf = np.cumsum(pmf)
    return int(np.searchsorted(cdf, 0.025)), int(np.searchsorted(cdf, 0.975))


@dataclass(frozen=True)
class Backtest:
    """Results of a rolling backtest.

    Attributes:
        scores: Average forecast score of the model and each benchmark.
        errors: Root mean squared one-year error of each forecast's median.
        coverage: Number of one-year outcomes inside each interval.
        ranks: Position of each one-year outcome in its forecast distribution, from 0 to 1.
        decade: Outcomes inside the 80% interval at 10 years, and the number of windows.
    """

    scores: dict[str, float]
    errors: dict[str, float]
    coverage: dict[float, int]
    ranks: np.ndarray
    decade: tuple[int, int]

    def ratio(self, benchmark: str) -> float:
        """Return the model's score relative to a benchmark. Below 1 is better."""
        return self.scores["model"] / self.scores[benchmark]


def _inside(sample: np.ndarray, observed: float, level: float) -> bool:
    tail = 50.0 * (1.0 - level)
    low, high = np.percentile(sample, [tail, 100.0 - tail])
    return bool(low <= observed <= high)


def backtest(
    rates: np.ndarray, fitter: Fitter, fixed: np.ndarray, seed: int, n_paths: int = 2_000
) -> Backtest:
    """Score forecasts made at each year using only the years before it."""
    if rates.size < BACKTEST_START + max(HORIZONS):
        raise ValueError("The backtest needs at least 15 yearly values.")
    scores: dict[str, dict[int, list[float]]] = {}
    errors: dict[str, list[float]] = {}
    coverage = {0.5: 0, 0.8: 0}
    ranks = []
    decade_hits = decade_windows = 0
    years = max(HORIZONS)
    for t in range(BACKTEST_START, rates.size):
        past = rates[:t]
        shocks = _Shocks(seed + t, n_paths, "house_prices.benchmark")
        model = simulate_growth(fitter(past, seed + t), past[-1], 10, seed + t)
        forecasts = {
            "model": model,
            "historical distribution": shocks.choice(past, years),
            "historical mean": shocks.normal(years, past.mean(), past.std()),
            "random walk": np.maximum(
                past[-1] + np.cumsum(shocks.normal(years, 0.0, np.diff(past).std()), 0), -0.99
            ),
            "fixed assumptions": fixed[:years],
        }
        for horizon in HORIZONS:
            if t + horizon > rates.size:
                continue
            observed = float(average_rate(rates[t : t + horizon]))
            for name, paths in forecasts.items():
                sample = average_rate(paths[:horizon])
                scores.setdefault(name, {}).setdefault(horizon, []).append(crps(sample, observed))
                if horizon == 1:
                    errors.setdefault(name, []).append(observed - float(np.median(sample)))
                    if name == "model":
                        ranks.append(float(np.mean(sample <= observed)))
                        for level in coverage:
                            coverage[level] += _inside(sample, observed, level)
        if t + 10 <= rates.size:
            observed = float(average_rate(rates[t : t + 10]))
            decade_hits += _inside(average_rate(model), observed, 0.8)
            decade_windows += 1
    averaged = {
        name: float(np.mean([np.mean(v) for v in by.values()])) for name, by in scores.items()
    }
    rmse = {name: float(np.sqrt(np.mean(np.square(v)))) for name, v in errors.items()}
    return Backtest(averaged, rmse, coverage, np.array(ranks), (decade_hits, decade_windows))


def backtest_checks(result: Backtest) -> list[ValidationResult]:
    """Turn a backtest into validation results."""
    checks = []
    for name in ("historical distribution", "fixed assumptions"):
        ratio = result.ratio(name)
        detail = f"Forecast score is {ratio:.2f} times that of the {name}."
        checks.append(_check(f"Backtest against the {name}", ratio < 1.0, detail, ratio, 1.0))
    for name in ("historical mean", "random walk"):
        ratio = result.ratio(name)
        detail = (
            f"Forecast score is {ratio:.2f} times that of the {name}. One-year error "
            f"{result.errors['model']:.2%} against {result.errors[name]:.2%}. "
            "Reported for comparison."
        )
        status = "pass" if ratio < 1.0 else "warn"
        checks.append(ValidationResult(f"Backtest against the {name}", status, detail, ratio, None))
    n = result.ranks.size
    for level, hits in result.coverage.items():
        low, high = _binomial_range(n, level)
        detail = f"{hits} of {n} outcomes inside; expected {low} to {high}."
        checks.append(_check(f"{level:.0%} interval coverage", low <= hits <= high, detail, hits))
    counts = np.bincount(
        np.minimum((result.ranks * PIT_BINS).astype(int), PIT_BINS - 1), minlength=PIT_BINS
    )
    expected = n / PIT_BINS
    statistic = float(np.sum((counts - expected) ** 2 / expected))
    detail = f"Outcomes per fifth of the forecast distribution: {', '.join(map(str, counts))}."
    checks.append(
        _check(
            "Spread across the forecast distribution",
            statistic <= PIT_CRITICAL,
            detail,
            statistic,
            PIT_CRITICAL,
        )
    )
    hits, windows = result.decade
    if windows:
        low, high = _binomial_range(windows, 0.8)
        detail = (
            f"{hits} of {windows} overlapping 10-year windows inside the 80% interval; "
            f"expected {low} to {high}. Warning only."
        )
        status = "pass" if low <= hits <= high else "warn"
        checks.append(ValidationResult("10-year coverage", status, detail, hits, None))
    return checks


def _range(values: np.ndarray) -> np.ndarray:
    return np.percentile(values, [10, 50, 90])


def range_checks(
    draws: Draws, rates: np.ndarray, long_record: np.ndarray, seed: int
) -> list[ValidationResult]:
    """Compare simulated 1-, 5-, and 10-year ranges with history."""
    paths = simulate_growth(draws, float(np.mean(draws["mean"])), 20, seed)[10:]
    checks = []
    for years in (1, 5, 10):
        simulated = _range(average_rate(paths[:years]))
        recent = _range(_rolling(rates, years))
        record = _range(_rolling(long_record, years))
        detail = (
            f"p10 / p50 / p90: model {_span(simulated)}; since {START_YEAR} {_span(recent)}; "
            f"long record {_span(record)}."
        )
        gap = abs(simulated[1] - recent[1])
        checks.append(
            _check(f"{years}-year median", gap <= MEDIAN_TOLERANCE, detail, gap, MEDIAN_TOLERANCE)
        )
        width = simulated[2] - simulated[0]
        ratio = width / (recent[2] - recent[0])
        if years == 10:
            ok = WIDTH_BOUNDS[0] <= ratio and width <= record[2] - record[0]
            status = "pass" if ok else "warn"
            checks.append(ValidationResult("10-year width", status, detail, float(width), None))
        else:
            ok = WIDTH_BOUNDS[0] <= ratio <= WIDTH_BOUNDS[1]
            text = f"Width is {ratio:.2f} times history; allowed 0.7 to 1.4."
            checks.append(_check(f"{years}-year width", ok, text, ratio))
    return checks


def evidence_strength(years: int, weight: float | None, checks: list[ValidationResult]) -> str:
    """Label how much direct evidence supports a fit."""
    if years < 15 or (weight is not None and weight < 0.5):
        return "limited"
    failed = any(check.status == "fail" for check in checks)
    return "strong" if years >= 30 and weight is None and not failed else "moderate"


def _month(text: str) -> CalendarMonth:
    return CalendarMonth(*map(int, text.split("-")))


def _source(item: HouseSeries | Series, months: tuple[str, ...]) -> DataSource:
    return DataSource(
        item.source,
        _month(months[0]),
        _month(months[-1]),
        item.release_date,
        item.version,
        len(months),
    )


def _fitter(
    series: Mapping[str, HouseSeries],
    key: str,
    cpi: Series,
    fit: Callable[[np.ndarray, Prior, int, int], Draws],
    n_draws: int,
) -> Fitter:
    """Return a fitter that also refits the broader group on the same earlier years."""
    item = series[key]
    if item.broader_group is None:
        return lambda past, s: fit(past, HOUSE_PRICE_PRIOR, n_draws, s)
    months, _ = real_growth(item, cpi)
    group_months, group_rates = real_growth(series[item.broader_group], cpi)
    group_fitter = _fitter(series, item.broader_group, cpi, fit, n_draws)

    def blended(past: np.ndarray, s: int) -> Draws:
        end = group_months.index(months[past.size - 1]) + 1
        prior = blend_prior(group_fitter(group_rates[:end], s + 1_000))
        if fit is fit_independent:
            prior = replace(prior, mean_sd=prior.shock_sd / math.sqrt(BLEND_YEARS))
        return fit(past, prior, n_draws, s)

    return blended


def fit_house_prices(
    series: Mapping[str, HouseSeries],
    cpi: Series,
    long_record: np.ndarray,
    fixed_priors: MarketPriors,
    key: str = f"{UNITED_KINGDOM}.all",
    n_draws: int = 4_000,
    seed: int = 2026,
    backtest_paths: int = 2_000,
) -> tuple[SavedFit, dict[str, Backtest]]:
    """Fit and validate real house price growth for one area and property type."""
    item = series[key]
    months, rates = real_growth(item, cpi)
    fixed = fixed_assumption_paths(fixed_priors, max(HORIZONS), backtest_paths, seed)
    prior = HOUSE_PRICE_PRIOR
    sources = [_source(item, months), _source(cpi, months)]
    weight = None
    if item.broader_group is not None:
        group = series[item.broader_group]
        group_months, group_rates = real_growth(group, cpi)
        group_draws = _fitter(series, group.key, cpi, fit_ar1, n_draws)(group_rates, seed + 1_000)
        prior = blend_prior(group_draws)
        weight = local_weight(rates.size - 1)
        sources.append(_source(group, group_months))

    checks = [prior_check(prior, seed), recovery_check(seed)]
    backtests: dict[str, Backtest] = {}
    if rates.size < BACKTEST_START + max(HORIZONS):
        model = AR1_NORMAL
        draws = _fitter(series, key, cpi, fit_ar1, n_draws)(rates, seed)
        detail = f"Only {rates.size} yearly values, too few for the backtest and range checks."
        checks.append(ValidationResult("Backtest", "warn", detail, rates.size, None))
    else:
        for model, fit in ((AR1_NORMAL, fit_ar1), (INDEPENDENT, fit_independent)):
            draws = _fitter(series, key, cpi, fit, n_draws)(rates, seed)
            fitter = _fitter(series, key, cpi, fit, backtest_paths)
            result = backtests[model] = backtest(rates, fitter, fixed, seed, backtest_paths)
            if result.ratio("historical distribution") < 1.0:
                break
        checks += predictive_checks(rates, draws, seed) + backtest_checks(result)
        checks += range_checks(draws, rates, long_record, seed)
    if weight is not None:
        detail = f"About {weight:.0%} of the fitted mean comes from this series' own data."
        checks.append(ValidationResult("Blend weight", "pass", detail, weight, None))
    saved = SavedFit(
        driver=f"house_prices.{key}",
        model=model,
        data=tuple(sources),
        seed=seed,
        diagnostics=None,
        draws=draws,
        evidence_strength=evidence_strength(rates.size, weight, checks),
        validation=tuple(checks),
        initial_state={"real_growth": float(rates[-1])},
    )
    return saved, backtests


def main(argv: list[str] | None = None) -> None:
    """Fit the house price model and save it outside the repository."""
    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("output", type=Path, help="Folder outside the repository for the fit.")
    parser.add_argument("--area", default=UNITED_KINGDOM, help="ONS area code.")
    parser.add_argument("--type", default="all", choices=PROPERTY_TYPES)
    parser.add_argument("--hpi-file", type=Path, help="Downloaded UK HPI full file.")
    parser.add_argument("--broader-group", help="Stored area code to blend a local area with.")
    parser.add_argument("--release-date", type=date.fromisoformat)
    parser.add_argument("--version")
    args = parser.parse_args(argv)
    series = load_house_prices()
    if args.hpi_file:
        if not (args.broader_group and args.release_date and args.version):
            parser.error("--hpi-file needs --broader-group, --release-date, and --version.")
        if f"{args.broader_group}.all" not in series:
            parser.error(f"Unknown broader group {args.broader_group}.")
        series |= load_local_area(
            args.hpi_file, args.area, args.broader_group, args.release_date, args.version
        )
    key = f"{args.area}.{args.type}"
    if key not in series:
        parser.error(f"No house price series {key}.")
    inflation = load_series()
    priors = load_market_priors(REPOSITORY_ROOT / "configs" / "example_market.yaml")
    long_record = load_long_record(inflation["CDKO"])
    fit, backtests = fit_house_prices(series, inflation["D7BT"], long_record, priors, key)
    for model, result in backtests.items():
        print(model, {k: round(v * 100, 3) for k, v in result.scores.items()})
        print("  one-year error", {k: round(v * 100, 2) for k, v in result.errors.items()})
    write_fit(fit, args.output / f"{fit.driver}.json")
    print(fit.driver, fit.model, fit.evidence_strength)
    print({k: round(float(v.mean()), 4) for k, v in fit.draws.items()})
    for check in fit.validation:
        print(f"  {check.status}: {check.name}. {check.detail}")


if __name__ == "__main__":
    main()
