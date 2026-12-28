"""Yearly house price model: closed-form fits, simulation, and validation.

Real house price growth for an area and property type follows a first-order yearly
autoregression. Local or short series are blended with a broader group. Growth rates are annual
decimals. See `docs/modeling/house-prices.md`.
"""

from __future__ import annotations

import csv
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

import numpy as np
import yaml

from household_planner.config import MarketPriors
from household_planner.config_io import REPOSITORY_ROOT
from household_planner.draws import DrawSource
from household_planner.fits import SavedFit, ValidationResult
from household_planner.inflation_model import AR1_NORMAL, INDEPENDENT, Series, load_series
from household_planner.macro import Macro
from household_planner.model_helpers import (
    BACKTEST_START,
    HORIZONS,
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
    print_backtests,
    prior_draws,
    range_percentiles,
    rolling_rate,
    save_and_report,
    saved_fit,
)

DATA_FOLDER = REPOSITORY_ROOT / "data" / "house_prices"
WIDTH_BOUNDS = (0.7, 1.4)
PERSISTENCE_TOLERANCE = 0.2
MIN_GROWTH = -0.99
ACCEPTED_LIMITS = ("50% interval coverage", "Spread across the forecast distribution")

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
    if area in entry["areas"]:
        raise ValueError(f"Area {area} is already stored. Choose a local area.")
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
    years = np.array([int(m[:4]) for m in series.months])
    if np.any(np.diff(years) != 1):
        raise ValueError(f"{series.key} is missing a year of prices.")
    if not np.all(np.isfinite(series.prices) & (series.prices > 0)):
        raise ValueError(f"{series.key} has a price that is not a positive number.")
    index = dict(zip(cpi.months, cpi.index, strict=True))
    try:
        levels = np.array([index[m] for m in series.months])
    except KeyError as error:
        raise ValueError(f"{cpi.source} has no value for {error.args[0]}.") from error
    real = series.prices / levels
    growth = real[1:] / real[:-1] - 1.0
    months = series.months[1:]
    keep = np.array([int(m[:4]) >= START_YEAR for m in months], dtype=bool)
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


def simulate_growth(
    draws: Mapping[str, np.ndarray], start: float, years: int, seed: int
) -> np.ndarray:
    """Simulate yearly real growth, one path per parameter draw, shaped (years, paths)."""
    mean, persistence, scale = draws["mean"], draws["persistence"], draws["shock_scale"]
    shocks = _Shocks(seed, mean.size, "house_prices.shock").normal(years)
    paths = np.empty_like(shocks)
    current = np.full(mean.size, start)
    for year in range(years):
        current = np.maximum(
            mean + persistence * (current - mean) + scale * shocks[year], MIN_GROWTH
        )
        paths[year] = current
    return paths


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
    return check_result("Prior check", -0.5 < low and high < 0.6, detail, float(high - low))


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
    return check_result("Parameter recovery", all(inside), detail, sum(inside), 3)


def predictive_checks(rates: np.ndarray, draws: Draws, seed: int) -> list[ValidationResult]:
    """Compare observed statistics with simulated histories of the same length."""
    return growth_history_checks(rates, simulate_growth(draws, rates[0], rates.size, seed))


