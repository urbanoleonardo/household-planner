"""Investment models: equity returns, bond returns, and the USD/GBP exchange rate.

Equity returns are independent monthly log returns, bond returns follow a mean-reverting gilt
yield, and the exchange rate is a random walk with no trend. Saved draws are annual decimals.
See `docs/modeling/investment.md`.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import math
import re
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

import numpy as np
import yaml

from household_planner.calendar import CalendarMonth
from household_planner.config import MarketPriors, load_market_priors
from household_planner.config_io import REPOSITORY_ROOT
from household_planner.draws import DrawSource
from household_planner.fits import DataSource, SavedFit, ValidationResult, write_fit
from household_planner.inflation_model import (
    PIT_BINS,
    PIT_LIMIT,
    _binomial_range,
    _check,
    _span,
    crps,
    prefer_fat_tails,
)
from household_planner.macro import Macro

DATA_FOLDER = REPOSITORY_ROOT / "data" / "investment"
START_MONTH = "1990-01"
LONG_RECORD_START_YEAR = 1950
ANCHOR_INFLATION = 0.02
BOND_DURATION = 8.0
PRIOR_CORRELATION = 0.7
MAX_PERSISTENCE = 0.98
BACKTEST_START = 10
HORIZONS = (1, 5)
MEDIAN_TOLERANCE = 0.015
EQUITY_MEDIAN_TOLERANCE = {5: 0.03, 10: 0.015}
ACCEPTED_PREFIX = "Accepted limit:"
TAIL_LIMIT = "Normal shocks understate extreme months."
SPREAD_LIMIT = "Outcomes leaned above the forecast during a strong period for US stocks."
SPREAD_CHECK = "Spread across the forecast distribution"
ACCEPTED_SPREAD = {"us_large_cap"}
PROXY_INDICES = {"us_large_cap"}
WIDTH_BAND = (0.7, 1.4)
TAIL_GRID = (4.0, 5.0, 6.0, 8.0, 10.0, 15.0, 20.0, 30.0)
MONTHLY = math.sqrt(12.0)

EQUITY_NORMAL = "monthly_log_normal"
EQUITY_FAT = "monthly_log_student_t"
BOND_AR1 = "mean_reverting_yield"
BOND_WALK = "random_walk_yield"
FX_WALK = "random_walk_no_trend"
FX_FAT = "random_walk_no_trend_student_t"
CORRELATION = "normal_inverse_wishart"

Draws = dict[str, np.ndarray]


@dataclass(frozen=True)
class Prior:
    """Prior beliefs in annual decimals.

    Attributes:
        mean: Center of the long-run mean.
        mean_sd: Spread of the belief about the long-run mean.
        shock_sd: Typical yearly size of the shocks.
        shock_weight: Weight of the shock belief, in observations.
        persistence: Center of the share of a deviation carried into the next year.
        persistence_sd: Spread of the belief about persistence.
    """

    mean: float
    mean_sd: float
    shock_sd: float
    shock_weight: float
    persistence: float = 0.0
    persistence_sd: float = 0.0


EQUITY_PRIOR = Prior(mean=0.08, mean_sd=0.02, shock_sd=0.15, shock_weight=24.0)
BOND_PRIOR = Prior(
    mean=0.04, mean_sd=0.015, shock_sd=0.01, shock_weight=4.0, persistence=0.85, persistence_sd=0.1
)
FX_PRIOR = Prior(mean=0.0, mean_sd=0.0, shock_sd=0.09, shock_weight=24.0)


class Noise:
    """Random numbers for fitting and validation, taken from the shared draw source."""

    def __init__(self, seed: int, size: int) -> None:
        if size < 1:
            raise ValueError("At least one draw is needed.")
        self._source = DrawSource(seed, size)
        self._step = 0
        self.size = size

    def _next(self) -> DrawSource:
        self._source.set_month(self._step)
        self._step += 1
        return self._source

    def normal(self, count: int) -> np.ndarray:
        """Return standard normal values shaped (count, size)."""
        return np.array([self._next().normal("investment", 0.0, 1.0) for _ in range(count)])

    def uniform(self, count: int) -> np.ndarray:
        """Return uniform values in [0, 1) shaped (count, size)."""
        return np.array([self._next().random("investment") for _ in range(count)])

    def student_t(self, count: int, df: float) -> np.ndarray:
        """Return Student-t values scaled to unit variance, shaped (count, size)."""
        values = np.array([self._next().standard_t("investment", df) for _ in range(count)])
        return values / math.sqrt(df / (df - 2.0))

    def gamma(self, shape: float) -> np.ndarray:
        """Return gamma values with unit scale, using the Marsaglia and Tsang method."""
        d = shape - 1.0 / 3.0
        c = 1.0 / math.sqrt(9.0 * d)
        out = np.empty(self.size)
        todo = np.ones(self.size, dtype=bool)
        while todo.any():
            x, u = self.normal(1)[0], self.uniform(1)[0]
            v = (1.0 + c * x) ** 3
            safe = np.where(v > 0, v, 1.0)
            accept = (v > 0) & (np.log(u) < 0.5 * x**2 + d * (1.0 - safe + np.log(safe)))
            take = todo & accept
            out[take] = d * v[take]
            todo &= ~take
        return out

    def inverse_wishart(self, df: float, scale: np.ndarray) -> np.ndarray:
        """Return inverse-Wishart matrices shaped (size, k, k)."""
        k = scale.shape[0]
        lower = np.zeros((self.size, k, k))
        for i in range(k):
            lower[:, i, i] = np.sqrt(2.0 * self.gamma((df - i) / 2.0))
            for j in range(i):
                lower[:, i, j] = self.normal(1)[0]
        root = np.linalg.cholesky(np.linalg.inv(scale)) @ lower
        return np.linalg.inv(root @ root.transpose(0, 2, 1))


def _check_values(values: np.ndarray, ndim: int = 1) -> np.ndarray:
    values = np.asarray(values, dtype=float)
    if values.ndim != ndim or values.shape[0] < 3 or not np.all(np.isfinite(values)):
        raise ValueError("Investment data must be at least three finite values.")
    return values


def _inverse_gamma(
    variance: float, weight: float, total: float, count: int, noise: Noise
) -> np.ndarray:
    shape = 1.0 + weight / 2.0
    rate = variance * (shape - 1.0) + total / 2.0
    return rate / noise.gamma(shape + count / 2.0)


def fit_equity(returns: np.ndarray, prior: Prior, n_draws: int, seed: int) -> Draws:
    """Fit correlated monthly log returns shaped (months, indices) in closed form.

    Returns `mean` and `shock_scale` shaped (draws, indices) and `correlation` shaped
    (draws, indices, indices). An empty sample returns draws from the prior.
    """
    returns = np.asarray(returns, dtype=float)
    if returns.shape[0]:
        returns = _check_values(returns, 2)
    n, k = returns.shape
    variance = prior.shock_sd**2 / 12.0
    mean0 = np.full(k, prior.mean / 12.0)
    kappa0 = variance / (prior.mean_sd / 12.0) ** 2
    df0 = k + 1.0 + prior.shock_weight
    shape0 = np.full((k, k), PRIOR_CORRELATION)
    np.fill_diagonal(shape0, 1.0)
    scale = shape0 * variance * (df0 - k - 1.0)
    kappa = kappa0 + n
    center = mean0
    if n:
        observed = returns.mean(axis=0)
        gap = observed - mean0
        center = (kappa0 * mean0 + n * observed) / kappa
        deviations = returns - observed
        scale = scale + deviations.T @ deviations + kappa0 * n / kappa * np.outer(gap, gap)
    noise = Noise(seed, n_draws)
    covariance = noise.inverse_wishart(df0 + n, scale)
    z = noise.normal(k).T[:, :, None]
    mean = center + (np.linalg.cholesky(covariance / kappa) @ z)[:, :, 0]
    sd = np.sqrt(np.diagonal(covariance, axis1=1, axis2=2))
    return {
        "mean": 12.0 * mean,
        "shock_scale": MONTHLY * sd,
        "correlation": covariance / (sd[:, :, None] * sd[:, None, :]),
    }


def fit_exchange_rate(changes: np.ndarray, prior: Prior, n_draws: int, seed: int) -> Draws:
    """Fit the volatility of monthly log exchange-rate changes with no trend."""
    changes = np.asarray(changes, dtype=float)
    if changes.size:
        changes = _check_values(changes)
    noise = Noise(seed, n_draws)
    variance = _inverse_gamma(
        prior.shock_sd**2 / 12.0,
        prior.shock_weight,
        float(changes @ changes),
        changes.size,
        noise,
    )
    return {"mean": np.zeros(n_draws), "shock_scale": MONTHLY * np.sqrt(variance)}


def fit_yield(yields: np.ndarray, prior: Prior, n_draws: int, seed: int) -> Draws:
    """Fit a mean-reverting yearly yield in closed form."""
    yields = np.asarray(yields, dtype=float)
    if yields.size:
        yields = _check_values(yields)
    centered = yields - prior.mean
    design = np.column_stack([np.ones(max(yields.size - 1, 0)), centered[:-1]])
    target = centered[1:]
    variance = prior.shock_sd**2
    mean0 = np.array([0.0, prior.persistence])
    sd0 = np.array([prior.mean_sd * (1.0 - prior.persistence), prior.persistence_sd])
    precision0 = np.diag(variance / sd0**2)
    precision = precision0 + design.T @ design
    covariance = np.linalg.inv(precision)
    center = covariance @ (precision0 @ mean0 + design.T @ target)
    total = target @ target + mean0 @ precision0 @ mean0 - center @ precision @ center
    noise = Noise(seed, n_draws)
    root = np.linalg.cholesky(covariance)
    kept: list[np.ndarray] = []
    count = 0
    while count < n_draws:
        variances = _inverse_gamma(variance, prior.shock_weight, float(total), target.size, noise)
        scale = np.sqrt(variances)
        coef = center + (noise.normal(2).T @ root.T) * scale[:, None]
        ok = (coef[:, 1] >= 0.0) & (coef[:, 1] <= MAX_PERSISTENCE)
        if not ok.any():
            raise ValueError("No stationary mean-reverting yield fits these values.")
        kept.append(np.column_stack([coef[ok], scale[ok]]))
        count += int(ok.sum())
    offset, persistence, scale = np.concatenate(kept)[:n_draws].T
    return {
        "mean": prior.mean + offset / (1.0 - persistence),
        "persistence": persistence,
        "shock_scale": scale,
    }


def fit_yield_walk(yields: np.ndarray, prior: Prior, n_draws: int, seed: int) -> Draws:
    """Fit a yield that moves as a random walk with no trend."""
    changes = np.diff(_check_values(yields))
    variance = _inverse_gamma(
        prior.shock_sd**2,
        prior.shock_weight,
        float(changes @ changes),
        changes.size,
        Noise(seed, n_draws),
    )
    return {
        "mean": np.full(n_draws, float(yields[-1])),
        "persistence": np.ones(n_draws),
        "shock_scale": np.sqrt(variance),
    }


def log_returns(draws: Mapping[str, np.ndarray], shocks: np.ndarray) -> np.ndarray:
    """Turn standard shocks shaped (months, paths) into monthly log returns.

    `shocks_for` supplies shocks with the fit's tails.
    """
    return draws["mean"] / 12.0 + draws["shock_scale"] / MONTHLY * shocks


def correlated_shocks(correlation: np.ndarray, shocks: np.ndarray) -> np.ndarray:
    """Correlate independent shocks shaped (months, paths, indices)."""
    root = np.linalg.cholesky(correlation)
    return np.einsum("pij,mpj->mpi", root, shocks)


def yield_paths(draws: Mapping[str, np.ndarray], start: Any, shocks: np.ndarray) -> np.ndarray:
    """Simulate monthly yields shaped (months, paths) from yearly parameters."""
    persistence = draws["persistence"]
    monthly = persistence ** (1.0 / 12.0)
    spread = np.where(
        persistence < 1.0,
        (1.0 - persistence**2) / np.maximum(1.0 - monthly**2, 1e-12),
        12.0,
    )
    scale = draws["shock_scale"] / np.sqrt(spread)
    mean = draws["mean"]
    current = np.broadcast_to(np.asarray(start, dtype=float), mean.shape)
    paths = np.empty(shocks.shape)
    for month, shock in enumerate(shocks):
        current = mean + monthly * (current - mean) + scale * shock
        paths[month] = current
    return paths


def bond_return(start_yield: Any, end_yield: Any, duration: Any = BOND_DURATION) -> np.ndarray:
    """Return one month's bond return: a month of yield less duration times the yield change."""
    return start_yield / 12.0 - duration * (end_yield - start_yield)


