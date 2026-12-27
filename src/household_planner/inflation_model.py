"""Yearly inflation model: closed-form fits and simulation.

CPI follows a first-order yearly autoregression, and RPI is CPI plus a gap. Rates are annual decimals. See `docs/modeling/inflation.md`.
"""

from __future__ import annotations

import csv
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import yaml

from household_planner.config_io import REPOSITORY_ROOT

DATA_FOLDER = REPOSITORY_ROOT / "data" / "inflation"
START_YEAR = 1997
CPI_TARGET = 0.02
MAX_PERSISTENCE = 0.9

Draws = dict[str, np.ndarray]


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
