"""Fitting, validation, and command-line helpers shared by the economic model modules.

This module imports none of the model modules or the engine, so any of them can use it.
"""

from __future__ import annotations

import argparse
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any, Protocol, cast

import numpy as np

from household_planner.calendar import CalendarMonth
from household_planner.config_io import REPOSITORY_ROOT
from household_planner.draws import DrawSource
from household_planner.fits import DataSource, Diagnostics, SavedFit, ValidationResult, write_fit

START_YEAR = 1997
LONG_RECORD_START_YEAR = 1950
MAX_PERSISTENCE = 0.9
BACKTEST_START = 10
HORIZONS = (1, 5)
LONG_HORIZON = 10
FAT_TAIL_GAIN = 0.05
PIT_BINS = 5
PIT_LIMIT = 9.49  # 95th percentile of chi-square with 4 degrees of freedom
MEDIAN_TOLERANCE = 0.015
SPREAD_CHECK = "Spread across the forecast distribution"
ACCEPTED_LIMIT = "Accepted limit:"

Draws = dict[str, np.ndarray]
Fitter = Callable[[np.ndarray, int], Draws]
Scores = dict[str, dict[int, list[float]]]


# Fitting


@dataclass(frozen=True)
class Prior:
    """Prior beliefs for one yearly series.

    Attributes:
        mean: Center of the long-run mean.
        mean_sd: Spread of the belief about the long-run mean.
        persistence: Center of the share of a deviation carried into the next year.
        persistence_sd: Spread of the belief about persistence.
        shock_sd: Typical size of a yearly shock.
        shock_weight: Weight of the shock belief, in years of data.
    """

    mean: float
    mean_sd: float
    persistence: float
    persistence_sd: float
    shock_sd: float
    shock_weight: float = 4.0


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


class RateNoise:
    """Successive random values of any size from named `DrawSource` streams."""

    def __init__(self, seed: int, name: str) -> None:
        self._seed, self._name, self._count = seed, name, 0
        self._sources: dict[int, DrawSource] = {}

    def _source(self, n: int) -> DrawSource:
        source = self._sources.get(n) or self._sources.setdefault(n, DrawSource(self._seed, n))
        source.set_month(self._count)
        self._count += 1
        return source

    def standard_normal(self, size: int | tuple[int, ...]) -> np.ndarray:
        """Return standard normal values of the given size."""
        shape = (size,) if isinstance(size, int) else tuple(size)
        values = self._source(math.prod(shape)).normal(f"rates.{self._name}", 0.0, 1.0)
        return values.reshape(shape)

    def uniform(self, size: int | tuple[int, ...]) -> np.ndarray:
        """Return uniform values in [0, 1) of the given size."""
        shape = (size,) if isinstance(size, int) else tuple(size)
        return self._source(math.prod(shape)).random(f"rates.{self._name}").reshape(shape)

    def gamma(self, shape: float, scale: float, size: int) -> np.ndarray:
        """Draw gamma values with the Marsaglia and Tsang method."""
        if shape < 1.0:
            raise ValueError("The gamma shape must be at least 1.")
        d = shape - 1.0 / 3.0
        c = 1.0 / np.sqrt(9.0 * d)
        out = np.empty(size)
        todo = np.arange(size)
        while todo.size:
            x = self.standard_normal(todo.size)
            u = self.uniform(todo.size)
            v = (1.0 + c * x) ** 3
            ok = (v > 0) & (np.log(u) < 0.5 * x**2 + d - d * v + d * np.log(np.maximum(v, 1e-300)))
            out[todo[ok]] = d * v[ok]
            todo = todo[~ok]
        return out * scale


@dataclass(frozen=True)
class Posterior:
    """The normal-inverse-gamma posterior of a linear regression.

    Attributes:
        center: Posterior mean of the coefficients.
        covariance: Covariance of the coefficients per unit of shock variance.
        shape: Shape of the inverse-gamma posterior of the shock variance.
        rate: Rate of the inverse-gamma posterior of the shock variance.
    """

    center: np.ndarray
    covariance: np.ndarray
    shape: float
    rate: float