def bond_returns(start: Any, yields: np.ndarray, duration: Any = BOND_DURATION) -> np.ndarray:
    """Return monthly bond returns along monthly yield paths."""
    before = np.concatenate([np.broadcast_to(start, yields.shape[1:])[None], yields[:-1]])
    return bond_return(before, yields, duration)


def exchange_rate_paths(
    draws: Mapping[str, np.ndarray], start: float, shocks: np.ndarray
) -> np.ndarray:
    """Simulate monthly exchange rates from a starting rate."""
    return start * np.exp(np.cumsum(log_returns(draws, shocks), axis=0))


def to_home_currency(foreign_return: Any, rate_change: Any) -> np.ndarray:
    """Convert a foreign return into the home currency with the change in the exchange rate."""
    return (1.0 + foreign_return) * (1.0 + rate_change) - 1.0


def after_fee(monthly_return: Any, annual_fee: float) -> np.ndarray:
    """Subtract one month of an annual fund fee from a monthly return."""
    if not 0.0 <= annual_fee < 1.0:
        raise ValueError("The annual fee must be at least 0 and below 1.")
    return (1.0 + monthly_return) * (1.0 - annual_fee) ** (1.0 / 12.0) - 1.0


def annualized(logs: np.ndarray) -> np.ndarray:
    """Return the annualized compound return of monthly log returns along the first axis."""
    return np.expm1(12.0 * logs.mean(axis=0))


