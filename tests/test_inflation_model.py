"""Tests for the yearly inflation model on synthetic data."""

from datetime import date

import numpy as np
import pytest

from household_planner.inflation_model import (
    CPI_PRIOR,
    PRE_REFORM_GAP_PRIOR,
    Series,
    average_rate,
    expected_next,
    fit_ar1,
    fit_independent,
    simulate,
    yearly_rates,
)


def _synthetic(years: int, seed: int = 0, mean=0.025, persistence=0.5, scale=0.015) -> np.ndarray:
    draws = {
        k: np.array([v])
        for k, v in zip(("mean", "persistence", "shock_scale"), (mean, persistence, scale))
    }
    return simulate(draws, mean, years, np.random.default_rng(seed))[:, 0]


def _series(rates: np.ndarray, start: int = 1990) -> Series:
    yearly = np.concatenate([[100.0], 100.0 * np.cumprod(1.0 + rates)])
    index = np.repeat(yearly, 12)
    months = tuple(f"{start + i // 12}-{i % 12 + 1:02d}" for i in range(index.size))
    return Series(months, index, "Synthetic", date(2100, 1, 1), "synthetic-1")


def _inside(draws: np.ndarray, value: float) -> bool:
    low, high = np.percentile(draws, [5, 95])
    return bool(low <= value <= high)


def test_worked_example() -> None:
    """Check the worked example from the modeling note."""
    cpi = expected_next(0.025, 0.45, 0.04)

    assert cpi == pytest.approx(0.03175)
    assert 150.0 * (1.0 + cpi + 0.009) == pytest.approx(156.1125)


def test_yearly_rates_take_one_value_per_year() -> None:
    """Check that yearly rates end in the latest month and start in the given year."""
    months, rates = yearly_rates(_series(np.array([0.01, 0.02, 0.03])), start_year=1992)

    assert months == ("1992-12", "1993-12")
    np.testing.assert_allclose(rates, [0.02, 0.03])


def test_ar1_recovers_known_parameters() -> None:
    """Check that the closed-form autoregression recovers the parameters that made the data."""
    draws = fit_ar1(_synthetic(2_000), CPI_PRIOR, 2_000, seed=1)

    assert _inside(draws["mean"], 0.025)
    assert _inside(draws["persistence"], 0.5)
    assert _inside(draws["shock_scale"], 0.015)


def test_independent_fit_recovers_known_parameters() -> None:
    """Check that the independent fit recovers the mean and spread."""
    noise = np.random.default_rng(2).standard_normal(2_000)
    rates = 0.01 + 0.008 * (noise - noise.mean()) / noise.std()
    draws = fit_independent(rates, PRE_REFORM_GAP_PRIOR, 2_000, seed=3)

    assert _inside(draws["mean"], 0.01)
    assert _inside(draws["shock_scale"], 0.008)
    assert np.all(draws["persistence"] == 0.0)


def test_short_series_stays_near_the_prior_mean() -> None:
    """Check that the prior on the mean matters when data is short."""
    draws = fit_ar1(_synthetic(15, mean=0.06), CPI_PRIOR, 2_000, seed=4)

    assert 0.02 < draws["mean"].mean() < 0.06


def test_fits_are_reproducible_and_reject_bad_input() -> None:
    """Check that the same seed repeats a fit and invalid rates are refused."""
    rates = _synthetic(30)
    first, second = (fit_ar1(rates, CPI_PRIOR, 100, seed=5) for _ in range(2))

    np.testing.assert_array_equal(first["mean"], second["mean"])
    with pytest.raises(ValueError):
        fit_ar1(np.array([0.01, np.nan, 0.02]), CPI_PRIOR, 10, seed=5)


def test_simulation_matches_its_parameters() -> None:
    """Check that simulated rates have the configured mean and spread."""
    n = 20_000
    draws = {
        "mean": np.full(n, 0.03),
        "persistence": np.full(n, 0.6),
        "shock_scale": np.full(n, 0.01),
    }
    paths = simulate(draws, 0.03, 30, np.random.default_rng(6))

    assert paths[-1].mean() == pytest.approx(0.03, abs=0.0005)
    assert paths[-1].std() == pytest.approx(0.01 / np.sqrt(1 - 0.36), rel=0.03)
    assert average_rate(np.array([[0.1], [0.1]]))[0] == pytest.approx(0.1)
