"""Correlated shocks between economic drivers and a bond yield linked to Bank Rate.

Each driver's yearly shock is the part of its yearly move that its own model does not expect.
The correlations between these shocks are fitted in closed form with a normal-inverse-Wishart
update. The gilt yield reverts toward a level that moves with Bank Rate.
See `docs/modeling/correlations.md`.
"""

from __future__ import annotations

import argparse
import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from types import ModuleType
from typing import Any, ClassVar

import numpy as np

from household_planner.calendar import MONTHS_PER_YEAR, Calendar, CalendarMonth
from household_planner.config import BOND_INDEX
from household_planner.config_io import REPOSITORY_ROOT
from household_planner.draws import DrawSource
from household_planner.fits import DataSource, FitError, SavedFit, ValidationResult, write_fit
from household_planner.house_prices import HOUSE_PRICES, MIN_GROWTH, HousePriceProcess
from household_planner.investments import (
    DEFAULT_INDEX,
    MONTHLY,
    USD_GBP,
    InvestmentProcess,
    bond_return,
)
from household_planner.rates import BANK_RATE, MORTGAGE_SPREAD, InterestRatesProcess

DRIVER = "driver_correlations"
MODEL = "normal_inverse_wishart_shocks"
CPI = "cpi"
DRIVERS = (CPI, BANK_RATE, MORTGAGE_SPREAD, HOUSE_PRICES, DEFAULT_INDEX, BOND_INDEX, USD_GBP)
"""The drivers whose shocks are correlated, in the order of the correlation matrix."""
MONTHLY_DRIVERS = (DEFAULT_INDEX, BOND_INDEX, USD_GBP)
YIELD_PARAMETERS = ("mean", "persistence", "shock_scale", "pass_through")

PRIOR_WEIGHT = 4.0
PRIOR_MEAN_WEIGHT = 1.0
RESPONSE_PRIOR = (0.10, 0.10)
MAX_PASS_THROUGH = 1.0
BANK_RATE_CENTER = 0.03
"""Bank Rate at which the linked yield reverts to its `mean`."""
CORRELATION_TOLERANCE = 0.3
BACKTEST_START = 10
HORIZONS = (1, 5)
BACKTEST_PATHS = 500
MORTGAGE_JUMP_LIMIT = (
    "Offsetting Bank Rate and mortgage spread shocks understate a rare jump in which both rise."
)

Draws = dict[str, np.ndarray]


def _models() -> tuple[ModuleType, ModuleType, ModuleType, ModuleType]:
    # The fitting modules import `macro`, which registers this process.
    from household_planner import (
        house_prices_model,
        inflation_model,
        interest_rates_model,
        investment_model,
    )

    return inflation_model, interest_rates_model, investment_model, house_prices_model


# Fitting


def fit_correlations(shocks: np.ndarray, n_draws: int, seed: int) -> np.ndarray:
    """Fit the correlation of shocks shaped (years, drivers) with a normal-inverse-Wishart update.

    Each column is scaled to unit variance. The prior treats the shocks as independent.
    An empty sample returns draws from the prior.
    """
    shocks = np.asarray(shocks, dtype=float)
    n, k = shocks.shape
    if n and (n < 3 or not np.all(np.isfinite(shocks)) or np.any(shocks.std(axis=0) == 0.0)):
        raise ValueError("Shocks must be at least three finite years that vary for every driver.")
    df0 = k + 1.0 + PRIOR_WEIGHT
    scale = np.eye(k) * PRIOR_WEIGHT
    if n:
        z = shocks / shocks.std(axis=0)
        observed = z.mean(axis=0)
        deviations = z - observed
        kappa = PRIOR_MEAN_WEIGHT + n
        scale = (
            scale
            + deviations.T @ deviations
            + PRIOR_MEAN_WEIGHT * n / kappa * np.outer(observed, observed)
        )
    covariance = _models()[2].Noise(seed, n_draws).inverse_wishart(df0 + n, scale)
    sd = np.sqrt(np.diagonal(covariance, axis1=1, axis2=2))
    correlation = covariance / (sd[:, :, None] * sd[:, None, :])
    index = np.arange(k)
    correlation[:, index, index] = 1.0
    return correlation


def fit_linked_yield(yields: np.ndarray, bank: np.ndarray, n_draws: int, seed: int) -> Draws:
    """Fit a yearly mean-reverting yield whose level moves with Bank Rate in the same year."""
    _, rates, investments, _ = _models()
    yields, bank = np.asarray(yields, dtype=float), np.asarray(bank, dtype=float)
    if yields.shape != bank.shape:
        raise ValueError("The linked yield needs one Bank Rate for each yield.")
    bond = investments.BOND_PRIOR
    prior = rates.Prior(
        bond.mean, bond.mean_sd, bond.persistence, bond.persistence_sd, bond.shock_sd
    )
    centered = yields - prior.mean
    design = np.column_stack(
        [np.ones(max(yields.size - 1, 0)), centered[:-1], bank[1:] - BANK_RATE_CENTER]
    )
    prior_mean = np.array([0.0, prior.persistence, RESPONSE_PRIOR[0]])
    prior_sd = np.array(
        [prior.mean_sd * (1.0 - prior.persistence), prior.persistence_sd, RESPONSE_PRIOR[1]]
    )
    noise = rates._Noise(seed, "linked_yield")
    kept: list[np.ndarray] = []
    count = 0
    while count < n_draws:
        coef, scale = rates._posterior(
            design, centered[1:], prior_mean, prior_sd, prior, n_draws, noise
        )
        persistence, response = coef[:, 1], coef[:, 2]
        ok = (persistence >= 0.0) & (persistence <= investments.MAX_PERSISTENCE)
        ok &= (response >= 0.0) & (response <= MAX_PASS_THROUGH * (1.0 - persistence))
        if not ok.any():
            raise ValueError("No stationary yield linked to Bank Rate fits these values.")
        kept.append(np.column_stack([coef[ok], scale[ok]]))
        count += int(ok.sum())
    offset, persistence, response, scale = np.concatenate(kept)[:n_draws].T
    return {
        "mean": prior.mean + offset / (1.0 - persistence),
        "persistence": persistence,
        "shock_scale": scale,
        "pass_through": response / (1.0 - persistence),
    }