def inverse_gamma(variance: float, weight: float, total: float, count: int) -> tuple[float, float]:
    """Return the shape and rate of an inverse-gamma posterior of a variance."""
    shape = 1.0 + weight / 2.0
    rate = variance * (shape - 1.0)
    rate += 0.5 * total
    return shape + count / 2.0, rate


def regression_posterior(
    design: np.ndarray,
    target: np.ndarray,
    prior_mean: np.ndarray,
    prior_sd: np.ndarray,
    shock_sd: float,
    shock_weight: float,
) -> Posterior:
    """Return the normal-inverse-gamma posterior of a regression of `target` on `design`."""
    variance = shock_sd**2
    precision0 = np.diag(variance / prior_sd**2)
    precision = precision0 + design.T @ design
    covariance = np.linalg.inv(precision)
    center = covariance @ (precision0 @ prior_mean + design.T @ target)
    total = target @ target + prior_mean @ precision0 @ prior_mean - center @ precision @ center
    shape, rate = inverse_gamma(variance, shock_weight, cast(float, total), target.size)
    return Posterior(center, covariance, shape, rate)


def regression_draws(
    design: np.ndarray,
    target: np.ndarray,
    prior_mean: np.ndarray,
    prior_sd: np.ndarray,
    prior: Prior,
    n_draws: int,
    rng: np.random.Generator | RateNoise,
) -> tuple[np.ndarray, np.ndarray]:
    """Draw coefficients and shock standard deviations from a normal-inverse-gamma posterior."""
    posterior = regression_posterior(
        design, target, prior_mean, prior_sd, prior.shock_sd, prior.shock_weight
    )
    center = posterior.center
    variances = posterior.rate / rng.gamma(posterior.shape, 1.0, n_draws)
    noise = rng.standard_normal((n_draws, center.size)) @ np.linalg.cholesky(posterior.covariance).T
    return center + noise * np.sqrt(variances)[:, None], np.sqrt(variances)


def accepted_draws(
    draw: Callable[[], tuple[np.ndarray, np.ndarray]],
    accept: Callable[[np.ndarray], np.ndarray],
    n_draws: int,
    error: str,
) -> np.ndarray:
    """Repeat `draw` until `n_draws` coefficient sets pass `accept`.

    Returns one row per coefficient, followed by a row of shock scales.
    """
    kept: list[np.ndarray] = []
    count = 0
    while count < n_draws:
        coef, scale = draw()
        ok = accept(coef)
        if not ok.any():
            raise ValueError(error)
        kept.append(np.column_stack([coef[ok], scale[ok]]))
        count += int(ok.sum())
    return np.concatenate(kept)[:n_draws].T


def ar1_parameters(prior_mean: float, parameters: np.ndarray) -> Draws:
    """Turn accepted autoregression draws into `mean`, `persistence`, and `shock_scale`."""
    offset, persistence = parameters[0], parameters[1]
    return {
        "mean": prior_mean + offset / (1.0 - persistence),
        "persistence": persistence,
        "shock_scale": parameters[-1],
    }


def _check_rates(rates: np.ndarray) -> np.ndarray:
    rates = np.asarray(rates, dtype=float)
    if rates.ndim != 1 or rates.size < 3 or not np.all(np.isfinite(rates)):
        raise ValueError("Inflation rates must be at least three finite yearly values.")
    return rates


def fit_ar1(rates: np.ndarray, prior: Prior, n_draws: int, seed: int) -> Draws:
    """Fit a yearly autoregression with normal shocks in closed form."""
    rates = _check_rates(rates) - prior.mean
    design = np.column_stack([np.ones(rates.size - 1), rates[:-1]])
    prior_mean = np.array([0.0, prior.persistence])
    prior_sd = np.array([prior.mean_sd * (1.0 - prior.persistence), prior.persistence_sd])
    rng = np.random.default_rng(seed)
    parameters = accepted_draws(
        lambda: regression_draws(design, rates[1:], prior_mean, prior_sd, prior, n_draws, rng),
        lambda coef: (coef[:, 1] >= 0.0) & (coef[:, 1] <= MAX_PERSISTENCE),
        n_draws,
        "No stationary autoregression fits these rates.",
    )
    return ar1_parameters(prior.mean, parameters)