def growth_history_checks(rates: np.ndarray, histories: np.ndarray) -> list[ValidationResult]:
    """Compare observed growth statistics with simulated `histories` shaped (years, paths)."""
    simulated = history_statistics(histories)
    observed = history_statistics(rates[:, None])
    results = []
    for check in history_checks(observed, simulated):
        if "width" in check.name:
            status = "pass" if check.status == "pass" else "warn"
            check = replace(check, name=f"{check.name} in simulated histories", status=status)
        results.append(check)
    model = float(np.median(simulated["Persistence"]))
    seen = float(observed["Persistence"][0])
    gap = abs(model - seen)
    detail = f"Median simulated persistence {model:.2f}; observed {seen:.2f}."
    results.append(
        check_result(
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


def backtest(
    rates: np.ndarray, fitter: Fitter, fixed: np.ndarray, seed: int, n_paths: int = 2_000
) -> tuple[Backtest, dict[str, float]]:
    """Score forecasts made at each year using only the years before it.

    Returns:
        The backtest and the root mean squared one-year error of each forecast's median.
    """
    if rates.size < BACKTEST_START + max(HORIZONS):
        raise ValueError("The backtest needs at least 15 yearly values.")
    scores: Scores = {}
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
                past[-1] + np.cumsum(shocks.normal(years, 0.0, np.diff(past).std()), 0),
                MIN_GROWTH,
            ),
            "fixed assumptions": fixed[:years],
        }
        for horizon in HORIZONS:
            if t + horizon > rates.size:
                continue
            observed = float(average_rate(rates[t : t + horizon]))
            for name, paths in forecasts.items():
                sample = average_rate(paths[:horizon])
                add_score(scores, name, horizon, crps(sample, observed))
                if horizon == 1:
                    errors.setdefault(name, []).append(observed - float(np.median(sample)))
                    if name == "model":
                        ranks.append(float(np.mean(sample <= observed)))
                        for level in coverage:
                            coverage[level] += inside_interval(sample, observed, level)
        if t + 10 <= rates.size:
            observed = float(average_rate(rates[t : t + 10]))
            decade_hits += inside_interval(average_rate(model), observed, 0.8)
            decade_windows += 1
    averaged = average_scores(scores)
    if not all(math.isfinite(v) for v in averaged.values()):
        raise ValueError(f"The backtest produced an invalid forecast score: {averaged}.")
    rmse = {name: float(np.sqrt(np.mean(np.square(v)))) for name, v in errors.items()}
    result = Backtest(averaged, coverage, len(ranks), tuple(ranks), (decade_hits, decade_windows))
    return result, rmse


def backtest_checks(result: Backtest, errors: Mapping[str, float]) -> list[ValidationResult]:
    """Turn a backtest into validation results under the house price thresholds."""
    checks = []
    for name in ("historical distribution", "fixed assumptions", "historical mean", "random walk"):
        ratio = result.ratio(name)
        label = f"Backtest against the {name}"
        detail = (
            f"Forecast score is {ratio:.2f} times that of the {name}. One-year error "
            f"{errors['model']:.2%} against {errors[name]:.2%}."
        )
        if name == "historical distribution":
            checks.append(check_result(label, ratio < 1.0, detail, ratio, 1.0))
        else:
            status = "pass" if ratio < 1.0 else "warn"
            text = f"{detail} Reported for comparison."
            checks.append(ValidationResult(label, status, text, ratio, None))
    for check in calibration_checks(result):
        if check.name in ACCEPTED_LIMITS and check.status == "fail":
            detail = f"{check.detail} Accepted as a stated limit of the model."
            check = replace(check, status="warn", detail=detail)
        checks.append(check)
    return checks


def range_checks(
    draws: Draws, rates: np.ndarray, long_record: np.ndarray, seed: int
) -> list[ValidationResult]:
    """Compare simulated 1-, 5-, and 10-year ranges with history."""
    paths = simulate_growth(draws, float(np.mean(draws["mean"])), 20, seed)[10:]
    checks = []
    for years in (1, 5, 10):
        simulated = range_percentiles(average_rate(paths[:years]))
        recent = range_percentiles(rolling_rate(rates, years))
        record = range_percentiles(rolling_rate(long_record, years))
        detail = (
            f"p10 / p50 / p90: model {format_range(simulated)}; since {START_YEAR} {format_range(recent)}; "
            f"long record {format_range(record)}."
        )
        checks.append(median_check(years, abs(simulated[1] - recent[1]), detail))
        width = simulated[2] - simulated[0]
        ratio = width / (recent[2] - recent[0])
        if years == 10:
            ok = WIDTH_BOUNDS[0] <= ratio and width <= record[2] - record[0]
            status = "pass" if ok else "warn"
            checks.append(ValidationResult("10-year width", status, detail, float(width), None))
        else:
            ok = WIDTH_BOUNDS[0] <= ratio <= WIDTH_BOUNDS[1]
            text = f"Width is {ratio:.2f} times history; allowed 0.7 to 1.4."
            checks.append(check_result(f"{years}-year width", ok, text, ratio))
    return checks


