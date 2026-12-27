"""Yearly inflation model: closed-form fits, simulation, and validation.

CPI follows a first-order yearly autoregression, and RPI is CPI plus a gap. Rates are annual decimals. See `docs/modeling/inflation.md`.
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
from household_planner.fits import DataSource, Diagnostics, SavedFit, ValidationResult, write_fit
from household_planner.macro import Macro

DATA_FOLDER = REPOSITORY_ROOT / "data" / "inflation"
START_YEAR = 1997
LONG_RECORD_START_YEAR = 1950
CPI_TARGET = 0.02
MAX_PERSISTENCE = 0.9
BACKTEST_START = 10
HORIZONS = (1, 5)
BACKTEST_MARGIN = 0.05
FAT_TAIL_GAIN = 0.05
LONG_HORIZON = 10
PIT_BINS = 5
PIT_LIMIT = 9.49  # 95th percentile of chi-square with 4 degrees of freedom

AR1_NORMAL = "yearly_ar1_normal"
AR1_FAT = "yearly_ar1_student_t"
INDEPENDENT = "yearly_independent_normal"

Draws = dict[str, np.ndarray]
Fitter = Callable[[np.ndarray, int], Draws]


@dataclass(frozen=True)
class Prior:
    """Prior beliefs for one yearly inflation series.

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


CPI_PRIOR = Prior(
    mean=CPI_TARGET, mean_sd=0.005, persistence=0.5, persistence_sd=0.25, shock_sd=0.015
)
PRE_REFORM_GAP_PRIOR = Prior(0.009, 0.003, 0.0, 0.0, 0.010)
POST_REFORM_GAP_PRIOR = Prior(0.004, 0.003, 0.5, 0.25, 0.004)


@dataclass(frozen=True)
class Series:
    """A monthly price index and its provenance."""

    months: tuple[str, ...]
    index: np.ndarray
    source: str
    release_date: date
    version: str


def load_series(folder: Path = DATA_FOLDER) -> dict[str, Series]:
    """Load the stored price index series by their ids."""
    meta = yaml.safe_load((folder / "metadata.yaml").read_text(encoding="utf-8"))["series"]
    series = {}
    for series_id, entry in meta.items():
        with (folder / entry["file"]).open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        series[series_id] = Series(
            months=tuple(row["month"] for row in rows),
            index=np.array([float(row["index"]) for row in rows]),
            source=f"{entry['source']['publisher']} {series_id}",
            release_date=date.fromisoformat(entry["release_date"]),
            version=entry["version"],
        )
    return series


def yearly_rates(
    series: Series, start_year: int = START_YEAR
) -> tuple[tuple[str, ...], np.ndarray]:
    """Return one 12-month inflation rate per year, ending in the latest month."""
    positions = [
        i for i in range(len(series.index) - 1, 11, -12) if int(series.months[i][:4]) >= start_year
    ][::-1]
    rates = series.index[positions] / series.index[[i - 12 for i in positions]] - 1.0
    return tuple(series.months[i] for i in positions), rates


def _check_rates(rates: np.ndarray) -> np.ndarray:
    rates = np.asarray(rates, dtype=float)
    if rates.ndim != 1 or rates.size < 3 or not np.all(np.isfinite(rates)):
        raise ValueError("Inflation rates must be at least three finite yearly values.")
    return rates