def fit_independent(rates: np.ndarray, prior: Prior, n_draws: int, seed: int) -> Draws:
    """Fit independent yearly normal draws in closed form."""
    rates = _check_rates(rates)
    coef, scale = regression_draws(
        np.ones((rates.size, 1)),
        rates,
        np.array([prior.mean]),
        np.array([prior.mean_sd]),
        prior,
        n_draws,
        np.random.default_rng(seed),
    )
    return {"mean": coef[:, 0], "persistence": np.zeros(n_draws), "shock_scale": scale}


def prior_draws(prior: Prior, n_draws: int, seed: int) -> Draws:
    """Draw parameters from the prior alone, before seeing any data."""
    rng = np.random.default_rng(seed)
    empty = np.empty(0)
    if prior.persistence_sd == 0.0:
        coef, scale = regression_draws(
            np.empty((0, 1)),
            empty,
            np.array([prior.mean]),
            np.array([prior.mean_sd]),
            prior,
            n_draws,
            rng,
        )
        return {"mean": coef[:, 0], "persistence": np.zeros(n_draws), "shock_scale": scale}
    coef, scale = regression_draws(
        np.empty((0, 2)),
        empty,
        np.array([0.0, prior.persistence]),
        np.array([prior.mean_sd * (1.0 - prior.persistence), prior.persistence_sd]),
        prior,
        2 * n_draws,
        rng,
    )
    ok = (coef[:, 1] >= 0.0) & (coef[:, 1] <= MAX_PERSISTENCE)
    offset, persistence = coef[ok][:n_draws].T
    return {
        "mean": prior.mean + offset / (1.0 - persistence),
        "persistence": persistence,
        "shock_scale": scale[ok][:n_draws],
    }


# Validation results


def check_result(
    name: str, ok: bool, detail: str, value: float, threshold: float | None = None
) -> ValidationResult:
    """Return a validation result that passes when `ok` and fails otherwise."""
    return ValidationResult(name, "pass" if ok else "fail", detail, value, threshold)


def info_result(name: str, detail: str, value: float) -> ValidationResult:
    """Return a passing validation result that is reported for information only."""
    return ValidationResult(name, "pass", f"{detail} For information only.", float(value), None)


def accept_limit(check: ValidationResult, limit: str) -> ValidationResult:
    """Turn a check into a warning that states an accepted limit of the model."""
    detail = f"{check.detail} {ACCEPTED_LIMIT} {limit}"
    return replace(check, status="warn", detail=detail)


def failure_count(checks: list[ValidationResult]) -> int:
    """Return the number of failed checks."""
    return sum(check.status == "fail" for check in checks)


def evidence_level(
    observations: int, checks: list[ValidationResult], per_year: int = 1, capped: bool = False
) -> str:
    """Label a fit's evidence from its length and its checks.

    Fewer than 15 years is limited. 30 years or more with no failed check or accepted limit is
    strong, unless `capped`. Anything else is moderate.
    """
    if observations < 15 * per_year:
        return "limited"
    failed = any(c.status == "fail" or ACCEPTED_LIMIT in c.detail for c in checks)
    return "strong" if observations >= 30 * per_year and not failed and not capped else "moderate"


# History statistics


def average_rate(paths: np.ndarray) -> np.ndarray:
    """Return the annualized average rate over the years of each path."""
    return np.prod(1.0 + paths, axis=0) ** (1.0 / paths.shape[0]) - 1.0


def persistence_of(rates: np.ndarray) -> np.ndarray:
    """Return the lag-one persistence of each history shaped (years, paths)."""
    before, after = rates[:-1] - rates[:-1].mean(0), rates[1:] - rates[1:].mean(0)
    return (before * after).sum(0) / (before * before).sum(0)


def interval_width(values: np.ndarray) -> np.ndarray:
    """Return the width between the 10th and 90th percentiles along the first axis."""
    low, high = np.percentile(values, [10, 90], axis=0)
    return high - low


def rolling_rate(rates: np.ndarray, years: int) -> np.ndarray:
    """Return the annualized average rate over each rolling window of `years`."""
    logs = np.concatenate([np.zeros((1, *rates.shape[1:])), np.cumsum(np.log1p(rates), axis=0)])
    return np.expm1((logs[years:] - logs[:-years]) / years)


