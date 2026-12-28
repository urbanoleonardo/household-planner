"""Yearly interest rate models: closed-form fits, simulation, and validation.

Bank Rate is a mean-reverting rate that responds to inflation. Mortgage rates are Bank Rate plus
a spread by LTV, and the savings rate is Bank Rate minus a spread. Rates are annual decimals.
See `docs/modeling/interest-rates.md`.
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

from household_planner import inflation_model as inflation
from household_planner.calendar import CalendarMonth
from household_planner.config import MarketPriors, load_market_priors
from household_planner.config_io import REPOSITORY_ROOT
from household_planner.draws import DrawSource
from household_planner.fits import DataSource, SavedFit, ValidationResult, write_fit
from household_planner.inflation_model import (
    AR1_NORMAL,
    CPI_TARGET,
    HORIZONS,
    INDEPENDENT,
    LONG_HORIZON,
    PIT_BINS,
    PIT_LIMIT,
    START_YEAR,
    Backtest,
    Draws,
    Prior,
    _binomial_range,
    _check,
    _failures,
    _persistence,
    _span,
    _width,
    crps,
)
from household_planner.tax_and_mortgage import ltv_rate_spread

DATA_FOLDER = REPOSITORY_ROOT / "data" / "interest_rates"
MAX_PERSISTENCE = 0.95
RATE_FLOOR = 0.0
BACKTEST_PATHS = 1_000
RICHER_GAIN = 0.05
ACCEPTED_SPREAD_LIMITS = ("bank_rate", "mortgage_rate")
ACCEPTED_LIMIT = "Accepted limit:"

BANK_RATE_SERIES = "IUDBEDR"
SAVINGS_SERIES = "IUMB6VL"
REFERENCE_LTV = 75
MORTGAGE_SERIES = {60: "IUMZICQ", 75: "IUMBV34", 85: "IUMZICR", 90: "IUMB482", 95: "IUM2WTL"}
LONG_RECORD_SERIES = {
    "bank_rate": "LONG_BANK_RATE",
    "mortgage_rate": "LONG_MORTGAGE_RATE",
    "savings_rate": "LONG_SAVINGS_RATE",
}

INFLATION_LINKED = "yearly_ar1_inflation_linked"
BANK_RATE_LINKED = "yearly_ar1_bank_rate_linked"
AR1 = AR1_NORMAL

BANK_RATE_PRIOR = Prior(0.030, 0.010, 0.80, 0.15, 0.010)
MORTGAGE_SPREAD_PRIOR = Prior(0.010, 0.0075, 0.50, 0.25, 0.010)
LTV_PREMIUM_PRIOR = Prior(0.010, 0.010, 0.50, 0.25, 0.005)
SAVINGS_SPREAD_PRIOR = Prior(0.005, 0.010, 0.70, 0.20, 0.005)


class _Noise:
    """Successive random values from named `DrawSource` streams."""

    def __init__(self, seed: int, name: str) -> None:
        self._seed, self._name, self._count = seed, name, 0
        self._sources: dict[int, DrawSource] = {}

    def _source(self, n: int) -> DrawSource:
        source = self._sources.get(n) or self._sources.setdefault(n, DrawSource(self._seed, n))
        source.set_month(self._count)
        self._count += 1
        return source

    def standard_normal(self, size: int | tuple[int, ...]) -> np.ndarray:
        shape = (size,) if isinstance(size, int) else tuple(size)
        values = self._source(math.prod(shape)).normal(f"rates.{self._name}", 0.0, 1.0)
        return values.reshape(shape)

    def uniform(self, size: int | tuple[int, ...]) -> np.ndarray:
        shape = (size,) if isinstance(size, int) else tuple(size)
        return self._source(math.prod(shape)).random(f"rates.{self._name}").reshape(shape)

    def gamma(self, shape: float, n: int) -> np.ndarray:
        """Draw gamma values with the Marsaglia and Tsang method."""
        if shape < 1.0:
            raise ValueError("The gamma shape must be at least 1.")
        d = shape - 1.0 / 3.0
        c = 1.0 / np.sqrt(9.0 * d)
        out = np.empty(n)
        todo = np.arange(n)
        while todo.size:
            x = self.standard_normal(todo.size)
            u = self.uniform(todo.size)
            v = (1.0 + c * x) ** 3
            ok = (v > 0) & (np.log(u) < 0.5 * x**2 + d - d * v + d * np.log(np.maximum(v, 1e-300)))
            out[todo[ok]] = d * v[ok]
            todo = todo[~ok]
        return out


@dataclass(frozen=True)
class RateSeries:
    """A monthly interest rate series and its provenance."""

    months: tuple[str, ...]
    rates: np.ndarray
    source: str
    release_date: date
    version: str

    def at(self, months: tuple[str, ...]) -> np.ndarray:
        """Return the rates in the given months, with NaN where none was published."""
        lookup = dict(zip(self.months, self.rates, strict=True))
        return np.array([lookup.get(m, np.nan) for m in months], dtype=float)


def load_rates(folder: Path = DATA_FOLDER) -> dict[str, RateSeries]:
    """Load stored interest rate series, converting published percentages to decimals."""
    meta = yaml.safe_load((folder / "metadata.yaml").read_text(encoding="utf-8"))["series"]
    series = {}
    for series_id, entry in meta.items():
        with (folder / entry["file"]).open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        series[series_id] = RateSeries(
            months=tuple(row["month"] for row in rows),
            rates=np.array([float(row["rate"]) for row in rows]) / 100.0,
            source=f"{entry['source']['publisher']} {entry['source']['series_id']}",
            release_date=date.fromisoformat(entry["release_date"]),
            version=entry["version"],
        )
    return series


def yearly_months(last: str, start_year: int = START_YEAR) -> tuple[str, ...]:
    """Return one month per year from `start_year`, ending in `last`."""
    year, month = last.split("-")
    return tuple(f"{y}-{month}" for y in range(start_year, int(year) + 1))


def _posterior(
    design: np.ndarray,
    target: np.ndarray,
    prior_mean: np.ndarray,
    prior_sd: np.ndarray,
    prior: Prior,
    n_draws: int,
    noise: _Noise,
) -> tuple[np.ndarray, np.ndarray]:
    """Draw coefficients and shock standard deviations from a normal-inverse-gamma posterior."""
    variance = prior.shock_sd**2
    precision0 = np.diag(variance / prior_sd**2)
    precision = precision0 + design.T @ design
    covariance = np.linalg.inv(precision)
    center = covariance @ (precision0 @ prior_mean + design.T @ target)
    shape = 1.0 + prior.shock_weight / 2.0
    rate = variance * (shape - 1.0)
    rate += 0.5 * (
        target @ target + prior_mean @ precision0 @ prior_mean - center @ precision @ center
    )
    variances = rate / noise.gamma(shape + target.size / 2.0, n_draws)
    z = noise.standard_normal((n_draws, center.size)) @ np.linalg.cholesky(covariance).T
    return center + z * np.sqrt(variances)[:, None], np.sqrt(variances)


@dataclass(frozen=True)
class Link:
    """Another rate that a yearly rate or spread responds to in the same year.

    Attributes:
        name: Parameter name of the response.
        center: Value of the other rate at which the response is zero.
        prior: Center and spread of the belief about the response.
        bounds: Lowest and highest response allowed.
    """

    name: str
    center: float
    prior: tuple[float, float]
    bounds: tuple[float, float]


INFLATION_LINK = Link("inflation_response", CPI_TARGET, (0.25, 0.20), (0.0, 1.0))
BANK_RATE_LINK = Link("bank_rate_response", 0.03, (0.0, 0.50), (-1.0, 1.0))
LINKS = {INFLATION_LINKED: INFLATION_LINK, BANK_RATE_LINKED: BANK_RATE_LINK}


def fit_rate(
    values: np.ndarray,
    prior: Prior,
    n_draws: int,
    seed: int,
    model: str = AR1,
    link: Link | None = None,
    driver: np.ndarray | None = None,
) -> Draws:
    """Fit a yearly rate or spread in closed form.

    Missing years are NaN and are skipped. An empty `values` draws from the prior. With a
    `link`, the rate also responds to `driver` in the same year.
    """
    values = np.asarray(values, dtype=float)
    noise = _Noise(seed, "fit")
    if model == INDEPENDENT:
        observed = values[np.isfinite(values)]
        coef, scale = _posterior(
            np.ones((observed.size, 1)),
            observed,
            np.array([prior.mean]),
            np.array([prior.mean_sd]),
            prior,
            n_draws,
            noise,
        )
        return {"mean": coef[:, 0], "persistence": np.zeros(n_draws), "shock_scale": scale}
    if model not in (AR1, INFLATION_LINKED, BANK_RATE_LINKED):
        raise ValueError(f"Unknown interest rate model {model}.")
    centered = values - prior.mean
    columns = [np.ones(max(values.size - 1, 0)), centered[:-1]]
    prior_mean = [0.0, prior.persistence]
    prior_sd = [prior.mean_sd * (1.0 - prior.persistence), prior.persistence_sd]
    if link is not None:
        if driver is None or driver.shape != values.shape:
            raise ValueError(f"{link.name} needs one driver value per rate.")
        columns.append(driver[1:] - link.center)
        prior_mean.append(link.prior[0])
        prior_sd.append(link.prior[1])
    design, target = np.column_stack(columns), centered[1:]
    keep = np.isfinite(target) & np.all(np.isfinite(design), axis=1)
    kept: list[np.ndarray] = []
    count = 0
    while count < n_draws:
        coef, scale = _posterior(
            design[keep],
            target[keep],
            np.array(prior_mean),
            np.array(prior_sd),
            prior,
            n_draws,
            noise,
        )
        ok = (coef[:, 1] >= 0.0) & (coef[:, 1] <= MAX_PERSISTENCE)
        if link is not None:
            ok &= (coef[:, 2] >= link.bounds[0]) & (coef[:, 2] <= link.bounds[1])
        if not ok.any():
            raise ValueError("No stationary model fits these rates.")
        kept.append(np.column_stack([coef[ok], scale[ok]]))
        count += int(ok.sum())
    params = np.concatenate(kept)[:n_draws].T
    draws = {
        "mean": prior.mean + params[0] / (1.0 - params[1]),
        "persistence": params[1],
        "shock_scale": params[-1],
    }
    if link is not None:
        draws[link.name] = params[2]
    return draws


def next_rate(
    draws: Mapping[str, np.ndarray],
    previous: np.ndarray | float,
    shock: np.ndarray | float = 0.0,
    driver: np.ndarray | float | None = None,
) -> np.ndarray:
    """Return next year's rate or spread, given a standard normal `shock`.

    `driver` is that year's CPI for Bank Rate, or that year's Bank Rate for a linked spread.
    """
    mean = draws["mean"]
    rate = mean + draws["persistence"] * (previous - mean) + draws["shock_scale"] * shock
    for link in (INFLATION_LINK, BANK_RATE_LINK):
        if link.name in draws:
            if driver is None:
                raise ValueError(f"This model needs a driver for {link.name}.")
            rate = rate + draws[link.name] * (driver - link.center)
    return rate


def simulate(
    draws: Mapping[str, np.ndarray],
    start: float,
    shocks: np.ndarray,
    driver: np.ndarray | None = None,
) -> np.ndarray:
    """Simulate yearly values from standard normal `shocks` shaped (years, paths)."""
    paths = np.empty(shocks.shape)
    current = np.full(shocks.shape[1], start, dtype=float)
    for year, shock in enumerate(shocks):
        current = next_rate(draws, current, shock, None if driver is None else driver[year])
        paths[year] = current
    return paths


def bank_rate(latent: np.ndarray) -> np.ndarray:
    """Return Bank Rate, which does not fall below zero."""
    return np.maximum(latent, RATE_FLOOR)


def mortgage_rate(
    bank: np.ndarray, spread: np.ndarray, premium: np.ndarray | float = 0.0
) -> np.ndarray:
    """Return the mortgage rate: Bank Rate plus the spread for the loan's LTV."""
    return np.maximum(bank + spread + premium, RATE_FLOOR)