def yield_level(parameters: Mapping[str, Any], bank: Any) -> np.ndarray:
    """Return the level the linked yield reverts to at this Bank Rate."""
    return parameters["mean"] + parameters["pass_through"] * (bank - BANK_RATE_CENTER)


def next_yield(draws: Mapping[str, Any], previous: Any, bank: Any, shock: Any = 0.0) -> np.ndarray:
    """Return next year's linked yield."""
    level = yield_level(draws, bank)
    return level + draws["persistence"] * (previous - level) + draws["shock_scale"] * shock


def linked_yield_paths(
    draws: Mapping[str, np.ndarray], start: Any, bank: np.ndarray, shocks: np.ndarray
) -> np.ndarray:
    """Simulate monthly linked yields from yearly Bank Rates and monthly shocks."""
    persistence = draws["persistence"]
    monthly = persistence ** (1.0 / MONTHS_PER_YEAR)
    spread = (1.0 - persistence**2) / np.maximum(1.0 - monthly**2, 1e-12)
    scale = draws["shock_scale"] / np.sqrt(spread)
    current = np.broadcast_to(np.asarray(start, dtype=float), persistence.shape)
    paths = np.empty(shocks.shape)
    for month, shock in enumerate(shocks):
        level = yield_level(draws, bank[month // MONTHS_PER_YEAR])
        current = level + monthly * (current - level) + scale * shock
        paths[month] = current
    return paths


# Shocks


def joint_shocks(root: np.ndarray, raw: np.ndarray) -> np.ndarray:
    """Correlate independent shocks shaped (paths, drivers) with a Cholesky factor."""
    return np.einsum("pij,pj->pi", root, raw)


def monthly_shocks(yearly: np.ndarray, raw: np.ndarray) -> np.ndarray:
    """Spread a yearly shock over 12 monthly shocks shaped (12, paths).

    Each monthly shock has unit variance and is independent of the other months. Their sum
    divided by the square root of 12 equals `yearly`.
    """
    return yearly / MONTHLY + raw - raw.mean(axis=0)


class YearShocks:
    """Draws the correlated shocks of one year for each path.

    The monthly drivers' shocks within a month share the same correlations as their yearly
    shocks.
    """

    def __init__(self, correlation: np.ndarray) -> None:
        self._root = np.linalg.cholesky(correlation)
        self._index = [DRIVERS.index(name) for name in MONTHLY_DRIVERS]
        self._monthly_root = np.linalg.cholesky(correlation[:, self._index][:, :, self._index])

    def draw(
        self, raw: np.ndarray, monthly_raw: np.ndarray
    ) -> tuple[np.ndarray, dict[str, np.ndarray]]:
        """Return yearly shocks (paths, drivers) and each monthly driver's (12, paths) shocks.

        `raw` is shaped (paths, drivers) and `monthly_raw` (12, paths, monthly drivers).
        """
        joint = joint_shocks(self._root, raw)
        within = np.einsum("pij,mpj->mpi", self._monthly_root, monthly_raw)
        monthly = {
            name: monthly_shocks(joint[:, i], within[..., j])
            for j, (name, i) in enumerate(zip(MONTHLY_DRIVERS, self._index, strict=True))
        }
        return joint, monthly


def _noise_year(shocks: YearShocks, noise: Any) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    raw = noise.normal(len(DRIVERS)).T
    count = len(MONTHLY_DRIVERS)
    monthly_raw = noise.normal(MONTHS_PER_YEAR * count).reshape(MONTHS_PER_YEAR, count, -1)
    return shocks.draw(raw, monthly_raw.transpose(0, 2, 1))


# History


@dataclass(frozen=True)
class History:
    """Overlapping yearly histories of the drivers.

    Attributes:
        months: The month that ends each year.
        yearly: Yearly values by driver. CPI, Bank Rate, the mortgage spread, real house price
            growth, and the gilt yield under `bond_returns` are annual decimals. Equity and
            USD/GBP are log changes over the year.
        monthly: Monthly log changes of equity and USD/GBP and monthly gilt yields, shaped
            (years, 12).
        earlier: Monthly equity and USD/GBP log changes before the first year.
        anchor: Prior mean of the equity log return.
        sources: Provenance of each driver's data, in the order of `DRIVERS`.
    """

    months: tuple[str, ...]
    yearly: Mapping[str, np.ndarray]
    monthly: Mapping[str, np.ndarray]
    earlier: Mapping[str, np.ndarray]
    anchor: float
    sources: tuple[DataSource, ...]

    def __post_init__(self) -> None:
        years = len(self.months)
        for name in DRIVERS:
            values = np.asarray(self.yearly[name], dtype=float)
            if values.shape != (years,) or not np.all(np.isfinite(values)):
                raise ValueError(f"{name} needs one finite value for each year.")
        for name in MONTHLY_DRIVERS:
            if np.shape(self.monthly[name]) != (years, MONTHS_PER_YEAR):
                raise ValueError(f"{name} needs 12 monthly values for each year.")
        if years < 4:
            raise ValueError("The overlapping history needs at least four years.")

    def until(self, years: int) -> History:
        """Return the first `years` of the history."""
        return replace(
            self,
            months=self.months[:years],
            yearly={k: v[:years] for k, v in self.yearly.items()},
            monthly={k: v[:years] for k, v in self.monthly.items()},
        )

    def logs(self, name: str) -> np.ndarray:
        """Return every monthly log change of equity or USD/GBP up to the end."""
        return np.concatenate([self.earlier[name], self.monthly[name].ravel()])


def fit_drivers(history: History, n_draws: int, seed: int) -> dict[str, Draws]:
    """Fit each driver's own model on the overlapping history."""
    inflation, rates, investments, houses = _models()
    y = history.yearly
    prior = replace(investments.EQUITY_PRIOR, mean=history.anchor)
    equity = investments.fit_equity(history.logs(DEFAULT_INDEX)[:, None], prior, n_draws, seed + 4)
    return {
        CPI: inflation.fit_ar1(y[CPI], inflation.CPI_PRIOR, n_draws, seed),
        BANK_RATE: rates.fit_rate(
            y[BANK_RATE],
            rates.BANK_RATE_PRIOR,
            n_draws,
            seed + 1,
            rates.INFLATION_LINKED,
            rates.INFLATION_LINK,
            y[CPI],
        ),
        MORTGAGE_SPREAD: rates.fit_rate(
            y[MORTGAGE_SPREAD], rates.MORTGAGE_SPREAD_PRIOR, n_draws, seed + 2
        ),
        HOUSE_PRICES: inflation.fit_ar1(
            y[HOUSE_PRICES], houses.HOUSE_PRICE_PRIOR, n_draws, seed + 3
        ),
        DEFAULT_INDEX: investments._column(equity, 0),
        BOND_INDEX: fit_linked_yield(y[BOND_INDEX], y[BANK_RATE], n_draws, seed + 5),
        USD_GBP: investments.fit_exchange_rate(
            history.logs(USD_GBP), investments.FX_PRIOR, n_draws, seed + 6
        ),
    }


def historical_shocks(history: History, drivers: Mapping[str, Draws]) -> np.ndarray:
    """Return each year's shocks after the first, shaped (years - 1, drivers)."""
    _, rates, _, _ = _models()
    y = history.yearly
    columns = []
    for name in DRIVERS:
        p = {key: float(np.mean(value)) for key, value in drivers[name].items()}
        values = y[name]
        if name in (DEFAULT_INDEX, USD_GBP):
            expected = p["mean"]
        elif name == BOND_INDEX:
            expected = next_yield(p, values[:-1], y[BANK_RATE][1:])
        else:
            expected = rates.next_rate(p, values[:-1], 0.0, y[CPI][1:])
        columns.append(values[1:] - expected)
    return np.column_stack(columns)


# Simulation for validation


def simulate(
    drivers: Mapping[str, Draws],
    correlation: np.ndarray,
    start: Mapping[str, Any],
    years: int,
    seed: int,
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
    """Simulate the drivers together from `start`.

    Returns yearly values shaped (years, paths) and monthly log changes shaped
    (12 * years, paths). The mortgage spread is returned as the mortgage rate.
    """
    _, rates, investments, _ = _models()
    n_paths = correlation.shape[0]
    noise = investments.Noise(seed, n_paths)
    drawer = YearShocks(correlation)
    yearly_shocks = np.empty((years, n_paths, len(DRIVERS)))
    monthly = {name: np.empty((MONTHS_PER_YEAR * years, n_paths)) for name in MONTHLY_DRIVERS}
    for year in range(years):
        yearly_shocks[year], spread = _noise_year(drawer, noise)
        span = slice(MONTHS_PER_YEAR * year, MONTHS_PER_YEAR * (year + 1))
        for name in MONTHLY_DRIVERS:
            monthly[name][span] = spread[name]
    shock = {name: yearly_shocks[..., i] for i, name in enumerate(DRIVERS)}
    out: dict[str, np.ndarray] = {}
    out[CPI] = rates.simulate(drivers[CPI], start[CPI], shock[CPI])
    out[BANK_RATE] = rates.bank_rate(
        rates.simulate(drivers[BANK_RATE], start[BANK_RATE], shock[BANK_RATE], out[CPI])
    )
    spread = rates.simulate(
        drivers[MORTGAGE_SPREAD], start[MORTGAGE_SPREAD], shock[MORTGAGE_SPREAD]
    )
    out[MORTGAGE_SPREAD] = rates.mortgage_rate(out[BANK_RATE], spread)
    out[HOUSE_PRICES] = np.maximum(
        rates.simulate(drivers[HOUSE_PRICES], start[HOUSE_PRICES], shock[HOUSE_PRICES]), MIN_GROWTH
    )
    logs = {
        name: investments.log_returns(drivers[name], monthly[name])
        for name in (DEFAULT_INDEX, USD_GBP)
    }
    yields = linked_yield_paths(
        drivers[BOND_INDEX], start[BOND_INDEX], out[BANK_RATE], monthly[BOND_INDEX]
    )
    before = np.concatenate([np.broadcast_to(start[BOND_INDEX], (n_paths,))[None], yields[:-1]])
    returns = bond_return(before, yields, investments.BOND_DURATION)
    logs[BOND_INDEX] = np.log1p(np.maximum(returns, -0.99))
    for name in MONTHLY_DRIVERS:
        out[name] = np.expm1(logs[name].reshape(years, MONTHS_PER_YEAR, n_paths).sum(axis=1))
    return out, logs


def observed(history: History) -> np.ndarray:
    """Return the observed yearly drivers shaped (years - 1, drivers) as `simulate` does."""
    _, rates, investments, _ = _models()
    y = history.yearly
    gilt = np.concatenate([y[BOND_INDEX][:-1, None], history.monthly[BOND_INDEX][1:]], axis=1)
    bonds = np.log1p(bond_return(gilt[:, :-1], gilt[:, 1:], investments.BOND_DURATION)).sum(axis=1)
    return np.column_stack(
        [
            y[CPI][1:],
            y[BANK_RATE][1:],
            rates.mortgage_rate(y[BANK_RATE][1:], y[MORTGAGE_SPREAD][1:]),
            y[HOUSE_PRICES][1:],
            np.expm1(y[DEFAULT_INDEX][1:]),
            np.expm1(bonds),
            np.expm1(y[USD_GBP][1:]),
        ]
    )


def _average(values: np.ndarray) -> np.ndarray:
    """Average drivers over the years on the first axis."""
    out = values.mean(axis=0)
    for name in (CPI, HOUSE_PRICES, *MONTHLY_DRIVERS):
        i = DRIVERS.index(name)
        out[..., i] = np.expm1(np.log1p(values[..., i]).mean(axis=0))
    return out


def energy_score(samples: np.ndarray, outcome: np.ndarray) -> float:
    """Return the energy score of joint samples shaped (samples, drivers). Lower is better."""
    samples = np.asarray(samples, dtype=float)
    distance = np.linalg.norm(samples - outcome, axis=1).mean()
    squares = (samples**2).sum(axis=1)
    pairs = np.maximum(squares[:, None] + squares[None, :] - 2.0 * samples @ samples.T, 0.0)
    return float(distance - 0.5 * np.sqrt(pairs).mean())


def _start(history: History, year: int) -> dict[str, float]:
    return {name: float(history.yearly[name][year]) for name in DRIVERS}


def backtest(history: History, seed: int, n_paths: int = BACKTEST_PATHS) -> dict[str, float]:
    """Score joint forecasts made each year from only the years before it.

    Returns the average energy score of the correlated model, the same model with independent
    shocks, and resampled historical years, and the bond forecast scores.
    """
    inflation, _, investments, _ = _models()
    actual = observed(history)
    scores: dict[str, dict[int, list[float]]] = {}
    bond_index = DRIVERS.index(BOND_INDEX)
    for t in range(BACKTEST_START, len(history.months)):
        past = history.until(t)
        drivers = fit_drivers(past, n_paths, seed + t)
        correlation = fit_correlations(historical_shocks(past, drivers), n_paths, seed + t)
        years = min(max(HORIZONS), len(history.months) - t)
        start = _start(history, t - 1)
        independent = np.broadcast_to(np.eye(len(DRIVERS)), correlation.shape)
        forecasts = {}
        for name, matrix in (("model", correlation), ("independent", independent)):
            paths, _ = simulate(drivers, matrix, start, years, seed + 100 + t)
            forecasts[name] = np.stack([paths[d] for d in DRIVERS], axis=-1)
        known = actual[: t - 1]
        picks = (investments.Noise(seed + t, n_paths).uniform(years) * known.shape[0]).astype(int)
        forecasts["historical distribution"] = known[picks]
        scale = known.std(axis=0)
        plain = investments.fit_yield(
            past.yearly[BOND_INDEX], investments.BOND_PRIOR, n_paths, seed + t
        )
        noise = investments.Noise(seed + 200 + t, n_paths)
        yields = investments.yield_paths(
            plain, start[BOND_INDEX], noise.normal(MONTHS_PER_YEAR * years)
        )
        unlinked = np.log1p(investments.bond_returns(start[BOND_INDEX], yields))
        for horizon in HORIZONS:
            if horizon > years:
                continue
            outcome = _average(actual[t - 1 : t - 1 + horizon])
            for name, paths in forecasts.items():
                sample = _average(paths[:horizon])
                score = energy_score(sample / scale, outcome / scale)
                scores.setdefault(name, {}).setdefault(horizon, []).append(score)
                bond = inflation.crps(sample[:, bond_index], float(outcome[bond_index]))
                scores.setdefault(f"bond {name}", {}).setdefault(horizon, []).append(bond)
            sample = investments.annualized(unlinked[: MONTHS_PER_YEAR * horizon])
            bond = inflation.crps(sample, float(outcome[bond_index]))
            scores.setdefault("bond unlinked", {}).setdefault(horizon, []).append(bond)
    return {name: float(np.mean([np.mean(v) for v in by.values()])) for name, by in scores.items()}


# Validation


def _check(
    name: str, ok: bool, detail: str, value: float, threshold: float | None = None
) -> ValidationResult:
    return ValidationResult(name, "pass" if ok else "fail", detail, float(value), threshold)


def _info(name: str, detail: str, value: float) -> ValidationResult:
    return ValidationResult(name, "pass", f"{detail} For information only.", float(value), None)


def correlation_checks(history: np.ndarray, simulated: np.ndarray) -> list[ValidationResult]:
    """Check that each simulated correlation has history's sign and is within 0.3 of it."""
    checks = []
    for i, first in enumerate(DRIVERS):
        for j in range(i + 1, len(DRIVERS)):
            seen, model = float(history[i, j]), float(simulated[i, j])
            ok = np.sign(seen) == np.sign(model) and abs(seen - model) <= CORRELATION_TOLERANCE
            detail = f"Simulated {model:.2f}; observed {seen:.2f}."
            name = f"Correlation of {first} and {DRIVERS[j]}"
            checks.append(_check(name, ok, detail, model, seen))
    return checks


def _simulated_correlation(correlation: np.ndarray, years: int, seed: int) -> np.ndarray:
    """Measure the correlation of yearly shocks drawn as the engine draws them."""
    noise = _models()[2].Noise(seed, correlation.shape[0])
    drawer = YearShocks(correlation)
    rows = []
    for _ in range(years):
        shocks, spread = _noise_year(drawer, noise)
        for name in MONTHLY_DRIVERS:
            shocks[:, DRIVERS.index(name)] = spread[name].sum(axis=0) / MONTHLY
        rows.append(shocks)
    return np.corrcoef(np.concatenate(rows), rowvar=False)


def prior_check(seed: int) -> ValidationResult:
    """Report the correlations and yield pass-through the priors allow before fitting."""
    k = len(DRIVERS)
    prior = fit_correlations(np.empty((0, k)), 4_000, seed)
    pairs = prior[:, *np.triu_indices(k, 1)]
    low, high = np.percentile(pairs, [2.5, 97.5])
    empty = np.empty(0)
    linked = fit_linked_yield(empty, empty, 4_000, seed)
    share_low, share_high = np.percentile(linked["pass_through"], [2.5, 97.5])
    detail = (
        f"Before fitting, 95% of correlations lie between {low:.2f} and {high:.2f}, and 95% of "
        f"yield pass-throughs between {share_low:.2f} and {share_high:.2f}."
    )
    return _check("Prior check", low < 0.0 < high, detail, float(high - low))


def recovery_check(seed: int) -> ValidationResult:
    """Check that a known correlation is recovered from synthetic shocks."""
    noise = _models()[2].Noise(seed, 200)
    a, b = noise.normal(2)
    a = (a - a.mean()) / a.std()
    b = b - b.mean()
    b = b - a * (a @ b) / a.size
    b = b / b.std()
    shocks = np.column_stack([a, 0.5 * a + math.sqrt(0.75) * b])
    low, high = np.percentile(fit_correlations(shocks, 2_000, seed)[:, 0, 1], [5, 95])
    detail = f"A known correlation of 0.50 gives a 90% interval of {low:.2f} to {high:.2f}."
    return _check("Parameter recovery", low <= 0.5 <= high, detail, float((low + high) / 2), 0.5)


def bond_checks(
    history: History,
    drivers: Mapping[str, Draws],
    correlation: np.ndarray,
    record: Mapping[int, np.ndarray],
    seed: int,
) -> list[ValidationResult]:
    """Validate the bond returns that the linked yield produces."""
    investments = _models()[2]
    y = history.yearly
    years = len(history.months) - 1
    _, logs = simulate(drivers, correlation, _start(history, 0), years, seed)
    gilt = np.concatenate([y[BOND_INDEX][:1], history.monthly[BOND_INDEX][1:].ravel()])
    seen = np.log1p(bond_return(gilt[:-1], gilt[1:], investments.BOND_DURATION))
    checks = investments.predictive_checks(seen, logs[BOND_INDEX])
    n_paths = correlation.shape[0]
    picks = (investments.Noise(seed + 1, n_paths).uniform(1)[0] * years).astype(int)
    start = {name: y[name][picks] for name in DRIVERS}
    _, future = simulate(drivers, correlation, start, 10, seed + 2)
    checks += investments.range_checks(
        seen, future[BOND_INDEX], record, investments.ANCHOR_INFLATION
    )
    checks = investments.accept_limits(checks, investments.BOND_AR1, "bond")
    since = f"since {history.months[0][:4]}"
    return [
        replace(c, name=f"Bond: {c.name}", detail=c.detail.replace("since 1990", since))
        for c in checks
    ]


def _history_checks(
    observed: np.ndarray, simulated: np.ndarray, statistics: Any
) -> list[ValidationResult]:
    """Check that observed statistics fall inside simulated histories of the same length."""
    stats = statistics(simulated)
    checks = []
    for name, value in statistics(observed[:, None]).items():
        low, high = np.percentile(stats[name], [2.5, 97.5])
        value = float(value[0])
        detail = f"Observed {value:.4f}; 95% of simulated histories {low:.4f} to {high:.4f}."
        checks.append(_check(name, low <= value <= high, detail, value))
    return checks


def _house_checks(observed: np.ndarray, simulated: np.ndarray) -> list[ValidationResult]:
    """Apply the house price model's simulated-history checks to joint histories."""
    houses = _models()[3]
    checks = []
    for check in _history_checks(observed, simulated, houses.history_statistics):
        if "width" in check.name:
            status = "pass" if check.status == "pass" else "warn"
            check = replace(check, name=f"{check.name} in simulated histories", status=status)
        checks.append(check)
    model = float(np.median(houses.history_statistics(simulated)["Persistence"]))
    seen = float(houses.history_statistics(observed[:, None])["Persistence"][0])
    gap = abs(model - seen)
    detail = f"Median simulated persistence {model:.2f}; observed {seen:.2f}."
    limit = houses.PERSISTENCE_TOLERANCE
    checks.append(_check("Persistence against history", gap <= limit, detail, gap, limit))
    return checks


def driver_checks(
    history: History, drivers: Mapping[str, Draws], correlation: np.ndarray, seed: int
) -> list[ValidationResult]:
    """Apply each driver's simulated-history checks to histories simulated together."""
    inflation, rates, investments, _ = _models()
    y = history.yearly
    years = len(history.months)
    paths, logs = simulate(drivers, correlation, _start(history, 0), years, seed)
    n_paths = correlation.shape[0]

    def led(start: float, values: np.ndarray) -> np.ndarray:
        return np.vstack([np.full(n_paths, start), values[:-1]])

    mortgage = rates.mortgage_rate(y[BANK_RATE], y[MORTGAGE_SPREAD])
    found = {
        "CPI": _history_checks(y[CPI], paths[CPI], inflation.history_statistics),
        "Bank Rate": rates.predictive_checks(y[BANK_RATE], led(y[BANK_RATE][0], paths[BANK_RATE])),
        "Mortgage rate": rates.predictive_checks(
            mortgage, led(mortgage[0], paths[MORTGAGE_SPREAD])
        ),
        "House prices": _house_checks(y[HOUSE_PRICES], paths[HOUSE_PRICES]),
    }
    for label, name, model in (
        ("Equity", DEFAULT_INDEX, investments.EQUITY_NORMAL),
        ("USD/GBP", USD_GBP, investments.FX_WALK),
    ):
        checks = investments.predictive_checks(history.monthly[name].ravel(), logs[name])
        found[label] = investments.accept_limits(checks, model, label)
    jumps = np.abs(np.diff(led(mortgage[0], paths[MORTGAGE_SPREAD]), axis=0)).max(axis=0)
    rare = np.abs(np.diff(mortgage)).max() > np.percentile(jumps, 97.5)
    found["Mortgage rate"] = [
        investments._accepted(check, MORTGAGE_JUMP_LIMIT)
        if rare and check.name == "Largest yearly jump"
        else check
        for check in found["Mortgage rate"]
    ]
    return [
        replace(check, name=f"{label}: {check.name}")
        for label, results in found.items()
        for check in results
    ]


def level_check(
    history: History, drivers: Mapping[str, Draws], correlation: np.ndarray, seed: int
) -> ValidationResult:
    """Report how closely the simulated drivers' own correlations match history."""
    seen = observed(history)
    paths, _ = simulate(drivers, correlation, _start(history, 0), seen.shape[0], seed)
    values = np.stack([paths[name] for name in DRIVERS], axis=-1)
    values = values - values.mean(axis=0)
    covariance = np.einsum("tpi,tpj->pij", values, values)
    sd = np.maximum(np.sqrt(np.diagonal(covariance, axis1=1, axis2=2)), 1e-12)
    model = (covariance / (sd[:, :, None] * sd[:, None, :])).mean(axis=0)
    checks = correlation_checks(np.corrcoef(seen, rowvar=False), model)
    missed = [
        c.name.removeprefix("Correlation of ").replace(MORTGAGE_SPREAD, "mortgage_rate")
        for c in checks
        if c.status == "fail"
    ]
    detail = (
        f"{len(checks) - len(missed)} of {len(checks)} correlations between the yearly drivers "
        f"themselves match history. Missed: {'; '.join(missed) or 'none'}."
    )
    return _info("Correlations between the drivers themselves", detail, len(checks) - len(missed))


def fit_driver_correlations(
    history: History,
    record: Mapping[int, np.ndarray],
    n_draws: int = 4_000,
    seed: int = 2026,
    backtest_paths: int = BACKTEST_PATHS,
) -> tuple[SavedFit, dict[str, float]]:
    """Fit and validate the correlations between drivers' shocks and the linked yield."""
    if len(history.months) < BACKTEST_START + max(HORIZONS):
        raise ValueError(
            f"A backtest needs at least {BACKTEST_START + max(HORIZONS)} years of history."
        )
    drivers = fit_drivers(history, n_draws, seed)
    shocks = historical_shocks(history, drivers)
    correlation = fit_correlations(shocks, n_draws, seed + 7)
    checks = [prior_check(seed), recovery_check(seed)]
    checks += correlation_checks(
        np.corrcoef(shocks, rowvar=False),
        _simulated_correlation(correlation, shocks.shape[0], seed + 8),
    )
    scores = backtest(history, seed + 1_000, backtest_paths)
    ratio = scores["model"] / scores["historical distribution"]
    detail = f"Joint energy score is {ratio:.3f} times that of the historical distribution."
    name = "Joint score against the historical distribution"
    checks.append(_check(name, ratio <= 1.0, detail, ratio, 1.0))
    ratio = scores["model"] / scores["independent"]
    detail = f"Joint energy score is {ratio:.3f} times that with independent shocks."
    checks.append(_info("Joint score against independent shocks", detail, ratio))
    checks.append(level_check(history, drivers, correlation, seed + 10))
    ratio = scores["bond model"] / scores["bond historical distribution"]
    detail = f"Bond forecast score is {ratio:.3f} times that of the historical distribution."
    name = "Bond: Backtest against the historical distribution"
    checks.append(_check(name, ratio < 1.0, detail, ratio, 1.0))
    ratio = scores["bond model"] / scores["bond unlinked"]
    detail = f"Bond forecast score is {ratio:.3f} times that of a yield without Bank Rate."
    checks.append(_info("Bond: Backtest against an unlinked yield", detail, ratio))
    checks += bond_checks(history, drivers, correlation, record, seed + 9)
    checks += driver_checks(history, drivers, correlation, seed + 11)
    draws = {"correlation": correlation} | {
        f"yield_{name}": drivers[BOND_INDEX][name] for name in YIELD_PARAMETERS
    }
    years = shocks.shape[0]
    failed = any(c.status == "fail" or "Accepted limit:" in c.detail for c in checks)
    strength = "limited" if years < 15 else "strong" if years >= 30 and not failed else "moderate"
    fit = SavedFit(
        driver=DRIVER,
        model=MODEL,
        data=history.sources,
        seed=seed,
        diagnostics=None,
        draws=draws,
        evidence_strength=strength,
        validation=tuple(checks),
        initial_state={},
    )
    return fit, scores


# Engine


def _check_fit(fit: SavedFit) -> None:
    where = f"fit '{fit.driver}'"
    if fit.model != MODEL:
        raise FitError(f"{where}: model must be {MODEL}.")
    k = len(DRIVERS)
    matrix = fit.draws.get("correlation")
    if matrix is None or matrix.shape[1:] != (k, k):
        raise FitError(f"{where}: draws.correlation must hold one {k}x{k} matrix per draw.")
    diagonal = np.diagonal(matrix, axis1=1, axis2=2)
    if not (np.allclose(diagonal, 1.0) and np.allclose(matrix, matrix.transpose(0, 2, 1))):
        raise FitError(f"{where}: draws.correlation must hold correlation matrices.")
    if np.any(np.linalg.eigvalsh(matrix)[:, 0] <= 0.0):
        raise FitError(f"{where}: draws.correlation matrices must be positive definite.")
    for name in YIELD_PARAMETERS:
        values = fit.draws.get(f"yield_{name}")
        if values is None or values.ndim != 1:
            raise FitError(f"{where}: draws.yield_{name} must hold one value per draw.")
    persistence = fit.draws["yield_persistence"]
    if np.any((persistence < 0.0) | (persistence >= 1.0)):
        raise FitError(f"{where}: draws.yield_persistence must be at least 0 and below 1.")
    if np.any(fit.draws["yield_shock_scale"] < 0.0):
        raise FitError(f"{where}: draws.yield_shock_scale must be 0 or more.")
    share = fit.draws["yield_pass_through"]
    if np.any((share < 0.0) | (share > MAX_PASS_THROUGH)):
        raise FitError(f"{where}: draws.yield_pass_through must be between 0 and 1.")


class CorrelatedDraws(DrawSource):
    """A run's draws in which the shocks of `DRIVERS` are correlated within each year."""

    def __init__(
        self, draws: DrawSource, correlation: np.ndarray, sources: Mapping[str, str]
    ) -> None:
        super().__init__(draws._seed, draws._n_paths)
        self._clock = draws._clock
        self._years = DrawSource(draws._seed, draws._n_paths)
        self._drawer = YearShocks(correlation)
        self._sources = dict(sources)
        self._year = -1
        self._shocks: dict[str, np.ndarray] = {}

    def _draw_year(self, year: int) -> None:
        first = year * MONTHS_PER_YEAR
        self._years.set_month(first)
        raw = np.stack(
            [self._years.normal(f"macro.{DRIVER}.{name}", 0.0, 1.0) for name in DRIVERS], axis=-1
        )
        months = []
        for offset in range(MONTHS_PER_YEAR):
            self._years.set_month(first + offset)
            months.append(
                np.stack(
                    [self._years.normal(f"macro.{n}.shock", 0.0, 1.0) for n in MONTHLY_DRIVERS],
                    axis=-1,
                )
            )
        joint, spread = self._drawer.draw(raw, np.array(months))
        self._shocks = {name: joint[:, i] for i, name in enumerate(DRIVERS)} | spread
        self._year = year

    def normal(self, source: str, mean: float, std: float) -> np.ndarray:
        """Draw normal values, correlating the shocks of the linked drivers."""
        name = self._sources.get(source)
        if name is None:
            return super().normal(source, mean, std)
        year, offset = divmod(self.month, MONTHS_PER_YEAR)
        if year != self._year:
            self._draw_year(year)
        shocks = self._shocks[name]
        return mean + std * (shocks[offset] if name in MONTHLY_DRIVERS else shocks)


class CorrelationProcess:
    """Correlated driver shocks and the Bank Rate link of the bond yield from one saved fit."""

    name: ClassVar[str] = DRIVER
    drivers: ClassVar[tuple[str, ...]] = (DRIVER,)

    def __init__(self, fits: Mapping[str, SavedFit], draws: DrawSource, calendar: Calendar) -> None:
        del calendar
        fit = fits[DRIVER]
        _check_fit(fit)
        houses = [d for d in fits if d.startswith(HousePriceProcess.driver_prefix)]
        needed = [*DRIVERS[:3], *MONTHLY_DRIVERS]
        missing = [d for d in needed if d not in fits] + ([] if houses else [HOUSE_PRICES])
        if missing:
            raise FitError(f"The {DRIVER} fit also needs {', '.join(missing)}.")
        linked = {f"macro.{d}.shock": d for d in needed}
        linked |= {f"macro.{d}.shock": HOUSE_PRICES for d in houses}
        for d in (*needed, *houses):
            if "tail_df" in fits[d].draws:
                raise FitError(f"fit '{d}': {DRIVER} needs normal shocks.")
        index = (draws.random(f"macro.{DRIVER}.parameters") * fit.draw_count).astype(int)
        self.correlation = fit.draws["correlation"][index]
        self.linked_yield = {n: fit.draws[f"yield_{n}"][index] for n in YIELD_PARAMETERS}
        self.draws = CorrelatedDraws(draws, self.correlation, linked)

    def link(self, processes: Mapping[str, Any]) -> None:
        """Drive the investment process's bond yield from the interest rate process."""
        investments: InvestmentProcess = processes[InvestmentProcess.name]
        investments.follow_rates(processes[InterestRatesProcess.name], self.linked_yield)


# Data


def _shift(month: str, offset: int) -> str:
    index = int(month[:4]) * MONTHS_PER_YEAR + int(month[5:]) - 1 + offset
    return f"{index // MONTHS_PER_YEAR}-{index % MONTHS_PER_YEAR + 1:02d}"


def _source(item: Any, months: tuple[str, ...]) -> DataSource:
    start, end = (CalendarMonth(*map(int, m.split("-"))) for m in (months[0], months[-1]))
    release: date = item.release_date
    return DataSource(item.source, start, end, release, item.version, len(months))


def load_history(folder: Path) -> tuple[History, dict[int, np.ndarray]]:
    """Load the overlapping driver histories and the long record of bond returns.

    `folder` holds the locally downloaded investment series.
    """
    inflation, rates, investments, houses = _models()
    local = investments._metadata()["local"]

    def path(name: str) -> Path:
        return folder / local[name]["file"]

    cpi = inflation.load_series()["D7BT"]
    quoted = rates.load_rates()
    bank, mortgage = quoted[rates.BANK_RATE_SERIES], quoted[rates.MORTGAGE_SERIES[75]]
    house = houses.load_house_prices()[f"{houses.UNITED_KINGDOM}.all"]
    entry = local["developed"]
    equity = investments.load_french(path("developed"), entry["columns"], entry["source"])
    equity = equity.since(investments.START_MONTH)
    fx = investments.load_exchange_rate(path("usd_gbp"), local["usd_gbp"]["source"])
    fx_part, fx_levels = investments._levels(fx)
    gilt = investments.load_gilt_yield()
    record = investments.load_long_record(path("macrohistory"), local["macrohistory"]["source"])

    def table(months: tuple[str, ...], values: np.ndarray) -> dict[str, float]:
        return dict(zip(months, map(float, values), strict=True))

    index = table(cpi.months, cpi.index)
    levels = {
        BANK_RATE: table(bank.months, bank.rates),
        "mortgage": table(mortgage.months, mortgage.rates),
        BOND_INDEX: table(gilt.months, gilt.values),
    }
    changes = {
        DEFAULT_INDEX: table(equity.months, np.log1p(equity.values)),
        USD_GBP: table(fx_part.months, np.diff(np.log(fx_levels))),
    }
    house_months, growth = houses.real_growth(house, cpi)

    def span(month: str) -> list[str]:
        return [_shift(month, offset) for offset in range(1 - MONTHS_PER_YEAR, 1)]

    def covered(month: str) -> bool:
        return (
            _shift(month, -MONTHS_PER_YEAR) in index
            and all(month in levels[name] for name in (BANK_RATE, "mortgage"))
            and all(m in s for s in (*changes.values(), levels[BOND_INDEX]) for m in span(month))
        )

    keep = [i for i, m in enumerate(house_months) if covered(m)]
    if not keep or keep != list(range(keep[0], keep[-1] + 1)):
        raise ValueError("The drivers' histories do not overlap without gaps.")
    months = tuple(house_months[i] for i in keep)

    def at(series: Mapping[str, float]) -> np.ndarray:
        return np.array([series[m] for m in months])

    monthly = {
        name: np.array([[series[m] for m in span(month)] for month in months])
        for name, series in (changes | {BOND_INDEX: levels[BOND_INDEX]}).items()
    }
    first = span(months[0])[0]
    earlier = {
        name: np.array([v for m, v in series.items() if m < first])
        for name, series in changes.items()
    }
    yearly = {
        CPI: np.array([index[m] / index[_shift(m, -MONTHS_PER_YEAR)] - 1.0 for m in months]),
        BANK_RATE: at(levels[BANK_RATE]),
        MORTGAGE_SPREAD: at(levels["mortgage"]) - at(levels[BANK_RATE]),
        HOUSE_PRICES: growth[keep],
        DEFAULT_INDEX: monthly[DEFAULT_INDEX].sum(axis=1),
        BOND_INDEX: at(levels[BOND_INDEX]),
        USD_GBP: monthly[USD_GBP].sum(axis=1),
    }
    items = (cpi, bank, mortgage, house, equity, gilt, fx)
    sources = tuple(_source(item, months) for item in items)
    return History(months, yearly, monthly, earlier, record.anchor(), sources), record.windows(
        "bond", real=True
    )


def main(argv: list[str] | None = None) -> None:
    """Fit the correlations between drivers and save them outside the repository."""
    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("output", type=Path, help="Folder outside the repository for the fit.")
    parser.add_argument("data", type=Path, help="Folder with the local investment series.")
    args = parser.parse_args(argv)
    if args.output.expanduser().resolve().is_relative_to(REPOSITORY_ROOT):
        parser.error(f"{args.output} must be outside the repository.")
    fit, scores = fit_driver_correlations(*load_history(args.data.expanduser()))
    write_fit(fit, args.output / f"{DRIVER}.json")
    print({name: round(value, 4) for name, value in scores.items()})
    print(fit.driver, fit.model, fit.evidence_strength)
    print({k: round(float(v.mean()), 4) for k, v in fit.draws.items() if v.ndim == 1})
    for check in fit.validation:
        print(f"  {check.status}: {check.name}. {check.detail}")


if __name__ == "__main__":
    main()