def _rolling(logs: np.ndarray, years: int) -> np.ndarray:
    span = 12 * years
    total = np.concatenate([np.zeros((1, *logs.shape[1:])), np.cumsum(logs, axis=0)])
    return np.expm1((total[span:] - total[:-span]) / years)


def _warn(
    name: str, ok: bool, detail: str, value: float, threshold: float | None = None
) -> ValidationResult:
    return ValidationResult(name, "pass" if ok else "warn", detail, float(value), threshold)


def _info(name: str, detail: str, value: float) -> ValidationResult:
    return ValidationResult(name, "pass", f"{detail} For information only.", float(value), None)


def _accepted(check: ValidationResult, limit: str) -> ValidationResult:
    detail = f"{check.detail} {ACCEPTED_PREFIX} {limit}"
    return replace(check, status="warn", detail=detail)


def accept_limits(checks: list[ValidationResult], model: str, name: str) -> list[ValidationResult]:
    """Turn the failures accepted for this model into warnings that state the limit."""
    limits = {"Largest monthly move": TAIL_LIMIT, "Fat tails": TAIL_LIMIT}
    if name in ACCEPTED_SPREAD:
        limits[SPREAD_CHECK] = SPREAD_LIMIT
    normal = model not in (EQUITY_FAT, FX_FAT)
    return [
        _accepted(check, limits[check.name])
        if check.name in limits
        and (check.status == "fail" or (normal and check.name == "Fat tails"))
        else check
        for check in checks
    ]


def _autocorrelation(logs: np.ndarray) -> np.ndarray:
    z = logs - logs.mean(axis=0)
    return (z[:-1] * z[1:]).sum(axis=0) / (z * z).sum(axis=0)


def _kurtosis(logs: np.ndarray) -> np.ndarray:
    z = logs - logs.mean(axis=0)
    return (z**4).mean(axis=0) / (z**2).mean(axis=0) ** 2


def history_statistics(logs: np.ndarray) -> dict[str, np.ndarray]:
    """Summarize monthly log-return histories shaped (months, paths)."""
    return {
        "Spread": MONTHLY * logs.std(axis=0),
        "Largest monthly move": np.abs(logs).max(axis=0),
        "Persistence": _autocorrelation(logs),
    }


def predictive_checks(observed: np.ndarray, simulated: np.ndarray) -> list[ValidationResult]:
    """Check observed statistics against simulated histories of the same length."""
    stats = history_statistics(simulated)
    results = []
    for name, value in history_statistics(observed[:, None]).items():
        low, high = np.percentile(stats[name], [2.5, 97.5])
        detail = f"Observed {value[0]:.4f}; 95% of simulated histories {low:.4f} to {high:.4f}."
        results.append(_check(name, low <= value[0] <= high, detail, value[0]))
    auto = float(np.mean(stats["Persistence"]))
    detail = f"Simulated monthly autocorrelation {auto:.4f}."
    results.append(_check("Monthly autocorrelation", -0.1 <= auto <= 0.1, detail, auto, 0.1))
    kurtosis = float(np.mean(_kurtosis(simulated)))
    history = float(_kurtosis(observed))
    detail = f"Simulated monthly kurtosis {kurtosis:.2f}; observed {history:.2f}."
    results.append(_check("Fat tails", kurtosis > 3.0, detail, kurtosis, 3.0))
    return results


def _range(values: np.ndarray) -> tuple[float, float, float]:
    low, mid, high = np.percentile(values, [10, 50, 90])
    return float(low), float(mid), float(high)


def _width_ratio(model: tuple[float, ...], history: tuple[float, ...]) -> float:
    return (model[2] - model[0]) / (history[2] - history[0])