def savings_rate(bank: np.ndarray, spread: np.ndarray) -> np.ndarray:
    """Return the savings rate: Bank Rate minus a spread."""
    return np.maximum(bank - spread, RATE_FLOOR)


def ltv_premium(draws: Mapping[str, np.ndarray], level: np.ndarray, ltv: np.ndarray) -> np.ndarray:
    """Return each loan's premium over the 75% LTV mortgage rate.

    A loan takes the premium of the lowest quoted band at or above its LTV.
    """
    bands = np.array(sorted(MORTGAGE_SERIES)) / 100.0
    band = np.minimum(np.searchsorted(bands, ltv), bands.size - 1)
    share = np.take_along_axis(draws["profile"], band[:, None], axis=1)[:, 0]
    return share * np.maximum(level, 0.0)


def _statistics(rates: np.ndarray) -> dict[str, np.ndarray]:
    return {
        "Spread": rates.std(axis=0),
        "Largest yearly jump": np.abs(np.diff(rates, axis=0)).max(axis=0),
        "Persistence": _persistence(rates),
    }


def _rolling(rates: np.ndarray, years: int) -> np.ndarray:
    total = np.concatenate([np.zeros((1, *rates.shape[1:])), np.cumsum(rates, axis=0)])
    return (total[years:] - total[:-years]) / years


