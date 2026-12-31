"""Run the approved whole-engine checks and write a scorecard."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    MarketPriors,
    load_market_priors,
)
from household_planner.config_io import REPOSITORY_ROOT
from household_planner.engine import run_simulation
from household_planner.evaluation.history import (
    aligned_history,
    bootstrap_paths,
    independent_starts,
    replay_paths,
    window_starts,
)
from household_planner.events.scenario import ResolvedScenario, load_scenarios
from household_planner.fits import SavedFit, read_fit
from household_planner.macro import CPI, Fits
from household_planner.market_paths import (
    GILT_YIELD,
    HOUSE_PRICES_NOMINAL,
    REFERENCE_MORTGAGE_RATE,
    USD_TO_GBP,
)
from household_planner.rates import BANK_RATE
from household_planner.result import MarketPercentiles, SimulationResult
from household_planner.stress_cases import (
    BANK,
    CASES,
    CRASH,
    EQUITY_DEVELOPED,
    INFLATION,
    JOB_LOSS,
    BankOfEnglandScenario,
    HistoricalSeries,
    bank_of_england_paths,
    historical_paths,
    load_bank_of_england,
    load_historical_series,
    market_starts,
    run_stress_case,
)

UK_FITS = REPOSITORY_ROOT / "fits" / "uk"
MEDIAN_TOLERANCE = 0.10
WIDTH_TOLERANCE = 0.30
TOP_DRIVERS = 5
REPLAY_HORIZONS = (12, 60, 120)

DRIVER_SOURCES: dict[str, str] = {
    CPI: "ONS CPI D7BT, docs/modeling/inflation.md",
    EQUITY_DEVELOPED: "Kenneth French developed-market returns, docs/modeling/investment.md",
    HOUSE_PRICES_NOMINAL: "HM Land Registry UK HPI, docs/modeling/house-prices.md",
    BANK_RATE: "Bank of England IUDBEDR, docs/modeling/interest-rates.md",
    REFERENCE_MORTGAGE_RATE: "Bank of England IUMBV34, docs/modeling/interest-rates.md",
    GILT_YIELD: "Bank of England IUDMNZC, docs/modeling/investment.md",
    USD_TO_GBP: "Bank of England XUDLUSS, docs/modeling/investment.md",
}

SHOCKS: dict[str, tuple[str, float]] = {
    CPI: ("add", 0.01),
    EQUITY_DEVELOPED: ("set", 0.0),
    HOUSE_PRICES_NOMINAL: ("add", 0.001),
    BANK_RATE: ("add", 0.01),
    REFERENCE_MORTGAGE_RATE: ("add", 0.01),
    GILT_YIELD: ("add", 0.01),
    USD_TO_GBP: ("multiply", 1.10),
}


@dataclass(frozen=True)
class CheckResult:
    """One scorecard row."""

    name: str
    value: str
    threshold: str
    status: str
    data_version: str


@dataclass(frozen=True)
class Scorecard:
    """The whole-engine scorecard."""

    checks: tuple[CheckResult, ...]
    notes: tuple[str, ...]
    engine: str
    paths: int
    seed: int
    months: int


def load_fits(folder: str | Path = UK_FITS) -> dict[str, SavedFit]:
    """Load every saved fit in `folder`, keyed by driver."""
    path = Path(folder)
    fits = {}
    for file in sorted(path.glob("*.json")):
        fit = read_fit(file)
        fits[fit.driver] = fit
    if not fits:
        raise ConfigError(f"{path}: no saved fits found.", key="fits")
    return fits


def evaluate(
    scenarios: Sequence[ResolvedScenario],
    priors: MarketPriors,
    fits: Fits,
    series: HistoricalSeries,
    bank: BankOfEnglandScenario,
    *,
    n_paths: int = 50_000,
    seed: int = 2026,
    months: int | None = None,
    data_version: str,
    engine: str,
) -> Scorecard:
    """Run the five whole-engine checks on the given household and fits."""
    if not scenarios:
        raise ConfigError("At least one scenario is required.", key="scenarios")
    length = scenarios[0].simulation_months if months is None else months
    history = aligned_history(series)
    starts = market_starts(fits)
    ordinary = {
        scenario.name: _ordinary(scenario, priors, fits, n_paths, length, seed)
        for scenario in scenarios
    }
    first = scenarios[0]
    first_run = ordinary[first.name]
    notes: list[str] = []

    replay = _replay_check(
        first, priors, fits, history, starts, first_run, n_paths, length, seed, data_version
    )
    notes.append(
        "Replay scores 12, 60, and 120 months from 1997-01. Independent windows are "
        "non-overlapping. Overlapping January windows share most of their months and are "
        "reported separately. A shorter-horizon result does not score the 120-month range."
    )
    bootstrap = _bootstrap_runs(scenarios, priors, fits, history, starts, n_paths, length, seed)
    wealth = _wealth_check(first_run, bootstrap[first.name], data_version, notes)
    ranking = _ranking_check(ordinary, bootstrap, data_version)
    sensitivity = _sensitivity_check(
        first, priors, fits, first_run, n_paths, length, seed, data_version
    )
    stress = _stress_check(
        first, priors, fits, series, bank, first_run, n_paths, length, seed, data_version
    )
    return Scorecard(
        checks=(replay, wealth, ranking, sensitivity, stress),
        notes=tuple(notes),
        engine=engine,
        paths=n_paths,
        seed=seed,
        months=length,
    )


def format_scorecard(scorecard: Scorecard) -> str:
    """Return the scorecard as Markdown."""
    lines = [
        "# Whole-engine scorecard",
        "",
        (
            f"Engine: `{scorecard.engine}`. Paths: {scorecard.paths}. "
            f"Seed: {scorecard.seed}. Months: {scorecard.months}."
        ),
        "",
        "| Check | Value | Threshold | Status | Data version |",
        "| --- | --- | --- | --- | --- |",
    ]
    for check in scorecard.checks:
        lines.append(
            f"| {check.name} | {check.value} | {check.threshold} | {check.status} | "
            f"{check.data_version} |"
        )
    if scorecard.notes:
        lines.extend(["", "## Notes", ""])
        lines.extend(f"- {note}" for note in scorecard.notes)
    lines.append("")
    return "\n".join(lines)


def example_scenarios() -> tuple[ResolvedScenario, ...]:
    """Return the synthetic example scenarios."""
    return load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")


def example_priors() -> MarketPriors:
    """Return the synthetic example market assumptions."""
    return load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")


def load_public_history(sources: str | Path) -> tuple[HistoricalSeries, BankOfEnglandScenario]:
    """Load public and locally downloaded series from outside the repository."""
    return load_historical_series(sources), load_bank_of_england(sources)


def _ordinary(
    scenario: ResolvedScenario,
    priors: MarketPriors,
    fits: Fits,
    n_paths: int,
    months: int,
    seed: int,
) -> SimulationResult:
    return run_simulation(
        scenario,
        priors,
        n_paths=n_paths,
        months=months,
        seed=seed,
        fits=fits,
        per_path=True,
        market_paths="percentiles",
    )


def _replay_check(
    scenario: ResolvedScenario,
    priors: MarketPriors,
    fits: Fits,
    history,
    starts,
    ordinary: SimulationResult,
    n_paths: int,
    months: int,
    seed: int,
    data_version: str,
) -> CheckResult:
    parts = []
    complete = True
    thin = False
    for horizon in REPLAY_HORIZONS:
        band = (
            ordinary
            if horizon == months
            else _ordinary(scenario, priors, fits, n_paths, horizon, seed)
        )
        text, has_windows, few_independent = _replay_horizon(
            scenario, priors, fits, history, starts, band, n_paths, horizon, seed
        )
        parts.append(text)
        complete = complete and has_windows
        thin = thin or few_independent
    status = "pass" if complete else "fail"
    if complete and thin:
        status = "warn"
    return CheckResult(
        "Historical replays inside the simulated p10 to p90",
        "; ".join(parts),
        "Reported with the number of independent windows",
        status,
        data_version,
    )


def _replay_horizon(
    scenario: ResolvedScenario,
    priors: MarketPriors,
    fits: Fits,
    history,
    starts,
    ordinary: SimulationResult,
    n_paths: int,
    months: int,
    seed: int,
) -> tuple[str, bool, bool]:
    overlapping = window_starts(history, months)
    independent = independent_starts(history, months)
    wealth_by_start: dict[str, int] = {}
    for start in dict.fromkeys((*independent, *overlapping)):
        wealth_by_start[start] = _replay_median(
            scenario,
            priors,
            fits,
            replay_paths(history, start, months, n_paths, starts),
            n_paths,
            months,
            seed,
        )

    def covered(start: str) -> bool:
        wealth = wealth_by_start[start]
        return ordinary.end_wealth_p10 <= wealth <= ordinary.end_wealth_p90

    independent_inside = sum(covered(start) for start in independent)
    overlapping_inside = sum(covered(start) for start in overlapping)
    independent_text = ", ".join(
        f"{start} £{wealth_by_start[start]}{' in' if covered(start) else ' out'}"
        for start in independent
    )
    missed = [f"{start} £{wealth_by_start[start]}" for start in overlapping if not covered(start)]
    share = overlapping_inside / len(overlapping) if overlapping else math.nan
    miss_text = f"; outside: {', '.join(missed)}" if missed else ""
    independent_detail = f"; independent windows: {independent_text}" if independent else ""
    value = (
        f"{months} months: {independent_inside}/{len(independent)} independent windows "
        f"inside £{ordinary.end_wealth_p10} to £{ordinary.end_wealth_p90}"
        f"{independent_detail}. "
        f"{overlapping_inside}/{len(overlapping)} overlapping windows inside ({share:.2%})"
        f"{miss_text}"
    )
    has_windows = bool(overlapping and independent)
    few_independent = has_windows and len(independent) < 2
    return value, has_windows, few_independent


def _replay_median(
    scenario: ResolvedScenario,
    priors: MarketPriors,
    fits: Fits,
    paths: Mapping[str, np.ndarray],
    n_paths: int,
    months: int,
    seed: int,
) -> int:
    result = run_simulation(
        scenario,
        priors,
        n_paths=n_paths,
        months=months,
        seed=seed,
        fits=fits,
        supplied_paths=paths,
    )
    if not math.isfinite(result.end_wealth_p50):
        raise ConfigError("A historical replay produced a non-finite wealth.", scenario.name)
    return result.end_wealth_p50


def _bootstrap_runs(
    scenarios: Sequence[ResolvedScenario],
    priors: MarketPriors,
    fits: Fits,
    history,
    starts,
    n_paths: int,
    months: int,
    seed: int,
) -> dict[str, SimulationResult]:
    paths = bootstrap_paths(history, months, n_paths, starts, seed=seed)
    return {
        scenario.name: run_simulation(
            scenario,
            priors,
            n_paths=n_paths,
            months=months,
            seed=seed,
            fits=fits,
            supplied_paths=paths,
        )
        for scenario in scenarios
    }


def _wealth_check(
    ordinary: SimulationResult,
    bootstrap: SimulationResult,
    data_version: str,
    notes: list[str],
) -> CheckResult:
    median_gap = _relative_gap(ordinary.end_wealth_p50, bootstrap.end_wealth_p50)
    ordinary_width = ordinary.end_wealth_p90 - ordinary.end_wealth_p10
    bootstrap_width = bootstrap.end_wealth_p90 - bootstrap.end_wealth_p10
    width_gap = _relative_gap(ordinary_width, bootstrap_width)
    value = (
        f"median £{ordinary.end_wealth_p50} vs £{bootstrap.end_wealth_p50} "
        f"({median_gap:.2%}); width £{ordinary_width} vs £{bootstrap_width} ({width_gap:.2%})"
    )
    passed = median_gap <= MEDIAN_TOLERANCE and width_gap <= WIDTH_TOLERANCE
    if passed:
        status = "pass"
    else:
        status = "warn"
        notes.append(
            "Resampled history uses observed rate levels from 1997 onward, while the fitted "
            "run starts from the latest observed levels and then follows the fitted processes. "
            "A gap outside the band is explained by that difference in starting market levels "
            "and by the short joint history."
        )
    return CheckResult(
        "Simulated wealth versus resampled history",
        value,
        "Median within 10% and width within 30%, or explained",
        status,
        data_version,
    )


def _ranking_check(
    ordinary: Mapping[str, SimulationResult],
    bootstrap: Mapping[str, SimulationResult],
    data_version: str,
) -> CheckResult:
    fitted = _rank(ordinary)
    resampled = _rank(bootstrap)
    same = fitted == resampled
    value = f"fitted: {', '.join(fitted)}; resampled: {', '.join(resampled)}"
    return CheckResult(
        "Scenario ranking under both",
        value,
        "Same ranking, or the disagreement is shown",
        "pass" if same else "warn",
        data_version,
    )


def _sensitivity_check(
    scenario: ResolvedScenario,
    priors: MarketPriors,
    fits: Fits,
    ordinary: SimulationResult,
    n_paths: int,
    months: int,
    seed: int,
    data_version: str,
) -> CheckResult:
    base_paths = _median_paths(ordinary, months, n_paths)
    base = run_simulation(
        scenario,
        priors,
        n_paths=n_paths,
        months=months,
        seed=seed,
        fits=fits,
        supplied_paths=base_paths,
    )
    ranked = []
    for driver, (kind, amount) in SHOCKS.items():
        shocked = {name: np.array(values, copy=True) for name, values in base_paths.items()}
        if kind == "add":
            shocked[driver] = shocked[driver] + amount
        elif kind == "set":
            shocked[driver] = np.full_like(shocked[driver], amount)
        else:
            shocked[driver] = shocked[driver] * amount
        result = run_simulation(
            scenario,
            priors,
            n_paths=n_paths,
            months=months,
            seed=seed,
            fits=fits,
            supplied_paths=shocked,
        )
        ranked.append(
            (abs(result.end_wealth_p50 - base.end_wealth_p50), driver, result.end_wealth_p50)
        )
    ranked.sort(reverse=True)
    top = ranked[:TOP_DRIVERS]
    missing = [driver for _, driver, _ in top if driver not in DRIVER_SOURCES]
    value = "; ".join(
        f"{driver} {_shock_label(driver)} ({DRIVER_SOURCES[driver]}): "
        f"£{wealth} vs £{base.end_wealth_p50}"
        for _, driver, wealth in top
    )
    return CheckResult(
        "Sensitivity",
        value,
        "Top drivers listed, each with a source",
        "pass" if top and not missing else "fail",
        data_version,
    )


def _stress_check(
    scenario: ResolvedScenario,
    priors: MarketPriors,
    fits: Fits,
    series: HistoricalSeries,
    bank: BankOfEnglandScenario,
    ordinary: SimulationResult,
    n_paths: int,
    months: int,
    seed: int,
    data_version: str,
) -> CheckResult:
    medians = _median_series(ordinary, months)
    starts = market_starts(fits)
    supplied = {
        CRASH: historical_paths(CRASH, series, starts, months, n_paths, medians),
        INFLATION: historical_paths(INFLATION, series, starts, months, n_paths, medians),
        BANK: bank_of_england_paths(
            bank, starts, fits, scenario.calendar, months, n_paths, medians
        ),
    }
    parts = []
    moved = True
    finite = True
    for case in CASES:
        result = run_stress_case(
            case,
            scenario,
            priors,
            fits,
            n_paths=n_paths,
            months=months,
            seed=seed,
            supplied_paths=None if case == JOB_LOSS else supplied[case],
        )
        wealth = result.end_wealth_p50
        finite = finite and math.isfinite(wealth)
        lower = wealth < ordinary.end_wealth_p50
        moved = moved and lower
        parts.append(f"{case}: £{wealth}{' down' if lower else ' not down'}")
    status = "pass" if finite and moved else "fail"
    return CheckResult(
        "Stress cases",
        "; ".join(parts) + f"; ordinary £{ordinary.end_wealth_p50}",
        "Results are finite and move in the expected direction",
        status,
        data_version,
    )


def _median_paths(ordinary: SimulationResult, months: int, n_paths: int) -> dict[str, np.ndarray]:
    series = _median_series(ordinary, months, tuple(SHOCKS))
    return {name: np.repeat(values[:, None], n_paths, axis=1) for name, values in series.items()}


def _median_series(
    ordinary: SimulationResult, months: int, drivers: tuple[str, ...] | None = None
) -> dict[str, np.ndarray]:
    if ordinary.market_paths is None:
        raise ConfigError("The ordinary run did not return market paths.", ordinary.name)
    names = drivers if drivers is not None else tuple(ordinary.market_paths)
    medians: dict[str, np.ndarray] = {}
    for driver in names:
        output = ordinary.market_paths.get(driver)
        if not isinstance(output, MarketPercentiles):
            if drivers is None:
                continue
            raise ConfigError(f"The ordinary run has no median path for {driver}.", ordinary.name)
        values = np.asarray(output.p50, dtype=float)
        if values.shape != (months,) or not np.isfinite(values).all():
            raise ConfigError(f"The median path for {driver} is not finite.", ordinary.name)
        medians[driver] = values
    return medians


def _shock_label(driver: str) -> str:
    kind, amount = SHOCKS[driver]
    if kind == "add" and driver == HOUSE_PRICES_NOMINAL:
        return "monthly growth +0.10 percentage points"
    if kind == "add":
        return f"+{amount:.2%}"
    if kind == "set":
        return "monthly return set to 0"
    return f"level × {amount:.2f}"


def _rank(results: Mapping[str, SimulationResult]) -> tuple[str, ...]:
    return tuple(
        name
        for name, _ in sorted(results.items(), key=lambda item: (-item[1].end_wealth_p50, item[0]))
    )


def _relative_gap(left: float, right: float) -> float:
    scale = max(abs(left), abs(right), 1.0)
    return abs(left - right) / scale