def range_checks(
    observed: np.ndarray,
    simulated: np.ndarray,
    long_record: Mapping[int, np.ndarray],
    deflator: float = 0.0,
    equity: bool = False,
) -> list[ValidationResult]:
    """Compare simulated 1-, 5-, and 10-year ranges with history and the long record.

    `long_record` holds annualized returns by horizon, and `deflator` is removed from the
    simulated returns before comparing with it. Equity medians are judged against the long
    record at 5 and 10 years.
    """
    results = []
    for years in (1, 5, 10):
        model = _range(annualized(simulated[: 12 * years]))
        recent = _range(_rolling(observed, years))
        record = _range(long_record[years])
        adjusted = tuple((1.0 + v) / (1.0 + deflator) - 1.0 for v in model)
        detail = (
            f"p10 / p50 / p90: model {_span(model)}; since 1990 {_span(recent)}; "
            f"long record {_span(record)} against model {_span(adjusted)}"
            f"{' after 2% inflation' if deflator else ''}."
        )
        gap, ratio = abs(model[1] - recent[1]), _width_ratio(model, recent)
        record_gap = abs(adjusted[1] - record[1])
        if equity:
            limit = EQUITY_MEDIAN_TOLERANCE.get(years)
            name = f"{years}-year median"
            if limit is None:
                results.append(_info(name, detail, record_gap))
            else:
                results.append(_check(name, record_gap <= limit, detail, record_gap, limit))
            results.append(_info(f"{name} since 1990", detail, gap))
        elif years == 10:
            results.append(
                _warn(
                    "10-year median",
                    record_gap <= MEDIAN_TOLERANCE,
                    detail,
                    record_gap,
                    MEDIAN_TOLERANCE,
                )
            )
        else:
            results.append(
                _check(
                    f"{years}-year median", gap <= MEDIAN_TOLERANCE, detail, gap, MEDIAN_TOLERANCE
                )
            )
        if years == 10:
            ratio = _width_ratio(adjusted, record)
            results.append(
                _warn("10-year width", WIDTH_BAND[0] <= ratio <= WIDTH_BAND[1], detail, ratio)
            )
        else:
            ok = WIDTH_BAND[0] <= ratio <= WIDTH_BAND[1]
            results.append(_check(f"{years}-year width", ok, detail, ratio))
    return results


def prior_check(prior_draws: Mapping[str, np.ndarray], seed: int) -> ValidationResult:
    """Report the ranges a prior implies before fitting and check they are plausible."""
    low, high = np.percentile(prior_draws["mean"], [2.5, 97.5])
    s_low, s_high = np.percentile(prior_draws["shock_scale"], [2.5, 97.5])
    noise = Noise(seed, prior_draws["mean"].size)
    if "persistence" in prior_draws:
        paths = yield_paths(prior_draws, prior_draws["mean"], noise.normal(12))
        year = _range(paths[-1])
        what = "yield after one year"
        ok = -0.05 <= year[1] <= 0.15 and s_high < 0.1
    else:
        year = _range(annualized(log_returns(prior_draws, noise.normal(12))))
        what = "one-year return"
        ok = -0.2 <= year[1] <= 0.3 and s_high < 1.0
    detail = (
        f"Prior 95% ranges: mean {low:.2%} to {high:.2%}, shock {s_low:.2%} to {s_high:.2%}. "
        f"Prior {what} p10 / p50 / p90 {_span(year)}."
    )
    return _check("Prior check", ok, detail, year[1])


@dataclass(frozen=True)
class Backtest:
    """Average forecast scores and outcome ranks of a rolling backtest."""

    scores: dict[str, float]
    ranks: np.ndarray
    long_coverage: tuple[int, int]

    def ratio(self, benchmark: str) -> float:
        """Return the model's score relative to a benchmark. Below 1 is better."""
        return self.scores["model"] / self.scores[benchmark]


Forecaster = Callable[[int, Noise], np.ndarray]


def backtest(
    observed: np.ndarray,
    forecaster: Forecaster,
    fixed: np.ndarray,
    seed: int,
    n_paths: int = 2_000,
) -> Backtest:
    """Score forecasts made once a year from only the months before them."""
    noise = Noise(seed, n_paths)
    scores: dict[str, dict[int, list[float]]] = {}
    ranks: list[float] = []
    long_hits = long_total = 0
    first = observed.size % 12 + 12 * BACKTEST_START
    if first + 12 * max(HORIZONS) > observed.size:
        raise ValueError(
            f"A backtest needs at least {BACKTEST_START + max(HORIZONS)} years of monthly data."
        )
    for t in range(first, observed.size - 11, 12):
        past = observed[:t]
        picks = (noise.uniform(60) * t).astype(int)
        forecasts = {
            "model": forecaster(t, noise),
            "historical distribution": past[picks],
            "historical mean": past.mean() + past.std() * noise.normal(60),
            "fixed assumptions": fixed[:60],
        }
        for horizon in HORIZONS:
            span = 12 * horizon
            if t + span > observed.size:
                continue
            actual = float(annualized(observed[t : t + span]))
            for name, paths in forecasts.items():
                sample = annualized(paths[:span])
                scores.setdefault(name, {}).setdefault(horizon, []).append(crps(sample, actual))
                if name == "model" and horizon == 1:
                    ranks.append(float(np.mean(sample < actual)))
        if t + 120 <= observed.size:
            low, high = np.percentile(annualized(forecasts["model"][:120]), [10, 90])
            long_hits += int(low <= annualized(observed[t : t + 120]) <= high)
            long_total += 1
    averaged = {
        name: float(np.mean([np.mean(v) for v in by.values()])) for name, by in scores.items()
    }
    return Backtest(averaged, np.array(ranks), (long_hits, long_total))


def backtest_checks(result: Backtest) -> list[ValidationResult]:
    """Turn a backtest into validation results."""
    ratio = result.ratio("historical distribution")
    detail = f"Forecast score is {ratio:.3f} times that of the historical distribution."
    checks = [
        _check("Backtest against the historical distribution", ratio < 1.0, detail, ratio, 1.0)
    ]
    ratio = result.ratio("fixed assumptions")
    detail = f"Forecast score is {ratio:.3f} times that of the fixed assumptions."
    checks.append(_info("Backtest against the fixed assumptions", detail, ratio))
    ratio = result.ratio("historical mean")
    detail = f"Forecast score is {ratio:.3f} times that of the historical mean. For comparison."
    checks.append(_warn("Backtest against the historical mean", ratio <= 1.05, detail, ratio))
    n = result.ranks.size
    for level in (0.5, 0.8):
        tail = (1.0 - level) / 2.0
        hits = int(np.sum((result.ranks >= tail) & (result.ranks <= 1.0 - tail)))
        low, high = _binomial_range(n, level)
        detail = f"{hits} of {n} outcomes inside; expected {low} to {high}."
        checks.append(_check(f"{level:.0%} interval coverage", low <= hits <= high, detail, hits))
    counts = np.histogram(result.ranks, bins=PIT_BINS, range=(0.0, 1.0))[0]
    statistic = float(((counts - n / PIT_BINS) ** 2 / (n / PIT_BINS)).sum())
    detail = f"Outcomes per fifth of the forecast distribution: {', '.join(map(str, counts))}."
    checks.append(
        _check(
            SPREAD_CHECK,
            statistic <= PIT_LIMIT,
            detail,
            statistic,
            PIT_LIMIT,
        )
    )
    hits, windows = result.long_coverage
    detail = (
        f"{hits} of {windows} overlapping 10-year windows inside the 80% interval. Reported only."
    )
    checks.append(ValidationResult("10-year coverage", "warn", detail, float(hits), None))
    return checks


