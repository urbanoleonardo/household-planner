"""Tests for the yearly inflation model on synthetic data."""

from datetime import date
from pathlib import Path

import numpy as np
import pytest

from household_planner.config import DEFAULT_CONFIG_FOLDER, load_market_priors
from household_planner.fits import Diagnostics, read_fit, write_fit
from household_planner.inflation_model import (
    AR1_NORMAL,
    CPI_PRIOR,
    INDEPENDENT,
    PRE_REFORM_GAP_PRIOR,
    Series,
    backtest,
    backtest_checks,
    expected_next,
    fit_inflation,
    fixed_assumption_paths,
    predictive_checks,
    prior_check,
    sampler_check,
    simulate,
    yearly_rates,
)
from household_planner.model_helpers import (
    Backtest,
    average_rate,
    crps,
    fit_ar1,
    fit_independent,
    prefer_fat_tails,
)

PRIORS = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")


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


def test_crps_matches_a_known_value() -> None:
    """Check the forecast score on a two-point sample."""
    assert crps(np.array([0.0, 2.0]), 1.0) == pytest.approx(0.5)


def test_predictive_checks_flag_a_wrong_model() -> None:
    """Check that a model with far too little spread fails the spread check."""
    rates = _synthetic(30, seed=7)
    draws = fit_ar1(rates, CPI_PRIOR, 1_000, seed=8)
    narrow = draws | {"shock_scale": draws["shock_scale"] / 10}

    assert predictive_checks(rates, draws, seed=9)[0].status == "pass"
    assert predictive_checks(rates, narrow, seed=9)[0].status == "fail"


def test_backtest_scores_every_benchmark() -> None:
    """Check that the backtest scores the model and each benchmark."""
    fixed = fixed_assumption_paths(PRIORS, 5, 500, seed=10)
    result = backtest(
        _synthetic(20, seed=11), lambda p, s: fit_ar1(p, CPI_PRIOR, 500, s), fixed, 12, 500
    )

    assert fixed.shape == (5, 500)
    assert result.forecasts == 10
    assert set(result.scores) == {
        "model",
        "historical distribution",
        "historical mean",
        "random walk",
        "fixed assumptions",
    }
    assert len(backtest_checks(result)) == 8
    assert len(result.positions) == 10
    assert result.long_coverage[1] == 1


def test_prior_check_reports_plausible_ranges() -> None:
    """Check that the prior check passes plausible priors and fails implausible ones."""
    assert prior_check(CPI_PRIOR, (-0.05, 0.10), seed=17).status == "pass"
    assert prior_check(PRE_REFORM_GAP_PRIOR, (-0.05, 0.05), seed=17).status == "pass"
    assert prior_check(CPI_PRIOR, (0.0, 0.01), seed=17).status == "fail"


def test_forecast_distribution_and_long_coverage_checks() -> None:
    """Check that a U-shaped spread fails and 10-year coverage is only a warning."""
    scores = dict.fromkeys(
        ("model", "historical distribution", "historical mean", "random walk", "fixed assumptions"),
        1.0,
    )
    even = tuple((i + 0.5) / 20 for i in range(20))
    u_shaped = (0.05,) * 10 + (0.95,) * 10

    def checks(positions: tuple[float, ...]) -> dict[str, str]:
        result = Backtest(scores, {}, 20, positions, (8, 11))
        return {check.name: check.status for check in backtest_checks(result)}

    assert checks(even)["Spread across the forecast distribution"] == "pass"
    assert checks(u_shaped)["Spread across the forecast distribution"] == "fail"
    assert checks(even)["10-year coverage"] == "warn"


def test_fat_tails_need_a_clear_gain() -> None:
    """Check that fat tails are kept only with a clear gain and no extra failures."""
    normal = (Backtest({"model": 1.0}, {}, 10), [])
    small = (Backtest({"model": 0.98}, {}, 10), [])
    large = (Backtest({"model": 0.9}, {}, 10), [])
    failing = (large[0], [sampler_check(Diagnostics(1.2, 100, 3))])

    assert not prefer_fat_tails(normal, small)
    assert prefer_fat_tails(normal, large)
    assert not prefer_fat_tails(normal, failing)


def test_fit_inflation_saves_three_fits(tmp_path: Path) -> None:
    """Check that the full fit produces saveable fits for CPI and both gaps."""
    cpi = _synthetic(60, seed=13)
    rng = np.random.default_rng(14)
    series = {
        "D7BT": _series(cpi),
        "CHAW": _series(cpi + rng.normal(0.009, 0.01, cpi.size)),
        "L522": _series(cpi + rng.normal(0.0, 0.004, cpi.size)),
        "CDKO": _series(cpi),
    }
    fits, backtests = fit_inflation(series, PRIORS, n_draws=500, seed=15)

    assert set(fits) == {"cpi", "rpi_gap_pre_reform", "rpi_gap_post_reform"}
    assert fits["cpi"].model in (AR1_NORMAL, INDEPENDENT)
    assert fits["cpi"].model in backtests
    assert fits["rpi_gap_pre_reform"].model == INDEPENDENT
    for driver, fit in fits.items():
        assert fit.diagnostics is None and fit.validation
        assert read_fit(write_fit(fit, tmp_path / f"{driver}.json")) == fit


def test_fat_tailed_fit_returns_draws_and_diagnostics() -> None:
    """Check that the PyMC alternative returns draws and sampler diagnostics."""
    pytest.importorskip("pymc", reason="requires the calibration extra")
    from household_planner.calibration_pymc import fit_fat_tailed_ar1

    draws, diagnostics = fit_fat_tailed_ar1(_synthetic(30), CPI_PRIOR, n_draws=40, seed=16, tune=20)

    assert set(draws) == {"mean", "persistence", "shock_scale", "tail_df"}
    assert all(values.shape == (40,) for values in draws.values())
    assert diagnostics.max_r_hat > 0