def predictive_checks(observed: np.ndarray, simulated: np.ndarray) -> list[ValidationResult]:
    """Compare observed statistics with simulated histories of the same length."""
    stats = _statistics(simulated)
    results = []
    for name, value in _statistics(observed[:, None]).items():
        low, high = np.percentile(stats[name], [2.5, 97.5])
        value = float(value[0])
        detail = f"Observed {value:.4f}; 95% of simulated histories {low:.4f} to {high:.4f}."
        results.append(_check(name, low <= value <= high, detail, value))
    observed_p = float(_persistence(observed[:, None])[0])
    model_p = float(np.median(stats["Persistence"]))
    gap = abs(model_p - observed_p)
    detail = f"Model persistence {model_p:.2f}; history {observed_p:.2f}."
    results.append(_check("Persistence against history", gap <= 0.2, detail, gap, 0.2))
    return results


def _range(values: np.ndarray) -> tuple[float, float, float]:
    low, mid, high = np.percentile(values, [10, 50, 90])
    return float(low), float(mid), float(high)


def _monthly_averages(series: RateSeries, years: int, start_year: int) -> np.ndarray:
    """Return averages of a monthly series over rolling windows of `years`."""
    first = next(i for i, m in enumerate(series.months) if int(m[:4]) >= start_year)
    total = np.concatenate([[0.0], np.cumsum(series.rates[first:])])
    span = 12 * years
    return (total[span:] - total[:-span]) / span