def yearly_statistics(rates: np.ndarray) -> dict[str, np.ndarray]:
    """Summarize the spread, jumps, and persistence of yearly histories shaped (years, paths)."""
    return {
        "Spread": rates.std(axis=0),
        "Largest yearly jump": np.abs(np.diff(rates, axis=0)).max(axis=0),
        "Persistence": persistence_of(rates),
    }


def history_statistics(rates: np.ndarray) -> dict[str, np.ndarray]:
    """Summarize yearly histories shaped (years, paths)."""
    return yearly_statistics(rates) | {
        "1-year width": interval_width(rates),
        "5-year width": interval_width(rolling_rate(rates, 5)),
    }


def history_checks(
    observed: Mapping[str, np.ndarray], simulated: Mapping[str, np.ndarray]
) -> list[ValidationResult]:
    """Check that each observed statistic falls inside 95% of the simulated histories."""
    results = []
    for name, values in observed.items():
        low, high = np.percentile(simulated[name], [2.5, 97.5])
        value = float(values[0])
        detail = f"Observed {value:.4f}; 95% of simulated histories {low:.4f} to {high:.4f}."
        results.append(check_result(name, low <= value <= high, detail, value))
    return results


def range_percentiles(values: np.ndarray) -> tuple[float, float, float]:
    """Return the 10th, 50th, and 90th percentiles of `values`."""
    low, mid, high = np.percentile(values, [10, 50, 90])
    return float(low), float(mid), float(high)


def format_range(values: Iterable[float]) -> str:
    """Write rates as percentages separated by slashes."""
    return " / ".join(f"{v:.2%}" for v in values)


def median_check(years: int, gap: float, detail: str) -> ValidationResult:
    """Check that a simulated median lies within `MEDIAN_TOLERANCE` of history."""
    return check_result(
        f"{years}-year median", gap <= MEDIAN_TOLERANCE, detail, gap, MEDIAN_TOLERANCE
    )


# Backtests


def crps(samples: np.ndarray, observed: float) -> float:
    """Return the continuous ranked probability score of a sample forecast. Lower is better."""
    ordered = np.sort(samples)
    n = ordered.size
    spread = np.sum((2.0 * np.arange(1, n + 1) - n - 1) * ordered) / n**2
    return float(np.mean(np.abs(ordered - observed)) - spread)


def add_score(scores: Scores, name: str, horizon: int, score: float) -> None:
    """Record one forecast score under its forecast and horizon."""
    scores.setdefault(name, {}).setdefault(horizon, []).append(score)


def average_scores(scores: Scores) -> dict[str, float]:
    """Average each forecast's scores within each horizon, then across horizons."""
    return {name: float(np.mean([np.mean(v) for v in by.values()])) for name, by in scores.items()}


def inside_interval(sample: np.ndarray, observed: float, level: float) -> bool:
    """Return whether `observed` lies inside the central `level` interval of `sample`."""
    tail = 50.0 * (1.0 - level)
    low, high = np.percentile(sample, [tail, 100.0 - tail])
    return bool(low <= observed <= high)


def binomial_range(n: int, p: float) -> tuple[int, int]:
    """Return the 95% range of the number of successes in `n` trials."""
    pmf = np.array([math.comb(n, k) * p**k * (1 - p) ** (n - k) for k in range(n + 1)])
    cdf = np.cumsum(pmf)
    return int(np.searchsorted(cdf, 0.025)), int(np.searchsorted(cdf, 0.975))


@dataclass(frozen=True)
class Backtest:
    """Results of a rolling backtest.

    `positions` holds where each 1-year outcome fell in its forecast distribution, from 0 to 1.
    `long_coverage` counts the 10-year outcomes inside the 80% interval and the windows tested.
    """

    scores: dict[str, float]
    coverage: dict[float, int]
    forecasts: int
    positions: tuple[float, ...] = ()
    long_coverage: tuple[int, int] = (0, 0)

    def ratio(self, benchmark: str) -> float:
        """Return the model's score relative to a benchmark. Below 1 is better."""
        return self.scores["model"] / self.scores[benchmark]


