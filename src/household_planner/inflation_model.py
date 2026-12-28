"""Yearly inflation model: closed-form fits, simulation, and validation.

CPI follows a first-order yearly autoregression, and RPI is CPI plus a gap. Rates are annual decimals. See `docs/modeling/inflation.md`.
"""

from __future__ import annotations

import csv
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

import numpy as np
import yaml

from household_planner.config import MarketPriors
from household_planner.config_io import REPOSITORY_ROOT
from household_planner.draws import DrawSource
from household_planner.fits import DataSource, Diagnostics, SavedFit, ValidationResult
from household_planner.macro import Macro
from household_planner.model_helpers import (
    BACKTEST_START,
    HORIZONS,
    LONG_HORIZON,
    LONG_RECORD_START_YEAR,
    START_YEAR,
    Backtest,
    Draws,
    Fitter,
    Prior,
    Scores,
    add_score,
    average_rate,
    average_scores,
    calibration_checks,
    check_result,
    crps,
    data_source,
    draw_means,
    example_priors,
    fit_ar1,
    fit_independent,
    fit_parser,
    format_range,
    history_checks,
    history_statistics,
    inside_interval,
    median_check,
    parse_fit_args,
    prefer_fat_tails,
    print_backtests,
    prior_draws,
    range_percentiles,
    save_and_report,
    saved_fit,
)

DATA_FOLDER = REPOSITORY_ROOT / "data" / "inflation"
CPI_TARGET = 0.02
BACKTEST_MARGIN = 0.05

AR1_NORMAL = "yearly_ar1_normal"
AR1_FAT = "yearly_ar1_student_t"
INDEPENDENT = "yearly_independent_normal"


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
    return check_result("Prior check", ok, detail, float(p90 - p10))


def predictive_checks(rates: np.ndarray, draws: Draws, seed: int) -> list[ValidationResult]:
    """Check that observed statistics fall inside simulated histories of the same length."""
    rng = np.random.default_rng(seed)
    simulated = history_statistics(simulate(draws, rates[0], rates.size, rng))
    return history_checks(history_statistics(rates[:, None]), simulated)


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


def backtest(
    rates: np.ndarray, fitter: Fitter, fixed: np.ndarray, seed: int, n_paths: int = 2_000
) -> Backtest:
    """Score forecasts made at each year using only the years before it."""
    rng = np.random.default_rng(seed)
    scores: Scores = {}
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
                add_score(scores, name, horizon, crps(sample, observed))
                if name == "model" and horizon == 1:
                    positions.append(float(np.mean(sample <= observed)))
                    for level in coverage:
                        coverage[level] += int(inside_interval(sample, observed, level))
    return Backtest(
        average_scores(scores),
        coverage,
        rates.size - BACKTEST_START,
        tuple(positions),
        (long_hits, long_windows),
    )


def backtest_checks(result: Backtest) -> list[ValidationResult]:
    """Turn a backtest into validation results."""
    ratio = result.ratio("historical distribution")
    limit = 1.0 + BACKTEST_MARGIN
    checks = [
        check_result(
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
    return checks + calibration_checks(result)


def _historical_range(series: Series, years: int, start_year: int) -> tuple[float, float, float]:
    first = next(i for i, m in enumerate(series.months) if int(m[:4]) >= start_year)
    index = series.index[first:]
    span = 12 * years
    growth = (index[span:] / index[:-span]) ** (1.0 / years) - 1.0
    return range_percentiles(growth)


def range_checks(
    draws: Draws, cpi: Series, long_record: Series, seed: int
) -> list[ValidationResult]:
    """Compare simulated 1-, 5-, and 10-year ranges with history."""
    rng = np.random.default_rng(seed)
    paths = simulate(draws, float(np.mean(draws["mean"])), 20, rng)[10:]
    checks = []
    for years in (1, 5, 10):
        simulated = range_percentiles(average_rate(paths[:years]))
        recent = _historical_range(cpi, years, START_YEAR)
        record = _historical_range(long_record, years, LONG_RECORD_START_YEAR)
        detail = (
            f"p10 / p50 / p90: model {format_range(simulated)}; since {START_YEAR} {format_range(recent)}; "
            f"long record {format_range(record)}."
        )
        checks.append(median_check(years, abs(simulated[1] - recent[1]), detail))
        if years == 10:
            width = simulated[2] - simulated[0]
            ok = 0.7 * (recent[2] - recent[0]) <= width <= record[2] - record[0]
            status = "pass" if ok else "warn"
            checks.append(ValidationResult("10-year width", status, detail, width, None))
    mean = float(np.mean(draws["mean"]))
    detail = f"Long-run mean {mean:.2%}; the Bank of England target and OBR long-run CPI are 2%."
    checks.append(
        check_result("Long-run mean", abs(mean - CPI_TARGET) <= 0.01, detail, mean, CPI_TARGET)
    )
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
    return check_result("Sampler quality", ok, detail, diagnostics.max_r_hat, 1.01)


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
    return saved_fit(
        driver, model, sources, draws, checks, {driver: latest}, seed, "moderate", diagnostics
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
            (data_source(cpi, months),),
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
        sources = (data_source(other, months), data_source(cpi, months))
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
    parser = fit_parser(main.__doc__)
    parser.add_argument("--compare-fat-tails", action="store_true")
    args = parse_fit_args(parser, argv)
    fat_tailed = None
    if args.compare_fat_tails:
        from household_planner.calibration_pymc import fit_fat_tailed_ar1

        fat_tailed = fit_fat_tailed_ar1
    priors = example_priors()
    fits, backtests = fit_inflation(load_series(), priors, fat_tailed)
    print_backtests(backtests, coverage=True)
    for driver, fit in fits.items():
        save_and_report(fit, args.output, (driver, fit.model, draw_means(fit)))


if __name__ == "__main__":
    main()