def range_checks(
    paths: np.ndarray,
    history: RateSeries,
    long_record: RateSeries | None,
    observed: np.ndarray,
    histories: np.ndarray,
) -> list[ValidationResult]:
    """Compare simulated 1-, 5-, and 10-year average rates with history.

    At 1 and 5 years, the width of the `observed` yearly rates must lie inside the 95% range of
    widths from `histories`, simulated histories of the same length.
    """
    checks = []
    for years in (1, 5, 10):
        simulated = _range(paths[:years].mean(axis=0))
        recent = _range(_monthly_averages(history, years, START_YEAR))
        detail = f"p10 / p50 / p90: model {_span(simulated)}; history {_span(recent)}"
        record = None if long_record is None else _range(_monthly_averages(long_record, years, 0))
        detail += "." if record is None else f"; long record {_span(record)}."
        gap = abs(simulated[1] - recent[1])
        checks.append(_check(f"{years}-year median", gap <= 0.015, detail, gap, 0.015))
        width = simulated[2] - simulated[0]
        ratio = width / (recent[2] - recent[0])
        if years < 10:
            seen = float(_width(_rolling(observed, years)))
            low, high = np.percentile(_width(_rolling(histories, years)), [2.5, 97.5])
            text = (
                f"Observed width {seen:.2%}; 95% of simulated histories {low:.2%} to {high:.2%}. "
                f"The model's long-run width is {width:.2%}."
            )
            checks.append(_check(f"{years}-year width", low <= seen <= high, text, seen))
        elif record is None:
            text = f"No long record was supplied. {detail}"
            checks.append(ValidationResult("10-year width", "warn", text, width, None))
        else:
            ok = ratio >= 0.7 and width <= record[2] - record[0]
            status = "pass" if ok else "warn"
            checks.append(ValidationResult("10-year width", status, detail, width, None))
    return checks


def _inside(sample: np.ndarray, observed: float, level: float) -> bool:
    tail = 50.0 * (1.0 - level)
    low, high = np.percentile(sample, [tail, 100.0 - tail])
    return bool(low <= observed <= high)


def backtest(
    rates: np.ndarray,
    forecast: Callable[[int, int], np.ndarray],
    fixed: np.ndarray,
    seed: int,
) -> Backtest:
    """Score forecasts made at each year using only the years before it.

    `forecast(t, years)` returns paths shaped (years, paths) fitted on the first `t` years.
    """
    noise = _Noise(seed, "backtest")
    n_paths = fixed.shape[1]
    start = 10 if rates.size >= 20 else rates.size // 2
    scores: dict[str, dict[int, list[float]]] = {}
    coverage = {0.5: 0, 0.8: 0}
    ranks: list[float] = []
    decade = [0, 0]
    for t in range(start, rates.size):
        past = rates[:t]
        years = min(LONG_HORIZON, rates.size - t)
        shape = (years, n_paths)
        picks = (noise.uniform(shape) * past.size).astype(int)
        forecasts = {
            "model": forecast(t, years),
            "historical distribution": past[picks],
            "historical mean": past.mean() + past.std() * noise.standard_normal(shape),
            "random walk": past[-1]
            + np.cumsum(np.diff(past).std() * noise.standard_normal(shape), axis=0),
            "fixed assumptions": fixed[:years],
        }
        for horizon in HORIZONS:
            if horizon > years:
                continue
            observed = float(rates[t : t + horizon].mean())
            for name, paths in forecasts.items():
                sample = paths[:horizon].mean(axis=0)
                scores.setdefault(name, {}).setdefault(horizon, []).append(crps(sample, observed))
                if name == "model" and horizon == 1:
                    ranks.append(float(np.mean(sample < observed)))
                    for level in coverage:
                        coverage[level] += int(_inside(sample, observed, level))
        if years == LONG_HORIZON:
            decade[0] += int(
                _inside(forecasts["model"].mean(axis=0), rates[t : t + LONG_HORIZON].mean(), 0.8)
            )
            decade[1] += 1
    averaged = {
        name: float(np.mean([np.mean(v) for v in by.values()])) for name, by in scores.items()
    }
    return Backtest(averaged, coverage, len(ranks), tuple(ranks), (decade[0], decade[1]))