def coverage_check(level: float, hits: int, forecasts: int) -> ValidationResult:
    """Check that the number of outcomes inside an interval is close to what is expected."""
    low, high = binomial_range(forecasts, level)
    detail = f"{hits} of {forecasts} outcomes inside; expected {low} to {high}."
    return check_result(f"{level:.0%} interval coverage", low <= hits <= high, detail, hits)


def spread_check(positions: Sequence[float] | np.ndarray, forecasts: int) -> ValidationResult:
    """Check that outcomes fall evenly across the fifths of the forecast distribution."""
    counts = np.histogram(positions, bins=PIT_BINS, range=(0.0, 1.0))[0]
    expected = forecasts / PIT_BINS
    statistic = float(((counts - expected) ** 2 / expected).sum())
    detail = f"Outcomes per fifth of the forecast distribution: {', '.join(map(str, counts))}."
    return check_result(SPREAD_CHECK, statistic <= PIT_LIMIT, detail, statistic, PIT_LIMIT)


def long_coverage_check(coverage: tuple[int, int]) -> ValidationResult:
    """Report the 10-year outcomes inside the 80% interval."""
    hits, windows = coverage
    detail = (
        f"{hits} of {windows} overlapping 10-year windows inside the 80% interval. Reported only."
    )
    return ValidationResult("10-year coverage", "warn", detail, float(hits), None)


def calibration_checks(result: Backtest) -> list[ValidationResult]:
    """Check interval coverage and the spread of outcomes across the forecast distribution."""
    checks = [
        coverage_check(level, hits, result.forecasts) for level, hits in result.coverage.items()
    ]
    checks.append(spread_check(result.positions, max(len(result.positions), 1)))
    checks.append(long_coverage_check(result.long_coverage))
    return checks


class _Scored(Protocol):
    @property
    def scores(self) -> dict[str, float]: ...


def prefer_fat_tails(
    normal: tuple[_Scored, list[ValidationResult]], fat: tuple[_Scored, list[ValidationResult]]
) -> bool:
    """Keep fat tails only with a clearly better forecast score and no extra failures."""
    gain = 1.0 - fat[0].scores["model"] / normal[0].scores["model"]
    return gain >= FAT_TAIL_GAIN and failure_count(fat[1]) <= failure_count(normal[1])


# Saved fits


class _Provenance(Protocol):
    @property
    def source(self) -> str: ...

    @property
    def release_date(self) -> date: ...

    @property
    def version(self) -> str: ...


def data_source(series: _Provenance, months: tuple[str, ...]) -> DataSource:
    """Return the provenance of the `months` used from a series."""
    start, end = (CalendarMonth(*map(int, m.split("-"))) for m in (months[0], months[-1]))
    return DataSource(series.source, start, end, series.release_date, series.version, len(months))


def saved_fit(
    driver: str,
    model: str,
    sources: tuple[DataSource, ...],
    draws: Draws,
    checks: list[ValidationResult],
    initial_state: Mapping[str, float],
    seed: int,
    strength: str,
    diagnostics: Diagnostics | None = None,
) -> SavedFit:
    """Build a saved fit from its draws and validation checks."""
    return SavedFit(
        driver=driver,
        model=model,
        data=sources,
        seed=seed,
        diagnostics=diagnostics,
        draws=draws,
        evidence_strength=strength,
        validation=tuple(checks),
        initial_state=initial_state,
    )


# Command line