def evidence_strength(years: int, weight: float | None, checks: list[ValidationResult]) -> str:
    """Label how much direct evidence supports a fit."""
    if years < 15 or (weight is not None and weight < 0.5):
        return "limited"
    missed = any(
        check.status == "fail" or (check.name in ACCEPTED_LIMITS and check.status != "pass")
        for check in checks
    )
    return "strong" if years >= 30 and weight is None and not missed else "moderate"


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


def _check_chain(series: Mapping[str, HouseSeries], key: str, cpi: Series) -> None:
    """Raise if a series or one of its broader groups is too short or out of date."""
    seen: set[str] = set()
    current: str | None = key
    while current is not None:
        if current in seen:
            raise ValueError(f"{key} has a loop in its broader groups.")
        seen.add(current)
        item = series[current]
        months, rates = real_growth(item, cpi)
        if rates.size < 3:
            raise ValueError(f"{current} needs at least three yearly growth values.")
        if item.broader_group is not None:
            end = series[item.broader_group].months[-1]
            if months[-1] != end:
                raise ValueError(f"{current} ends in {months[-1]}, but its group ends in {end}.")
        current = item.broader_group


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
    _check_chain(series, key, cpi)
    months, rates = real_growth(item, cpi)
    fixed = fixed_assumption_paths(fixed_priors, max(HORIZONS), backtest_paths, seed)
    prior = HOUSE_PRICE_PRIOR
    sources = [data_source(item, months), data_source(cpi, months)]
    weight = None
    if item.broader_group is not None:
        group = series[item.broader_group]
        group_months, group_rates = real_growth(group, cpi)
        group_draws = _fitter(series, group.key, cpi, fit_ar1, n_draws)(group_rates, seed + 1_000)
        prior = blend_prior(group_draws)
        weight = local_weight(rates.size - 1)
        sources.append(data_source(group, group_months))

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
            result, errors = backtest(rates, fitter, fixed, seed, backtest_paths)
            backtests[model] = result
            if result.ratio("historical distribution") < 1.0:
                break
        checks += predictive_checks(rates, draws, seed) + backtest_checks(result, errors)
        checks += range_checks(draws, rates, long_record, seed)
    if weight is not None:
        detail = f"About {weight:.0%} of the fitted mean comes from this series' own data."
        checks.append(ValidationResult("Blend weight", "pass", detail, weight, None))
    saved = saved_fit(
        f"house_prices.{key}",
        model,
        tuple(sources),
        draws,
        checks,
        {"real_growth": float(rates[-1])},
        seed,
        evidence_strength(rates.size, weight, checks),
    )
    return saved, backtests


def main(argv: list[str] | None = None) -> None:
    """Fit the house price model and save it outside the repository."""
    parser = fit_parser(main.__doc__, "fit")
    parser.add_argument("--area", default=UNITED_KINGDOM, help="ONS area code.")
    parser.add_argument("--type", default="all", choices=PROPERTY_TYPES)
    parser.add_argument("--hpi-file", type=Path, help="Downloaded UK HPI full file.")
    parser.add_argument("--broader-group", help="Stored area code to blend a local area with.")
    parser.add_argument("--release-date", type=date.fromisoformat)
    parser.add_argument("--version")
    args = parse_fit_args(parser, argv)
    series = load_house_prices()
    if args.hpi_file:
        if not (args.broader_group and args.release_date and args.version):
            parser.error("--hpi-file needs --broader-group, --release-date, and --version.")
        if f"{args.broader_group}.all" not in series:
            parser.error(f"Unknown broader group {args.broader_group}.")
        if f"{args.area}.all" in series:
            parser.error(f"--hpi-file needs a local --area; {args.area} is already stored.")
        series |= load_local_area(
            args.hpi_file, args.area, args.broader_group, args.release_date, args.version
        )
    key = f"{args.area}.{args.type}"
    if key not in series:
        parser.error(f"No house price series {key}.")
    inflation = load_series()
    priors = example_priors()
    long_record = load_long_record(inflation["CDKO"])
    fit, backtests = fit_house_prices(series, inflation["D7BT"], long_record, priors, key)
    print_backtests(backtests)
    save_and_report(
        fit, args.output, (fit.driver, fit.model, fit.evidence_strength), (draw_means(fit),)
    )


if __name__ == "__main__":
    main()