def _regression_draws(
    design: np.ndarray,
    target: np.ndarray,
    prior_mean: np.ndarray,
    prior_sd: np.ndarray,
    prior: Prior,
    n_draws: int,
    rng: np.random.Generator,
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
    shape += target.size / 2.0
    variances = rate / rng.gamma(shape, 1.0, n_draws)
    noise = rng.standard_normal((n_draws, center.size)) @ np.linalg.cholesky(covariance).T
    return center + noise * np.sqrt(variances)[:, None], np.sqrt(variances)


def fit_ar1(rates: np.ndarray, prior: Prior, n_draws: int, seed: int) -> Draws:
    """Fit a yearly autoregression with normal shocks in closed form."""
    rates = _check_rates(rates) - prior.mean
    design = np.column_stack([np.ones(rates.size - 1), rates[:-1]])
    prior_mean = np.array([0.0, prior.persistence])
    prior_sd = np.array([prior.mean_sd * (1.0 - prior.persistence), prior.persistence_sd])
    rng = np.random.default_rng(seed)
    kept: list[np.ndarray] = []
    count = 0
    while count < n_draws:
        coef, scale = _regression_draws(
            design, rates[1:], prior_mean, prior_sd, prior, n_draws, rng
        )
        ok = (coef[:, 1] >= 0.0) & (coef[:, 1] <= MAX_PERSISTENCE)
        if not ok.any():
            raise ValueError("No stationary autoregression fits these rates.")
        kept.append(np.column_stack([coef[ok], scale[ok]]))
        count += int(ok.sum())
    offset, persistence, scale = np.concatenate(kept)[:n_draws].T
    return {
        "mean": prior.mean + offset / (1.0 - persistence),
        "persistence": persistence,
        "shock_scale": scale,
    }


def fit_independent(rates: np.ndarray, prior: Prior, n_draws: int, seed: int) -> Draws:
    """Fit independent yearly normal draws in closed form."""
    rates = _check_rates(rates)
    coef, scale = _regression_draws(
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
        coef, scale = _regression_draws(
            np.empty((0, 1)),
            empty,
            np.array([prior.mean]),
            np.array([prior.mean_sd]),
            prior,
            n_draws,
            rng,
        )
        return {"mean": coef[:, 0], "persistence": np.zeros(n_draws), "shock_scale": scale}
    coef, scale = _regression_draws(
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


def expected_next(mean: float, persistence: float, previous: float) -> float:
    """Return next year's expected rate."""
    return mean + persistence * (previous - mean)


def simulate(
    draws: Mapping[str, np.ndarray], start: float, years: int, rng: np.random.Generator
) -> np.ndarray:
    """Simulate yearly rates, one path per parameter draw, shaped (years, paths)."""
    mean, persistence, scale = draws["mean"], draws["persistence"], draws["shock_scale"]
    tail = draws.get("tail_df")
    paths = np.empty((years, mean.size))
    current = np.full(mean.size, start)
    for year in range(years):
        shock = rng.standard_normal(mean.size) if tail is None else rng.standard_t(tail)
        current = mean + persistence * (current - mean) + scale * shock
        paths[year] = current
    return paths


def average_rate(paths: np.ndarray) -> np.ndarray:
    """Return the annualized average rate over the years of each path."""
    return np.prod(1.0 + paths, axis=0) ** (1.0 / paths.shape[0]) - 1.0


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
        "1-year width": _width(rates),
        "5-year width": _width(_rolling(rates, 5)),
    }


def _check(
    name: str, ok: bool, detail: str, value: float, threshold: float | None = None
) -> ValidationResult:
    return ValidationResult(name, "pass" if ok else "fail", detail, value, threshold)


def prior_check(prior: Prior, plausible: tuple[float, float], seed: int) -> ValidationResult:
    """Report the ranges the prior implies and check that they are plausible."""
    draws = prior_draws(prior, 4_000, seed)
    paths = simulate(draws, prior.mean, 10, np.random.default_rng(seed))
    low, high = np.percentile(draws["mean"], [2.5, 97.5])
    p10, p90 = np.percentile(paths[-1], [10, 90])
    detail = (
        f"Before fitting, 95% of long-run means lie in {low:.2%} to {high:.2%}, and 80% of "
        f"yearly rates in {p10:.2%} to {p90:.2%}."
    )
    ok = plausible[0] <= p10 and p90 <= plausible[1]
    return _check("Prior check", ok, detail, float(p90 - p10))


def predictive_checks(rates: np.ndarray, draws: Draws, seed: int) -> list[ValidationResult]:
    """Check that observed statistics fall inside simulated histories of the same length."""
    rng = np.random.default_rng(seed)
    simulated = history_statistics(simulate(draws, rates[0], rates.size, rng))
    results = []
    for name, observed in history_statistics(rates[:, None]).items():
        low, high = np.percentile(simulated[name], [2.5, 97.5])
        value = float(observed[0])
        detail = f"Observed {value:.4f}; 95% of simulated histories {low:.4f} to {high:.4f}."
        results.append(_check(name, low <= value <= high, detail, value))
    return results


def fixed_assumption_paths(priors: MarketPriors, years: int, n_paths: int, seed: int) -> np.ndarray:
    """Return yearly CPI rates from the engine's current fixed assumptions."""
    source = DrawSource(seed, n_paths)
    macro = Macro(priors, source, n_paths)
    index = [np.ones(n_paths)]
    for month in range(12 * years):
        source.set_month(month)
        cumulative = macro.inflation(month).cumulative
        if month % 12 == 11:
            index.append(cumulative.copy())
    levels = np.array(index)
    return levels[1:] / levels[:-1] - 1.0


def _binomial_range(n: int, p: float) -> tuple[int, int]:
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


def backtest(
    rates: np.ndarray, fitter: Fitter, fixed: np.ndarray, seed: int, n_paths: int = 2_000
) -> Backtest:
    """Score forecasts made at each year using only the years before it."""
    rng = np.random.default_rng(seed)
    scores: dict[str, dict[int, list[float]]] = {}
    long_rng = np.random.default_rng(seed + 1)
    coverage = {0.5: 0, 0.8: 0}
    positions: list[float] = []
    long_hits = long_windows = 0
    years = max(HORIZONS)
    for t in range(BACKTEST_START, rates.size):
        past = rates[:t]
        changes = np.diff(past).std()
        draws = fitter(past, seed + t)
        if t + LONG_HORIZON <= rates.size:
            sample = average_rate(simulate(draws, past[-1], LONG_HORIZON, long_rng))
            low, high = np.percentile(sample, [10, 90])
            observed = float(average_rate(rates[t : t + LONG_HORIZON]))
            long_hits += int(low <= observed <= high)
            long_windows += 1
        forecasts = {
            "model": simulate(draws, past[-1], years, rng),
            "historical distribution": rng.choice(past, (years, n_paths)),
            "historical mean": rng.normal(past.mean(), past.std(), (years, n_paths)),
            "random walk": past[-1] + np.cumsum(rng.normal(0.0, changes, (years, n_paths)), 0),
            "fixed assumptions": fixed[:years],
        }
        for horizon in HORIZONS:
            if t + horizon > rates.size:
                continue
            observed = float(average_rate(rates[t : t + horizon]))
            for name, paths in forecasts.items():
                sample = average_rate(paths[:horizon])
                scores.setdefault(name, {}).setdefault(horizon, []).append(crps(sample, observed))
                if name == "model" and horizon == 1:
                    positions.append(float(np.mean(sample <= observed)))
                    for level in coverage:
                        tail = 50.0 * (1.0 - level)
                        low, high = np.percentile(sample, [tail, 100.0 - tail])
                        coverage[level] += int(low <= observed <= high)
    averaged = {
        name: float(np.mean([np.mean(v) for v in by.values()])) for name, by in scores.items()
    }
    return Backtest(
        averaged, coverage, rates.size - BACKTEST_START, tuple(positions), (long_hits, long_windows)
    )


def backtest_checks(result: Backtest) -> list[ValidationResult]:
    """Turn a backtest into validation results."""
    ratio = result.ratio("historical distribution")
    limit = 1.0 + BACKTEST_MARGIN
    checks = [
        _check(
            "Backtest against the historical distribution",
            ratio <= limit,
            f"Forecast score is {ratio:.2f} times the historical distribution's.",
            ratio,
            limit,
        )
    ]
    for name in ("historical mean", "random walk", "fixed assumptions"):
        value = result.ratio(name)
        status = "pass" if value <= limit else "warn"
        detail = f"Forecast score is {value:.2f} times that of the {name}. Reported for comparison."
        checks.append(ValidationResult(f"Backtest against the {name}", status, detail, value, None))
    for level, hits in result.coverage.items():
        low, high = _binomial_range(result.forecasts, level)
        detail = f"{hits} of {result.forecasts} outcomes inside; expected {low} to {high}."
        checks.append(_check(f"{level:.0%} interval coverage", low <= hits <= high, detail, hits))
    counts = np.histogram(result.positions, bins=PIT_BINS, range=(0.0, 1.0))[0]
    expected = max(len(result.positions), 1) / PIT_BINS
    statistic = float(((counts - expected) ** 2 / expected).sum())
    detail = f"Outcomes per fifth of the forecast distribution: {', '.join(map(str, counts))}."
    checks.append(
        _check(
            "Spread across the forecast distribution",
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


def _historical_range(series: Series, years: int, start_year: int) -> tuple[float, float, float]:
    first = next(i for i, m in enumerate(series.months) if int(m[:4]) >= start_year)
    index = series.index[first:]
    span = 12 * years
    growth = (index[span:] / index[:-span]) ** (1.0 / years) - 1.0
    low, mid, high = np.percentile(growth, [10, 50, 90])
    return float(low), float(mid), float(high)


def _span(values: tuple[float, float, float]) -> str:
    return " / ".join(f"{v:.2%}" for v in values)


def range_checks(
    draws: Draws, cpi: Series, long_record: Series, seed: int
) -> list[ValidationResult]:
    """Compare simulated 1-, 5-, and 10-year ranges with history."""
    rng = np.random.default_rng(seed)
    paths = simulate(draws, float(np.mean(draws["mean"])), 20, rng)[10:]
    checks = []
    for years in (1, 5, 10):
        simulated = tuple(
            float(v) for v in np.percentile(average_rate(paths[:years]), [10, 50, 90])
        )
        recent = _historical_range(cpi, years, START_YEAR)
        record = _historical_range(long_record, years, LONG_RECORD_START_YEAR)
        detail = (
            f"p10 / p50 / p90: model {_span(simulated)}; since {START_YEAR} {_span(recent)}; "
            f"long record {_span(record)}."
        )
        gap = abs(simulated[1] - recent[1])
        checks.append(_check(f"{years}-year median", gap <= 0.015, detail, gap, 0.015))
        if years == 10:
            width = simulated[2] - simulated[0]
            ok = 0.7 * (recent[2] - recent[0]) <= width <= record[2] - record[0]
            status = "pass" if ok else "warn"
            checks.append(ValidationResult("10-year width", status, detail, width, None))
    mean = float(np.mean(draws["mean"]))
    detail = f"Long-run mean {mean:.2%}; the Bank of England target and OBR long-run CPI are 2%."
    checks.append(_check("Long-run mean", abs(mean - CPI_TARGET) <= 0.01, detail, mean, CPI_TARGET))
    return checks


def sampler_check(diagnostics: Diagnostics) -> ValidationResult:
    """Check sampler quality of a PyMC fit."""
    ok = (
        diagnostics.max_r_hat <= 1.01
        and diagnostics.min_effective_sample_size >= 400
        and diagnostics.divergences == 0
    )
    detail = (
        f"R-hat {diagnostics.max_r_hat:.3f}, effective sample size "
        f"{diagnostics.min_effective_sample_size:.0f}, divergences {diagnostics.divergences}."
    )
    return _check("Sampler quality", ok, detail, diagnostics.max_r_hat, 1.01)


def _failures(checks: list[ValidationResult]) -> int:
    return sum(check.status == "fail" for check in checks)


def prefer_fat_tails(
    normal: tuple[Backtest, list[ValidationResult]], fat: tuple[Backtest, list[ValidationResult]]
) -> bool:
    """Keep fat tails only with a clearly better forecast score and no extra failures."""
    gain = 1.0 - fat[0].scores["model"] / normal[0].scores["model"]
    return gain >= FAT_TAIL_GAIN and _failures(fat[1]) <= _failures(normal[1])


def _source(series: Series, months: tuple[str, ...]) -> DataSource:
    start, end = (CalendarMonth(*map(int, m.split("-"))) for m in (months[0], months[-1]))
    return DataSource(series.source, start, end, series.release_date, series.version, len(months))


def _saved(
    driver: str,
    model: str,
    sources: tuple[DataSource, ...],
    draws: Draws,
    checks: list[ValidationResult],
    latest: float,
    seed: int,
    diagnostics: Diagnostics | None = None,
) -> SavedFit:
    return SavedFit(
        driver=driver,
        model=model,
        data=sources,
        seed=seed,
        diagnostics=diagnostics,
        draws=draws,
        evidence_strength="moderate",
        validation=tuple(checks),
        initial_state={driver: latest},
    )


def fit_inflation(
    series: Mapping[str, Series],
    fixed_priors: MarketPriors,
    fat_tailed: Callable[[np.ndarray, Prior, int, int], tuple[Draws, Diagnostics]] | None = None,
    n_draws: int = 4_000,
    seed: int = 2026,
) -> tuple[dict[str, SavedFit], dict[str, Backtest]]:
    """Fit and validate CPI and both RPI gaps, and return the fits and the backtests."""
    cpi, rpi, cpih = series["D7BT"], series["CHAW"], series["L522"]
    months, rates = yearly_rates(cpi)
    fixed = fixed_assumption_paths(fixed_priors, max(HORIZONS), 2_000, seed)

    def evaluate(fitter: Fitter, draws: Draws) -> tuple[Backtest, list[ValidationResult]]:
        result = backtest(rates, fitter, fixed, seed)
        checks = predictive_checks(rates, draws, seed) + backtest_checks(result)
        return result, checks + range_checks(draws, cpi, series["CDKO"], seed)

    def normal(past: np.ndarray, s: int) -> Draws:
        return fit_ar1(past, CPI_PRIOR, 2_000, s)

    model, draws, diagnostics = AR1_NORMAL, fit_ar1(rates, CPI_PRIOR, n_draws, seed), None
    chosen = evaluate(normal, draws)
    backtests = {model: chosen[0]}
    if fat_tailed is not None:
        fat_draws, fat_diagnostics = fat_tailed(rates, CPI_PRIOR, n_draws, seed)
        fat = evaluate(lambda past, s: fat_tailed(past, CPI_PRIOR, 2_000, s)[0], fat_draws)
        fat[1].append(sampler_check(fat_diagnostics))
        backtests[AR1_FAT] = fat[0]
        if prefer_fat_tails(chosen, fat):
            model, draws, diagnostics, chosen = (
                AR1_FAT,
                fat_draws,
                fat_diagnostics,
                fat,
            )
    if chosen[0].ratio("historical distribution") > 1.0 + BACKTEST_MARGIN:
        model, diagnostics = INDEPENDENT, None
        draws = fit_independent(rates, CPI_PRIOR, n_draws, seed)
        chosen = evaluate(lambda past, s: fit_independent(past, CPI_PRIOR, 2_000, s), draws)
        backtests[model] = chosen[0]

    cpi_prior = CPI_PRIOR if model != INDEPENDENT else replace(CPI_PRIOR, persistence_sd=0.0)
    chosen[1].insert(0, prior_check(cpi_prior, (-0.05, 0.10), seed))
    fits = {
        "cpi": _saved(
            "cpi",
            model,
            (_source(cpi, months),),
            draws,
            chosen[1],
            float(rates[-1]),
            seed,
            diagnostics,
        )
    }
    gaps = (
        ("rpi_gap_pre_reform", rpi, PRE_REFORM_GAP_PRIOR, fit_independent, INDEPENDENT),
        ("rpi_gap_post_reform", cpih, POST_REFORM_GAP_PRIOR, fit_ar1, AR1_NORMAL),
    )
    for offset, (driver, other, prior, fit, gap_model) in enumerate(gaps, start=1):
        other_months, other_rates = yearly_rates(other)
        if other_months != months:
            raise ValueError(f"{other.source} and {cpi.source} cover different months.")
        gap = other_rates - rates
        gap_draws = fit(gap, prior, n_draws, seed + offset)
        checks = [prior_check(prior, (-0.05, 0.05), seed + offset)]
        checks += predictive_checks(gap, gap_draws, seed + offset)
        sources = (_source(other, months), _source(cpi, months))
        fits[driver] = _saved(
            driver,
            gap_model,
            sources,
            gap_draws,
            checks,
            float(gap[-1]),
            seed + offset,
        )
    return fits, backtests


def main(argv: list[str] | None = None) -> None:
    """Fit the inflation model and save it outside the repository."""
    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("output", type=Path, help="Folder outside the repository for the fits.")
    parser.add_argument("--compare-fat-tails", action="store_true")
    args = parser.parse_args(argv)
    fat_tailed = None
    if args.compare_fat_tails:
        from household_planner.calibration_pymc import fit_fat_tailed_ar1

        fat_tailed = fit_fat_tailed_ar1
    priors = load_market_priors(REPOSITORY_ROOT / "configs" / "example_market.yaml")
    fits, backtests = fit_inflation(load_series(), priors, fat_tailed)
    for model, result in backtests.items():
        print(model, {k: round(v * 100, 3) for k, v in result.scores.items()}, result.coverage)
    for driver, fit in fits.items():
        write_fit(fit, args.output / f"{driver}.json")
        print(driver, fit.model, {k: round(float(v.mean()), 4) for k, v in fit.draws.items()})
        for check in fit.validation:
            print(f"  {check.status}: {check.name}. {check.detail}")


if __name__ == "__main__":
    main()