def backtest_checks(result: Backtest, accepted_spread: bool = False) -> list[ValidationResult]:
    """Turn a backtest into validation results.

    With `accepted_spread`, an uneven spread across the forecast is a warning for an accepted
    limit of the model.
    """
    name = "historical distribution"
    ratio = result.ratio(name)
    detail = f"Forecast score is {ratio:.2f} times that of the {name}."
    checks = [_check(f"Backtest against the {name}", ratio < 1.0, detail, ratio, 1.0)]
    for name in ("fixed assumptions", "random walk", "historical mean"):
        ratio = result.ratio(name)
        detail = f"Forecast score is {ratio:.2f} times that of the {name}. For comparison."
        status = "pass" if ratio < 1.0 else "warn"
        checks.append(ValidationResult(f"Backtest against the {name}", status, detail, ratio, None))
    n = result.forecasts
    for level, hits in result.coverage.items():
        low, high = _binomial_range(n, level)
        detail = f"{hits} of {n} outcomes inside; expected {low} to {high}."
        checks.append(_check(f"{level:.0%} interval coverage", low <= hits <= high, detail, hits))
    counts = np.histogram(result.positions, bins=PIT_BINS, range=(0.0, 1.0))[0]
    expected = n / PIT_BINS
    statistic = float(((counts - expected) ** 2 / expected).sum())
    detail = f"Outcomes per fifth of the forecast distribution: {', '.join(map(str, counts))}."
    name = "Spread across the forecast distribution"
    if accepted_spread and statistic > PIT_LIMIT:
        detail += f" {ACCEPTED_LIMIT} a mean-reverting model overshoots slightly in a long decline."
        checks.append(ValidationResult(name, "warn", detail, statistic, PIT_LIMIT))
    else:
        checks.append(_check(name, statistic <= PIT_LIMIT, detail, statistic, PIT_LIMIT))
    hits, windows = result.long_coverage
    detail = (
        f"{hits} of {windows} overlapping 10-year windows inside the 80% interval. Reported only."
    )
    checks.append(ValidationResult("10-year coverage", "warn", detail, float(hits), None))
    return checks


def fixed_paths(priors: MarketPriors, n_paths: int, seed: int) -> dict[str, np.ndarray]:
    """Return yearly rates from the engine's current fixed assumptions."""
    shape = (LONG_HORIZON, n_paths)
    z = _Noise(seed, "fixed").standard_normal(shape)
    u = np.clip(
        1.0 / (1.0 + np.exp(-priors.mortgage_rate_mapping_slope * z)),
        *priors.mortgage_rate_mapping_bounds,
    )
    lo, md, hi = priors.mortgage_rate_triangle
    base = np.where(
        u < (md - lo) / (hi - lo),
        lo + np.sqrt(u * (hi - lo) * (md - lo)),
        hi - np.sqrt((1.0 - u) * (hi - lo) * (hi - md)),
    )
    spread = ltv_rate_spread(np.array(REFERENCE_LTV / 100.0))
    savings = max(
        priors.cash_isa_rate_floor,
        priors.central_bank_rate_initial + priors.cash_isa_tracker_spread,
    )
    return {
        "bank_rate": np.full(shape, priors.central_bank_rate_initial),
        "mortgage_rate": np.clip(base + spread, *priors.mortgage_rate_bounds),
        "savings_rate": np.full(shape, savings),
    }


def prior_check(prior: Prior, model: str, seed: int, link: Link | None = None) -> ValidationResult:
    """Report the range of long-run means the prior allows before fitting."""
    empty = np.empty(0)
    draws = fit_rate(empty, prior, 4_000, seed, model, link, empty)
    low, high = np.percentile(draws["mean"], [2.5, 97.5])
    shock_low, shock_high = np.percentile(draws["shock_scale"], [2.5, 97.5])
    detail = (
        f"Before fitting, 95% of long-run means lie between {low:.2%} and {high:.2%}, and "
        f"95% of shock sizes between {shock_low:.2%} and {shock_high:.2%}."
    )
    return _check("Prior check", high - low < 0.15, detail, float(high - low), 0.15)


def _source(series: RateSeries | inflation.Series, months: tuple[str, ...]) -> DataSource:
    start, end = (CalendarMonth(*map(int, m.split("-"))) for m in (months[0], months[-1]))
    return DataSource(series.source, start, end, series.release_date, series.version, len(months))


def _evidence(observations: int, checks: list[ValidationResult]) -> str:
    """Label a fit's evidence. A failed check or an accepted limit caps it at moderate."""
    clean = all(c.status != "fail" and ACCEPTED_LIMIT not in c.detail for c in checks)
    if observations >= 30 and clean:
        return "strong"
    return "moderate" if observations >= 15 else "limited"


def _saved(
    driver: str,
    model: str,
    sources: tuple[DataSource, ...],
    draws: Draws,
    checks: list[ValidationResult],
    initial: dict[str, float],
    seed: int,
) -> SavedFit:
    observations = min(s.observations for s in sources)
    return SavedFit(
        driver=driver,
        model=model,
        data=sources,
        seed=seed,
        diagnostics=None,
        draws=draws,
        evidence_strength=_evidence(observations, checks),
        validation=tuple(checks),
        initial_state=initial,
    )


def _splice(long_record: RateSeries, recent: RateSeries) -> RateSeries:
    """Extend a long record with the recent series after the long record ends."""
    after = [i for i, m in enumerate(recent.months) if m > long_record.months[-1]]
    return replace(
        long_record,
        months=long_record.months + tuple(recent.months[i] for i in after),
        rates=np.concatenate([long_record.rates, recent.rates[after]]),
    )