def tail_df(logs: np.ndarray) -> float:
    """Return the Student-t degrees of freedom that best fit standardized log returns."""
    z = (logs - logs.mean()) / logs.std()

    def likelihood(df: float) -> float:
        scale = math.sqrt((df - 2.0) / df)
        constant = math.lgamma((df + 1) / 2) - math.lgamma(df / 2) - 0.5 * math.log(df * math.pi)
        x = z / scale
        return float(np.sum(constant - math.log(scale) - (df + 1) / 2 * np.log1p(x**2 / df)))

    return max(TAIL_GRID, key=likelihood)


def shocks_for(draws: Mapping[str, np.ndarray], noise: Noise, months: int) -> np.ndarray:
    """Return standard shocks for a fit, with fat tails when the fit has them."""
    if "tail_df" in draws:
        return noise.student_t(months, float(draws["tail_df"][0]))
    return noise.normal(months)


def fixed_assumption_logs(
    priors: MarketPriors, kind: str, months: int, n_paths: int, seed: int
) -> np.ndarray:
    """Return monthly log returns from the engine's current fixed assumptions."""
    if kind not in ("equity", "bond", "exchange_rate"):
        raise ValueError(f"Unknown fixed assumption {kind!r}.")
    if kind == "exchange_rate":
        return np.zeros((months, n_paths))
    source = DrawSource(seed, n_paths)
    macro = Macro(priors, source, n_paths)
    draw = macro.isa_return if kind == "equity" else macro.pension_return
    out = np.empty((months, n_paths))
    for month in range(months):
        source.set_month(month)
        out[month] = np.log1p(np.maximum(draw(), -0.99))
    return out


@dataclass(frozen=True)
class Series:
    """A monthly series and its provenance."""

    months: tuple[str, ...]
    values: np.ndarray
    source: str
    release_date: date
    version: str

    def __post_init__(self) -> None:
        index = np.array([int(m[:4]) * 12 + int(m[5:]) for m in self.months])
        if index.size == 0 or index.size != len(self.values) or np.any(np.diff(index) != 1):
            raise ValueError(f"{self.source} must have one value for each consecutive month.")

    def since(self, month: str) -> Series:
        """Return the part of the series from `month` on."""
        i = next((i for i, m in enumerate(self.months) if m >= month), None)
        if i is None:
            raise ValueError(f"{self.source} ends before {month}.")
        return Series(
            self.months[i:], self.values[i:], self.source, self.release_date, self.version
        )

    def data_source(self) -> DataSource:
        """Return the provenance recorded in a saved fit."""
        start, end = (_month(m) for m in (self.months[0], self.months[-1]))
        return DataSource(
            self.source, start, end, self.release_date, self.version, len(self.months)
        )


def _month(text: str) -> CalendarMonth:
    year, month = text.split("-")
    return CalendarMonth(int(year), int(month))


@dataclass(frozen=True)
class LongRecord:
    """Annual returns by country, shaped (years, countries), with NaN where missing."""

    years: np.ndarray
    equity: np.ndarray
    bond: np.ndarray
    inflation: np.ndarray
    exchange: np.ndarray
    source: DataSource

    def logs(self, kind: str, real: bool) -> np.ndarray:
        """Return annual log returns, optionally after inflation."""
        logs = np.log1p(getattr(self, kind))
        return logs - np.log1p(self.inflation) if real else logs

    def windows(self, kind: str, real: bool) -> dict[int, np.ndarray]:
        """Return annualized returns over every complete window since 1950."""
        logs = self.logs(kind, real)[self.years >= LONG_RECORD_START_YEAR]
        out = {}
        for years in (1, 5, 10):
            view = np.lib.stride_tricks.sliding_window_view(logs, years, axis=0)
            values = np.expm1(view.mean(axis=-1)).ravel()
            out[years] = values[np.isfinite(values)]
        return out

    def anchor(self) -> float:
        """Return the long-run equity log return before 1990, restated at 2% inflation."""
        before = (self.years >= LONG_RECORD_START_YEAR) & (self.years < int(START_MONTH[:4]))
        real = self.logs("equity", True)[before]
        real = real[:, np.isfinite(real).any(axis=0)]
        return float(np.nanmean(real, axis=0).mean() + math.log1p(ANCHOR_INFLATION))


def _metadata(folder: Path = DATA_FOLDER) -> dict[str, Any]:
    return yaml.safe_load((folder / "metadata.yaml").read_text(encoding="utf-8"))


def load_gilt_yield(folder: Path = DATA_FOLDER) -> Series:
    """Load the stored month-end 10-year gilt yield as an annual decimal."""
    entry = _metadata(folder)["series"]["IUDMNZC"]
    with (folder / entry["file"]).open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    return Series(
        tuple(row["month"] for row in rows),
        np.array([float(row["yield"]) / 100.0 for row in rows]),
        f"{entry['source']['publisher']} IUDMNZC",
        date.fromisoformat(entry["release_date"]),
        entry["version"],
    )


def download(folder: Path) -> None:
    """Download the series that cannot be stored in the repository into `folder`."""
    folder = folder.expanduser()
    if folder.resolve().is_relative_to(REPOSITORY_ROOT):
        raise ValueError(f"{folder}: downloaded data must stay outside the repository.")
    folder.mkdir(parents=True, exist_ok=True)
    for entry in _metadata()["local"].values():
        request = Request(entry["url"], headers={"User-Agent": "Mozilla/5.0"})
        with urlopen(request, timeout=120) as response:
            (folder / entry["file"]).write_bytes(response.read())


def _version(name: str, path: Path) -> str:
    return f"{name}-{hashlib.sha256(path.read_bytes()).hexdigest()[:12]}"