def fit_parser(description: str | None, noun: str = "fits") -> argparse.ArgumentParser:
    """Return a parser for a fitting command that takes an output folder."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("output", type=Path, help=f"Folder outside the repository for the {noun}.")
    return parser


def parse_fit_args(
    parser: argparse.ArgumentParser, argv: list[str] | None, *folders: str
) -> argparse.Namespace:
    """Parse a fitting command and refuse folders inside the repository before fitting.

    The `output` folder is always checked, followed by each argument named in `folders`.
    """
    args = parser.parse_args(argv)
    for name in ("output", *folders):
        folder: Path = getattr(args, name)
        if folder.expanduser().resolve().is_relative_to(REPOSITORY_ROOT):
            parser.error(f"{folder} must be outside the repository.")
    return args


@dataclass(frozen=True)
class FixedAssumptions:
    """Invented fixed market assumptions that backtests report as a comparison.

    They are the values the simulator used before every run needed saved fits. No simulation
    reads them.
    """

    cpi_path: tuple[float, ...] = (0.030, 0.028, 0.024, 0.022)
    cpi_std: float = 0.012
    cpi_bounds: tuple[float, float] = (0.005, 0.075)
    home_value_growth_mean: float = 1.015
    home_value_growth_std: float = 0.038
    home_value_growth_bounds: tuple[float, float] = (0.90, 1.15)
    mortgage_rate_triangle: tuple[float, float, float] = (0.040, 0.048, 0.060)
    mortgage_rate_mapping_slope: float = 1.7
    mortgage_rate_mapping_bounds: tuple[float, float] = (0.01, 0.99)
    mortgage_rate_bounds: tuple[float, float] = (0.030, 0.088)
    central_bank_rate_initial: float = 0.035
    cash_isa_tracker_spread: float = -0.002
    cash_isa_rate_floor: float = 0.015
    isa_return_mean: float = 0.070
    isa_return_std: float = 0.160
    isa_tail_df: int = 5
    isa_macro_loading: float = 0.5
    pension_return_mean: float = 0.060
    pension_return_std: float = 0.120
    macro_correlation: float = 0.30


def example_priors() -> FixedAssumptions:
    """Return the fixed assumptions that backtests compare against."""
    return FixedAssumptions()


class FixedDraws:
    """Monthly draws from the fixed assumptions, for backtest comparisons only."""

    def __init__(self, priors: FixedAssumptions, source: DrawSource, n_paths: int) -> None:
        self._priors = priors
        self._draws = source
        self._cumulative = np.ones(n_paths)
        self._shared = source.normal("macro.shared", 0.0, 1.0)

    def cpi_index(self, month: int) -> np.ndarray:
        """Return the CPI index through `month`."""
        priors = self._priors
        corr = priors.macro_correlation
        z_cpi = corr * self._shared + np.sqrt(1.0 - corr**2) * self._draws.normal(
            "macro.cpi", 0.0, 1.0
        )
        year = min(month // 12, len(priors.cpi_path) - 1)
        cpi = np.clip(priors.cpi_path[year] + priors.cpi_std * z_cpi, *priors.cpi_bounds)
        monthly = (1.0 + cpi) ** (1.0 / 12.0) - 1.0
        self._cumulative = self._cumulative * (1.0 + monthly)
        return self._cumulative

    def isa_return(self) -> np.ndarray:
        """Return this month's ISA return."""
        priors = self._priors
        df = priors.isa_tail_df
        loading = priors.isa_macro_loading * priors.macro_correlation
        z_t = self._draws.standard_t("macro.isa", df) / np.sqrt(df / (df - 2.0))
        z_isa = -loading * self._shared + np.sqrt(1.0 - loading**2) * z_t
        return priors.isa_return_mean / 12.0 + (priors.isa_return_std / np.sqrt(12.0)) * z_isa

    def pension_return(self) -> np.ndarray:
        """Return this month's pension return."""
        priors = self._priors
        return self._draws.normal(
            "macro.pension",
            priors.pension_return_mean / 12.0,
            priors.pension_return_std / np.sqrt(12.0),
        )


def print_backtests(backtests: Mapping[str, _Scored], coverage: bool = False) -> None:
    """Print each backtest's scores in percentage points."""
    for name, result in backtests.items():
        scores = {k: round(v * 100, 3) for k, v in result.scores.items()}
        if coverage and isinstance(result, Backtest):
            print(name, scores, result.coverage)
        else:
            print(name, scores)


def draw_means(fit: SavedFit, scalars_only: bool = False) -> dict[str, float]:
    """Return the rounded mean of each parameter's draws."""
    return {
        k: round(float(v.mean()), 4)
        for k, v in fit.draws.items()
        if not scalars_only or v.ndim == 1
    }


def save_and_report(fit: SavedFit, output: Path, *summary: tuple[Any, ...]) -> None:
    """Save a fit in `output` and print its summary lines and validation checks."""
    write_fit(fit, output / f"{fit.driver}.json")
    for line in summary:
        print(*line)
    for check in fit.validation:
        print(f"  {check.status}: {check.name}. {check.detail}")