def _clipping(latent: np.ndarray, reason: str) -> ValidationResult:
    share = float(np.mean(latent < RATE_FLOOR))
    detail = f"{share:.2%} of simulated years sit at the 0% floor. {reason}"
    status = "pass" if share < 0.01 else "warn"
    return ValidationResult("Share at the floor", status, detail, share, 0.01)


def _starting(name: str, start: float, latest: float, limit: float = 0.005) -> ValidationResult:
    gap = abs(start - latest)
    detail = f"Starts at {start:.2%}; latest release {latest:.2%}."
    return _check(f"Starting {name}", gap <= limit, detail, gap, limit)


def prefer_richer(
    simple: tuple[Backtest, list[ValidationResult]],
    richer: tuple[Backtest, list[ValidationResult]],
) -> bool:
    """Keep a richer model only when it clearly improves validation."""
    ratio = richer[0].scores["model"] / simple[0].scores["model"]
    fewer = _failures(richer[1]) < _failures(simple[1])
    same_or_fewer = _failures(richer[1]) <= _failures(simple[1])
    return (fewer and ratio <= 1.0) or (same_or_fewer and ratio <= 1.0 - RICHER_GAIN)


def ltv_profile(premiums: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Split LTV premiums shaped (years, bands) into a profile and a yearly level.

    The profile is each band's average premium. The level scales that profile each year.
    """
    profile = premiums.mean(axis=0)
    return profile, premiums @ profile / (profile @ profile)


@dataclass(frozen=True)
class _BankRate:
    """The fitted Bank Rate model and the forecasts that the spreads build on."""

    values: np.ndarray
    cpi: np.ndarray
    model: str
    seed: int
    forecasts: dict[int, np.ndarray]

    def paths(self, draws: Draws, cpi_draws: Draws, t: int, years: int, tag: str) -> np.ndarray:
        """Simulate Bank Rate after the first `t` years, before the floor."""
        noise = _Noise(self.seed + t, tag)
        shape = (years, draws["mean"].size)
        cpi = simulate(cpi_draws, self.cpi[t - 1], noise.standard_normal(shape))
        return simulate(draws, self.values[t - 1], noise.standard_normal(shape), cpi)

    def forecast(self, t: int, years: int) -> np.ndarray:
        """Forecast Bank Rate using only the first `t` years."""
        if t not in self.forecasts:
            seed = self.seed + t
            cpi_draws = inflation.fit_ar1(self.cpi[:t], inflation.CPI_PRIOR, BACKTEST_PATHS, seed)
            draws = _fit(
                self.values[:t], BANK_RATE_PRIOR, BACKTEST_PATHS, seed, self.model, self.cpi[:t]
            )
            self.forecasts[t] = bank_rate(self.paths(draws, cpi_draws, t, LONG_HORIZON, "forecast"))
        return self.forecasts[t][:years]


def _fit(
    values: np.ndarray, prior: Prior, n_draws: int, seed: int, model: str, driver: np.ndarray
) -> Draws:
    return fit_rate(values, prior, n_draws, seed, model, LINKS.get(model), driver)


@dataclass(frozen=True)
class _Spread:
    """A spread over Bank Rate and the interest rate it produces."""

    rate_name: str
    driver: str
    series: RateSeries
    sign: float
    prior: Prior
    seed: int
    combine: Callable[[np.ndarray, np.ndarray], np.ndarray]


def _evaluate_spread(
    part: _Spread,
    model: str,
    months: tuple[str, ...],
    bank: _BankRate,
    bank_draws: Draws,
    cpi_draws: Draws,
    steady_bank: np.ndarray,
    fixed: np.ndarray,
    record: RateSeries | None,
) -> tuple[Draws, Backtest, list[ValidationResult]]:
    """Fit one candidate spread model and validate the interest rate it produces."""
    level = part.series.at(months)
    first = int(np.argmax(np.isfinite(level)))
    if not np.all(np.isfinite(level[first:])):
        raise ValueError(f"{part.series.source} has a gap in its yearly values.")
    spread = part.sign * (level - bank.values)
    n_draws = bank_draws["mean"].size

    def forecast(t: int, years: int) -> np.ndarray:
        end = first + t
        seed = part.seed + end
        draws = _fit(spread[:end], part.prior, BACKTEST_PATHS, seed, model, bank.values[:end])
        future = bank.forecast(end, years)
        shocks = _Noise(seed, part.driver).standard_normal(future.shape)
        return part.combine(future, simulate(draws, spread[end - 1], shocks, future))

    result = backtest(level[first:], forecast, fixed, part.seed)
    draws = _fit(spread, part.prior, n_draws, part.seed, model, bank.values)
    noise = _Noise(part.seed, "validate")
    past = bank_rate(
        bank.paths(bank_draws, cpi_draws, first + 1, spread.size - first - 1, part.driver)
    )
    shocks = noise.standard_normal(past.shape)
    histories = np.vstack(
        [
            np.full(n_draws, level[first]),
            part.combine(past, simulate(draws, spread[first], shocks, past)),
        ]
    )
    steady = simulate(
        draws, float(draws["mean"].mean()), noise.standard_normal(steady_bank.shape), steady_bank
    )[-10:]
    recent = steady_bank[-10:]
    start = float(part.combine(bank.values[-1], spread[-1]))
    checks = [
        prior_check(part.prior, model, part.seed, LINKS.get(model)),
        _starting(part.rate_name.replace("_", " "), start, float(part.series.rates[-1])),
        *predictive_checks(level[first:], histories),
        *range_checks(part.combine(recent, steady), part.series, record, level[first:], histories),
        _clipping(recent + part.sign * steady, "Quoted rates do not fall below zero."),
        *backtest_checks(result, part.rate_name in ACCEPTED_SPREAD_LIMITS),
    ]
    return draws, result, checks


def fit_interest_rates(
    series: Mapping[str, RateSeries],
    cpi_series: inflation.Series,
    fixed_priors: MarketPriors,
    long_record: Mapping[str, RateSeries] | None = None,
    n_draws: int = 4_000,
    seed: int = 2026,
) -> tuple[dict[str, SavedFit], dict[str, Backtest]]:
    """Fit and validate Bank Rate, mortgage spreads, and the savings spread."""
    bank_series = series[BANK_RATE_SERIES]
    months = yearly_months(min(bank_series.months[-1], cpi_series.months[-1]))
    index = dict(zip(cpi_series.months, cpi_series.index, strict=True))
    cpi = np.array([index[m] / index[f"{int(m[:4]) - 1}{m[4:]}"] - 1.0 for m in months])
    values = bank_series.at(months)
    if not np.all(np.isfinite(values)):
        raise ValueError("Bank Rate is missing for some years since 1997.")
    fixed = fixed_paths(fixed_priors, BACKTEST_PATHS, seed)
    long_record = long_record or {}
    backtests: dict[str, Backtest] = {}

    def record(name: str, recent: RateSeries) -> RateSeries | None:
        found = long_record.get(LONG_RECORD_SERIES[name])
        return None if found is None else _splice(found, recent)

    bank = _BankRate(values, cpi, INFLATION_LINKED, seed, {})
    backtests["bank_rate"] = backtest(values, bank.forecast, fixed["bank_rate"], seed)
    if backtests["bank_rate"].ratio("historical distribution") >= 1.0:
        backtests["bank_rate_inflation_linked"] = backtests["bank_rate"]
        bank = replace(bank, model=AR1, forecasts={})
        backtests["bank_rate"] = backtest(values, bank.forecast, fixed["bank_rate"], seed)

    draws = _fit(values, BANK_RATE_PRIOR, n_draws, seed, bank.model, cpi)
    cpi_draws = inflation.fit_ar1(cpi, inflation.CPI_PRIOR, n_draws, seed)
    histories = np.vstack(
        [
            np.full(n_draws, values[0]),
            bank_rate(bank.paths(draws, cpi_draws, 1, values.size - 1, "history")),
        ]
    )
    noise = _Noise(seed, "steady")
    shape = (30, n_draws)
    steady_cpi = simulate(cpi_draws, CPI_TARGET, noise.standard_normal(shape))
    latent = simulate(draws, float(draws["mean"].mean()), noise.standard_normal(shape), steady_cpi)
    steady_bank = bank_rate(latent)
    checks = [
        prior_check(BANK_RATE_PRIOR, bank.model, seed, LINKS.get(bank.model)),
        _starting("Bank Rate", float(values[-1]), float(bank_series.rates[-1])),
        *predictive_checks(values, histories),
        *range_checks(
            steady_bank[-10:], bank_series, record("bank_rate", bank_series), values, histories
        ),
        _clipping(latent[-10:], "UK Bank Rate has never been negative and often sat near zero."),
        *backtest_checks(backtests["bank_rate"], "bank_rate" in ACCEPTED_SPREAD_LIMITS),
    ]
    fits = {
        "bank_rate": _saved(
            "bank_rate",
            bank.model,
            (_source(bank_series, months), _source(cpi_series, months)),
            draws,
            checks,
            {"bank_rate": float(values[-1]), "cpi": float(cpi[-1])},
            seed,
        )
    }

    parts = (
        _Spread(
            "mortgage_rate",
            "mortgage_spread",
            series[MORTGAGE_SERIES[REFERENCE_LTV]],
            1.0,
            MORTGAGE_SPREAD_PRIOR,
            seed + 1_000,
            mortgage_rate,
        ),
        _Spread(
            "savings_rate",
            "savings_spread",
            series[SAVINGS_SERIES],
            -1.0,
            SAVINGS_SPREAD_PRIOR,
            seed + 2_000,
            savings_rate,
        ),
    )
    for part in parts:
        context = (
            months,
            bank,
            draws,
            cpi_draws,
            steady_bank,
            fixed[part.rate_name],
            record(part.rate_name, part.series),
        )
        simple = _evaluate_spread(part, AR1, *context)
        richer = _evaluate_spread(part, BANK_RATE_LINKED, *context)
        backtests[f"{part.rate_name} {AR1}"] = simple[1]
        backtests[f"{part.rate_name} {BANK_RATE_LINKED}"] = richer[1]
        model, chosen = (
            (BANK_RATE_LINKED, richer) if prefer_richer(simple[1:], richer[1:]) else (AR1, simple)
        )
        if chosen[1].ratio("historical distribution") >= 1.0:
            model, chosen = INDEPENDENT, _evaluate_spread(part, INDEPENDENT, *context)
        spread_draws, result, checks = chosen
        backtests[part.rate_name] = result
        comparison = (
            f"Plain spread: score {simple[1].scores['model'] * 100:.3f} points, "
            f"{_failures(simple[2])} failed checks. Spread linked to Bank Rate: score "
            f"{richer[1].scores['model'] * 100:.3f} points, {_failures(richer[2])} failed checks. "
            f"Kept {model}."
        )
        checks = [*checks, ValidationResult("Model choice", "pass", comparison, None, None)]
        level = part.series.at(months)
        used = tuple(m for m, v in zip(months, level, strict=True) if np.isfinite(v))
        spread = float(part.sign * (level[-1] - values[-1]))
        fits[part.driver] = _saved(
            part.driver,
            model,
            (_source(part.series, used), _source(bank_series, used)),
            spread_draws,
            checks,
            {part.driver: spread, part.rate_name: float(part.combine(values[-1], spread))},
            part.seed,
        )

    fits["ltv_premium"] = _fit_ltv_premium(series, months, n_draws, seed + 3_000)
    return fits, backtests


def _fit_ltv_premium(
    series: Mapping[str, RateSeries], months: tuple[str, ...], n_draws: int, seed: int
) -> SavedFit:
    """Fit one level that scales the typical premium of each LTV band over 75% LTV."""
    bands = sorted(MORTGAGE_SERIES)
    quoted = [series[MORTGAGE_SERIES[ltv]] for ltv in bands]
    reference = series[MORTGAGE_SERIES[REFERENCE_LTV]]
    premiums = np.column_stack([q.at(months) - reference.at(months) for q in quoted])
    first = int(np.argmax(np.all(np.isfinite(premiums), axis=1)))
    premiums = premiums[first:]
    if not np.all(np.isfinite(premiums)):
        raise ValueError("LTV premiums have a gap after all bands start.")
    profile, level = ltv_profile(premiums)
    scale = float(profile[-1])
    values = level * scale
    draws = fit_rate(values, LTV_PREMIUM_PRIOR, n_draws, seed)
    draws["profile"] = np.tile(profile / scale, (n_draws, 1))
    shocks = _Noise(seed, "validate").standard_normal((values.size - 1, n_draws))
    histories = np.vstack([np.full(n_draws, values[0]), simulate(draws, values[0], shocks)])
    checks = [
        prior_check(LTV_PREMIUM_PRIOR, AR1, seed),
        *predictive_checks(values, histories),
        _clipping(histories, "A negative level would reverse the order of the LTV bands."),
    ]
    for ltv, other, share in zip(bands, quoted, profile / scale, strict=True):
        if ltv == REFERENCE_LTV:
            continue
        latest = float(other.rates[-1] - reference.rates[-1])
        start = float(share * values[-1])
        checks.append(_starting(f"{ltv}% LTV spread", start, latest, 0.0015))
    used = months[first:]
    return _saved(
        "ltv_premium",
        AR1,
        tuple(_source(q, used) for q in quoted),
        draws,
        checks,
        {"ltv_premium": float(values[-1])},
        seed,
    )


def main(argv: list[str] | None = None) -> None:
    """Fit the interest rate models and save them outside the repository."""
    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("output", type=Path, help="Folder outside the repository for the fits.")
    parser.add_argument("--long-record", type=Path, help="Folder with the long record since 1950.")
    args = parser.parse_args(argv)
    priors = load_market_priors(REPOSITORY_ROOT / "configs" / "example_market.yaml")
    record = load_rates(args.long_record) if args.long_record else None
    cpi = inflation.load_series()["D7BT"]
    fits, backtests = fit_interest_rates(load_rates(), cpi, priors, record)
    for name, result in backtests.items():
        print(name, {k: round(v * 100, 3) for k, v in result.scores.items()})
    for driver, fit in fits.items():
        write_fit(fit, args.output / f"{driver}.json")
        print(
            driver,
            fit.model,
            fit.evidence_strength,
            {k: round(float(v.mean()), 4) for k, v in fit.draws.items() if v.ndim == 1},
        )
        for check in fit.validation:
            print(f"  {check.status}: {check.name}. {check.detail}")


if __name__ == "__main__":
    main()