def load_french(path: Path, columns: list[str], source: str) -> Series:
    """Load the first monthly table of a Kenneth French zip file as decimal returns."""
    with zipfile.ZipFile(path) as archive:
        info = archive.infolist()[0]
        text = archive.read(info).decode("latin-1")
    header: list[str] | None = None
    months, values = [], []
    for line in text.splitlines():
        cells = [cell.strip() for cell in line.split(",")]
        if header is None:
            if len(cells) > 1 and not cells[0]:
                header = cells
            continue
        if not re.fullmatch(r"\d{6}", cells[0]):
            if months:
                break
            continue
        parts = [float(cells[header.index(column)]) for column in columns]
        if min(parts) <= -99.99:
            raise ValueError(f"{path.name}: missing return in {cells[0]}.")
        months.append(f"{cells[0][:4]}-{cells[0][4:]}")
        values.append(sum(parts) / 100.0)
    if not months:
        raise ValueError(f"{path.name}: no monthly returns found.")
    release = date(*info.date_time[:3])
    return Series(tuple(months), np.array(values), source, release, _version(path.stem, path))


def load_exchange_rate(path: Path, source: str) -> Series:
    """Load month-end GBP per USD from the daily Bank of England XUDLUSS series."""
    rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8"))))[1:]
    daily = sorted((datetime.strptime(day, "%d %b %Y").date(), float(v)) for day, v in rows)
    if any(value <= 0 for _, value in daily):
        raise ValueError(f"{path.name}: exchange rates must be above 0.")
    month_end = {day.strftime("%Y-%m"): 1.0 / value for day, value in daily}
    if len(month_end) < 2:
        raise ValueError(f"{path.name}: no complete month of exchange rates.")
    latest = daily[-1][0]
    month_end.popitem()
    return Series(
        tuple(month_end),
        np.array(list(month_end.values())),
        source,
        latest,
        _version("XUDLUSS", path),
    )


def _xlsx_rows(path: Path) -> tuple[list[dict[str, str]], date]:
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with zipfile.ZipFile(path) as archive:
        strings = [
            "".join(t.text or "" for t in item.iter(f"{ns}t"))
            for item in ET.fromstring(archive.read("xl/sharedStrings.xml")).iter(f"{ns}si")
        ]
        core = archive.read("docProps/core.xml").decode("utf-8")
        sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    rows = []
    for row in sheet.iter(f"{ns}row"):
        cells = {}
        for cell in row.iter(f"{ns}c"):
            value = cell.find(f"{ns}v")
            if value is not None and value.text is not None:
                column = re.sub(r"\d", "", cell.get("r", ""))
                cells[column] = strings[int(value.text)] if cell.get("t") == "s" else value.text
        rows.append(cells)
    header = rows[0]
    modified = re.search(r"modified[^>]*>(\d{4}-\d{2}-\d{2})", core)
    if modified is None:
        raise ValueError(f"{path.name}: no modification date.")
    records = [{header[c]: v for c, v in row.items() if c in header} for row in rows[1:]]
    return records, date.fromisoformat(modified.group(1))


def load_long_record(path: Path, source: str) -> LongRecord:
    """Load annual equity, bond, inflation, and exchange-rate returns from Macrohistory."""
    records, release = _xlsx_rows(path)
    needed = {"year", "iso", "eq_tr", "bond_tr", "cpi", "xrusd"}
    missing = needed - {key for record in records for key in record}
    if missing:
        raise ValueError(f"{path.name}: missing columns {', '.join(sorted(missing))}.")
    countries = sorted({r["iso"] for r in records})
    years = np.arange(LONG_RECORD_START_YEAR - 1, max(int(r["year"]) for r in records) + 1)
    names = ("eq_tr", "bond_tr", "cpi", "xrusd")
    table = {name: np.full((years.size, len(countries)), np.nan) for name in names}
    for record in records:
        i = int(record["year"]) - years[0]
        if i < 0:
            continue
        j = countries.index(record["iso"])
        for name in names:
            if record.get(name):
                table[name][i, j] = float(record[name])
    cpi, rate = table["cpi"], table["xrusd"]
    exchange = rate[:-1] / rate[1:] - 1.0
    exchange[:, countries.index("USA")] = np.nan
    years = years[1:]
    provenance = DataSource(
        source,
        CalendarMonth(int(years[0]), 1),
        CalendarMonth(int(years[-1]), 12),
        release,
        _version(path.stem, path),
        int(np.isfinite(table["eq_tr"][1:]).sum()),
    )
    return LongRecord(
        years,
        table["eq_tr"][1:],
        table["bond_tr"][1:],
        cpi[1:] / cpi[:-1] - 1.0,
        exchange,
        provenance,
    )


def write_provenance(folder: Path, sources: Mapping[str, DataSource]) -> Path:
    """Record the provenance of the locally downloaded series in `folder`."""
    path = folder / "provenance.yaml"
    previous = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    local = _metadata()["local"]
    entries = {}
    for name, source in sources.items():
        old = previous.get("series", {}).get(name, {})
        retrieved = date.fromtimestamp((folder / local[name]["file"]).stat().st_mtime).isoformat()
        if old.get("version") == source.version:
            retrieved = old.get("retrieval_date", previous.get("retrieval_date", retrieved))
        entries[name] = {
            "source": source.source,
            "period": f"{source.start} to {source.end}",
            "release_date": source.release_date.isoformat(),
            "retrieval_date": str(retrieved),
            "version": source.version,
            "licence": local[name]["licence"],
        }
    path.write_text(yaml.safe_dump({"series": entries}, sort_keys=False), encoding="utf-8")
    return path


def _levels(series: Series) -> tuple[Series, np.ndarray]:
    """Return the series from the start month and its levels, led by the level before."""
    part = series.since(START_MONTH)
    first = len(series.values) - len(part.values)
    if first == 0:
        raise ValueError(f"{series.source} must start before {START_MONTH}.")
    return part, series.values[first - 1 :]


def _evidence(checks: list[ValidationResult], months: int, proxy: bool = False) -> str:
    if months < 15 * 12:
        return "limited"
    failed = any(check.status == "fail" or ACCEPTED_PREFIX in check.detail for check in checks)
    return "strong" if months >= 30 * 12 and not failed and not proxy else "moderate"


def _saved(
    driver: str,
    model: str,
    sources: tuple[DataSource, ...],
    draws: Draws,
    checks: list[ValidationResult],
    state: Mapping[str, float],
    seed: int,
    proxy: bool = False,
) -> SavedFit:
    return SavedFit(
        driver=driver,
        model=model,
        data=sources,
        seed=seed,
        diagnostics=None,
        draws=draws,
        evidence_strength=_evidence(checks, sources[0].observations, proxy),
        validation=tuple(checks),
        initial_state=state,
    )


def _column(draws: Draws, i: int) -> Draws:
    return {"mean": draws["mean"][:, i], "shock_scale": draws["shock_scale"][:, i]}


def _with_tails(draws: Draws, logs: np.ndarray) -> Draws:
    return draws | {"tail_df": np.full(draws["mean"].size, tail_df(logs))}


def _evaluate_returns(
    logs: np.ndarray,
    draws: Draws,
    fitter: Callable[[np.ndarray, int], Draws],
    record: Mapping[int, np.ndarray],
    deflator: float,
    fixed: np.ndarray,
    seed: int,
    equity: bool = False,
) -> tuple[Backtest, list[ValidationResult]]:
    def forecaster(t: int, noise: Noise) -> np.ndarray:
        fitted = fitter(logs[:t], seed + t)
        return log_returns(fitted, shocks_for(fitted, noise, 120))

    noise = Noise(seed + 1, draws["mean"].size)
    history = log_returns(draws, shocks_for(draws, noise, logs.size))
    future = log_returns(draws, shocks_for(draws, noise, 120))
    result = backtest(logs, forecaster, fixed, seed + 2, fixed.shape[1])
    checks = predictive_checks(logs, history) + range_checks(logs, future, record, deflator, equity)
    return result, checks + backtest_checks(result)


def _choose_returns(
    name: str,
    models: tuple[str, str],
    logs: np.ndarray,
    draws: Draws,
    fitter: Callable[[np.ndarray, int], Draws],
    backtests: dict[str, Backtest],
    *args: Any,
) -> tuple[str, Draws, list[ValidationResult]]:
    """Validate normal and fat-tailed shocks and keep fat tails only with a clear gain."""
    normal = _evaluate_returns(logs, draws, fitter, *args)
    fat_draws = _with_tails(draws, logs)
    fat = _evaluate_returns(logs, fat_draws, lambda p, s: _with_tails(fitter(p, s), p), *args)
    backtests[f"{name} {models[0]}"] = normal[0]
    backtests[f"{name} {models[1]}"] = fat[0]
    if prefer_fat_tails(normal, fat):
        return models[1], fat_draws, accept_limits(fat[1], models[1], name)
    return models[0], draws, accept_limits(normal[1], models[0], name)


def _fit_equities(
    indices: Mapping[str, Series],
    record: LongRecord,
    fixed: np.ndarray,
    n_draws: int,
    seed: int,
    backtests: dict[str, Backtest],
) -> dict[str, SavedFit]:
    names = list(indices)
    start = max([START_MONTH] + [s.months[0] for s in indices.values()])
    end = min(s.months[-1] for s in indices.values())
    aligned = {}
    for name, series in indices.items():
        part = series.since(start)
        keep = part.months.index(end) + 1
        aligned[name] = Series(
            part.months[:keep], part.values[:keep], part.source, part.release_date, part.version
        )
        if aligned[name].months != aligned[names[0]].months:
            raise ValueError(f"{name} and {names[0]} cover different months.")
    logs = np.column_stack([np.log1p(aligned[name].values) for name in names])
    prior = replace(EQUITY_PRIOR, mean=record.anchor())
    joint = fit_equity(logs, prior, n_draws, seed)
    prior_draws = fit_equity(np.empty((0, len(names))), prior, n_draws, seed)
    windows = record.windows("equity", real=True)
    fits = {}
    for i, name in enumerate(names):
        offset = seed + 10 * (i + 1)

        def fitter(past: np.ndarray, s: int, i: int = i) -> Draws:
            return _column(fit_equity(logs[: past.size], prior, fixed.shape[1], s), i)

        model, draws, checks = _choose_returns(
            name,
            (EQUITY_NORMAL, EQUITY_FAT),
            logs[:, i],
            _column(joint, i),
            fitter,
            backtests,
            windows,
            ANCHOR_INFLATION,
            fixed,
            offset,
            True,
        )
        checks = [prior_check(_column(prior_draws, i), offset)] + checks
        driver = f"equity_{name}"
        sources = (aligned[name].data_source(), record.source)
        fits[driver] = _saved(
            driver, model, sources, draws, checks, {}, seed, proxy=name in PROXY_INDICES
        )
    if len(names) > 1:
        noise = Noise(seed + 3, n_draws)
        raw = np.stack([noise.normal(logs.shape[0]) for _ in names], axis=-1)
        simulated = correlated_shocks(joint["correlation"], raw)
        checks = []
        for j in range(1, len(names)):
            history = float(np.corrcoef(logs[:, 0], logs[:, j])[0, 1])
            model_corr = float(
                np.corrcoef(simulated[..., 0].ravel(), simulated[..., j].ravel())[0, 1]
            )
            detail = (
                f"{names[0]} and {names[j]}: simulated {model_corr:.2f}, observed {history:.2f}."
            )
            ok = np.sign(model_corr) == np.sign(history) and abs(model_corr - history) <= 0.3
            checks.append(_check(f"Correlation with {names[j]}", ok, detail, model_corr, history))
        sources = tuple(aligned[name].data_source() for name in names)
        fits["equity_correlation"] = _saved(
            "equity_correlation",
            CORRELATION,
            sources,
            {"correlation": joint["correlation"]},
            checks,
            {},
            seed,
        )
    return fits


def _yearly(levels: np.ndarray) -> np.ndarray:
    return levels[::-12][::-1]


def _fit_bonds(
    gilt: Series,
    record: LongRecord,
    fixed: np.ndarray,
    n_draws: int,
    seed: int,
    backtests: dict[str, Backtest],
) -> SavedFit:
    part, levels = _levels(gilt)
    before = float(levels[0])
    logs = np.log1p(bond_returns(before, part.values))
    windows = record.windows("bond", real=True)

    def evaluate(
        fit: Callable[..., Draws], draws: Draws
    ) -> tuple[Backtest, list[ValidationResult]]:
        def forecaster(t: int, noise: Noise) -> np.ndarray:
            fitted = fit(_yearly(levels[: t + 1]), BOND_PRIOR, noise.size, seed + t)
            paths = yield_paths(fitted, levels[t], noise.normal(120))
            return np.log1p(bond_returns(levels[t], paths))

        noise = Noise(seed + 1, n_draws)
        history = np.log1p(
            bond_returns(before, yield_paths(draws, before, noise.normal(logs.size)))
        )
        start = levels[:-1][(noise.uniform(1)[0] * (levels.size - 1)).astype(int)]
        future = np.log1p(bond_returns(start, yield_paths(draws, start, noise.normal(120))))
        result = backtest(logs, forecaster, fixed, seed + 2, fixed.shape[1])
        checks = predictive_checks(logs, history)
        checks += range_checks(logs, future, windows, ANCHOR_INFLATION)
        settled = yield_paths(draws, draws["mean"], noise.normal(120))[-1]
        centered = np.log1p(bond_returns(settled, yield_paths(draws, settled, noise.normal(120))))
        spans = [_span(_range(annualized(centered[: 12 * years]))) for years in (1, 5, 10)]
        detail = "p10 / p50 / p90 at 1, 5, and 10 years: " + "; ".join(spans) + "."
        checks.append(_info("Ranges from the long-run yield", detail, float(draws["mean"].mean())))
        return result, checks + backtest_checks(result)

    yearly = _yearly(levels)
    model, draws = BOND_AR1, fit_yield(yearly, BOND_PRIOR, n_draws, seed)
    chosen = evaluate(fit_yield, draws)
    backtests[f"bond {model}"] = chosen[0]

    def walk(t: int, noise: Noise) -> np.ndarray:
        fitted = fit_yield_walk(_yearly(levels[: t + 1]), BOND_PRIOR, noise.size, seed + t)
        return np.log1p(bond_returns(levels[t], yield_paths(fitted, levels[t], noise.normal(120))))

    benchmark = backtest(logs, walk, fixed, seed + 2, fixed.shape[1])
    ratio = chosen[0].scores["model"] / benchmark.scores["model"]
    detail = f"Forecast score is {ratio:.3f} times that of a random-walk yield. For comparison."
    chosen[1].append(_warn("Backtest against a random-walk yield", ratio <= 1.05, detail, ratio))
    if chosen[0].ratio("historical distribution") >= 1.0:
        model, draws = BOND_WALK, fit_yield_walk(yearly, BOND_PRIOR, n_draws, seed)
        chosen = evaluate(fit_yield_walk, draws)
        backtests[f"bond {model}"] = chosen[0]
    checks = [prior_check(fit_yield(np.empty(0), BOND_PRIOR, n_draws, seed), seed)]
    checks += accept_limits(chosen[1], model, "bond")
    draws = draws | {"duration": np.full(n_draws, BOND_DURATION)}
    state = {"gilt_yield": float(levels[-1])}
    return _saved("bond_returns", model, (part.data_source(),), draws, checks, state, seed)


def _fit_exchange(
    rate: Series,
    record: LongRecord,
    fixed: np.ndarray,
    n_draws: int,
    seed: int,
    backtests: dict[str, Backtest],
) -> SavedFit:
    part, levels = _levels(rate)
    logs = np.diff(np.log(levels))
    model, draws, checks = _choose_returns(
        "usd_gbp",
        (FX_WALK, FX_FAT),
        logs,
        fit_exchange_rate(logs, FX_PRIOR, n_draws, seed),
        lambda past, s: fit_exchange_rate(past, FX_PRIOR, fixed.shape[1], s),
        backtests,
        record.windows("exchange", real=False),
        0.0,
        fixed,
        seed,
    )
    checks = [prior_check(fit_exchange_rate(np.empty(0), FX_PRIOR, n_draws, seed), seed)] + checks
    state = {"usd_to_gbp": float(part.values[-1])}
    return _saved("usd_gbp", model, (part.data_source(),), draws, checks, state, seed)


def fit_investments(
    indices: Mapping[str, Series],
    gilt: Series,
    rate: Series,
    record: LongRecord,
    fixed_priors: MarketPriors,
    n_draws: int = 4_000,
    seed: int = 2026,
    backtest_paths: int = 2_000,
) -> tuple[dict[str, SavedFit], dict[str, Backtest]]:
    """Fit and validate equity returns, bond returns, and the exchange rate."""
    backtests: dict[str, Backtest] = {}

    def fixed(kind: str) -> np.ndarray:
        return fixed_assumption_logs(fixed_priors, kind, 60, backtest_paths, seed)

    fits = _fit_equities(indices, record, fixed("equity"), n_draws, seed, backtests)
    fits["bond_returns"] = _fit_bonds(gilt, record, fixed("bond"), n_draws, seed + 100, backtests)
    fits["usd_gbp"] = _fit_exchange(
        rate, record, fixed("exchange_rate"), n_draws, seed + 200, backtests
    )
    return fits, backtests


def main(argv: list[str] | None = None) -> None:
    """Fit the investment models and save them outside the repository."""
    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("output", type=Path, help="Folder outside the repository for the fits.")
    parser.add_argument("data", type=Path, help="Folder outside the repository for local data.")
    parser.add_argument("--download", action="store_true", help="Download the local data first.")
    args = parser.parse_args(argv)
    for folder in (args.output, args.data):
        if folder.expanduser().resolve().is_relative_to(REPOSITORY_ROOT):
            parser.error(f"{folder} must be outside the repository.")
    if args.download:
        download(args.data)
    local = _metadata()["local"]

    def path(name: str) -> Path:
        return args.data / local[name]["file"]

    indices = {
        name: load_french(path(name), local[name]["columns"], local[name]["source"])
        for name in ("us_large_cap", "developed")
    }
    rate = load_exchange_rate(path("usd_gbp"), local["usd_gbp"]["source"])
    record = load_long_record(path("macrohistory"), local["macrohistory"]["source"])
    priors = load_market_priors(REPOSITORY_ROOT / "configs" / "example_market.yaml")
    fits, backtests = fit_investments(indices, load_gilt_yield(), rate, record, priors)
    write_provenance(
        args.data,
        {name: fits[f"equity_{name}"].data[0] for name in indices}
        | {"usd_gbp": fits["usd_gbp"].data[0], "macrohistory": record.source},
    )
    for model, result in backtests.items():
        print(model, {k: round(v * 100, 3) for k, v in result.scores.items()})
    for driver, fit in fits.items():
        write_fit(fit, args.output / f"{driver}.json")
        summary = {k: round(float(v.mean()), 4) for k, v in fit.draws.items()}
        print(driver, fit.model, fit.evidence_strength, summary)
        for check in fit.validation:
            print(f"  {check.status}: {check.name}. {check.detail}")


if __name__ == "__main__":
    main()
