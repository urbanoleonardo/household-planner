"""Tests for correlated driver shocks and the linked bond yield, on synthetic data."""

import subprocess
import sys
from dataclasses import replace
from datetime import date
from typing import Any

import numpy as np
import pytest

from household_planner import correlations as c
from household_planner.calendar import CalendarMonth
from household_planner.config import BOND_INDEX
from household_planner.fits import DataSource, read_fit, write_fit
from household_planner.investments import DEFAULT_INDEX, USD_GBP, bond_return
from household_planner.rates import BANK_RATE, MORTGAGE_SPREAD

K = len(c.DRIVERS)


def _source(name: str) -> DataSource:
    start, end = CalendarMonth(2000, 1), CalendarMonth(2020, 1)
    return DataSource(f"Synthetic {name}", start, end, date(2020, 2, 1), "s", 240)


def _matrix(rho: float = 0.0) -> np.ndarray:
    matrix = np.full((K, K), rho)
    np.fill_diagonal(matrix, 1.0)
    return matrix


def _history(years: int = 30, seed: int = 3) -> c.History:
    rng = np.random.default_rng(seed)
    months = tuple(f"{1997 + i}-10" for i in range(years))

    def ar(mean: float, scale: float, shocks: np.ndarray) -> np.ndarray:
        out = np.empty(years)
        out[0] = mean
        for i in range(1, years):
            out[i] = mean + 0.5 * (out[i - 1] - mean) + scale * shocks[i]
        return out

    z = rng.standard_normal((K, years))
    z[1] = 0.6 * z[0] + 0.8 * z[1]
    cpi = ar(0.02, 0.01, z[0])
    bank = np.maximum(ar(0.03, 0.01, z[1]), 0.0)
    equity = 0.006 + 0.04 * rng.standard_normal((years, 12))
    fx = 0.025 * rng.standard_normal((years, 12))
    gilt = ar(0.04, 0.008, z[5])
    path = np.linspace(np.r_[gilt[0], gilt[:-1]], gilt, 13, axis=1)[:, 1:]
    yearly = {
        c.CPI: cpi,
        BANK_RATE: bank,
        MORTGAGE_SPREAD: ar(0.01, 0.005, z[2]),
        c.HOUSE_PRICES: ar(0.02, 0.05, z[3]),
        DEFAULT_INDEX: equity.sum(axis=1),
        BOND_INDEX: gilt,
        USD_GBP: fx.sum(axis=1),
    }
    monthly = {DEFAULT_INDEX: equity, BOND_INDEX: path, USD_GBP: fx}
    earlier = {
        DEFAULT_INDEX: 0.006 + 0.04 * rng.standard_normal(60),
        USD_GBP: 0.025 * rng.standard_normal(60),
    }
    sources = tuple(_source(name) for name in c.DRIVERS)
    return c.History(months, yearly, monthly, earlier, 0.08, sources)


def test_worked_examples() -> None:
    """Check the worked examples from the correlations modeling note."""
    root = np.linalg.cholesky(np.array([[[1.0, 0.6], [0.6, 1.0]]]))
    np.testing.assert_allclose(c.joint_shocks(root, np.array([[1.0, 0.0]])), [[1.0, 0.6]])

    monthly = c.monthly_shocks(np.array([1.0]), np.zeros((12, 1)))
    np.testing.assert_allclose(monthly, 1.0 / np.sqrt(12.0))

    p = {"mean": 0.04, "persistence": 0.8, "shock_scale": 0.0, "pass_through": 0.5}
    assert c.yield_level(p, 0.05) == pytest.approx(0.05)
    end = c.next_yield(p, 0.04, 0.05)
    assert end == pytest.approx(0.042)
    assert bond_return(0.04, end, 8.0) == pytest.approx(0.04 / 12 - 0.016)


def test_correlations_recover_known_values() -> None:
    """Check that the normal-inverse-wishart update recovers a known correlation."""
    rng = np.random.default_rng(11)
    a, b = rng.standard_normal((2, 400))
    draws = c.fit_correlations(np.column_stack([a, -0.5 * a + np.sqrt(0.75) * b]), 2_000, 1)
    low, high = np.percentile(draws[:, 0, 1], [5, 95])
    assert low <= -0.5 <= high
    assert c.recovery_check(2026).status == "pass"


def test_prior_is_independent_and_shrinks() -> None:
    """Check that the prior centers on zero and pulls a short sample toward it."""
    prior = c.fit_correlations(np.empty((0, 3)), 2_000, 1)
    assert abs(prior[:, 0, 1].mean()) < 0.05
    rng = np.random.default_rng(2)
    a = rng.standard_normal(10)
    sample = np.column_stack([a, a + 0.5 * rng.standard_normal(10)])
    fitted = c.fit_correlations(sample, 2_000, 1)[:, 0, 1].mean()
    assert 0.0 < fitted < np.corrcoef(sample, rowvar=False)[0, 1]


@pytest.mark.parametrize("shocks", [np.ones((2, 2)), np.ones((5, 2)), np.full((5, 2), np.nan)])
def test_invalid_shocks_are_rejected(shocks: np.ndarray) -> None:
    """Check that unusable shocks raise a clear error."""
    with pytest.raises(ValueError, match="Shocks"):
        c.fit_correlations(shocks, 10, 1)


def test_linked_yield_recovers_known_values() -> None:
    """Check that the linked yield fit recovers a known pass-through."""
    rng = np.random.default_rng(5)
    bank = 0.03 + 0.02 * rng.standard_normal(300)
    truth = {"mean": 0.04, "persistence": 0.6, "shock_scale": 0.005, "pass_through": 0.7}
    yields = np.empty(300)
    yields[0] = 0.04
    for i in range(1, 300):
        yields[i] = c.next_yield(truth, yields[i - 1], bank[i], rng.standard_normal())
    draws = c.fit_linked_yield(yields, bank, 2_000, 1)
    low, high = np.percentile(draws["pass_through"], [5, 95])
    assert low <= 0.7 <= high
    with pytest.raises(ValueError, match="one Bank Rate"):
        c.fit_linked_yield(yields, bank[:-1], 10, 1)


def test_monthly_shocks_keep_the_yearly_shock() -> None:
    """Check that monthly shocks have unit variance, no autocorrelation, and sum to the year."""
    rng = np.random.default_rng(4)
    yearly = rng.standard_normal(20_000)
    monthly = c.monthly_shocks(yearly, rng.standard_normal((12, 20_000)))
    np.testing.assert_allclose(monthly.sum(axis=0) / np.sqrt(12.0), yearly)
    assert monthly.std() == pytest.approx(1.0, abs=0.02)
    assert abs(np.corrcoef(monthly[0], monthly[1])[0, 1]) < 0.03


def test_monthly_drivers_are_correlated_within_a_month() -> None:
    """Check that monthly drivers share their correlation in each month."""
    rng = np.random.default_rng(8)
    n = 20_000
    matrix = _matrix()
    i, j = c.DRIVERS.index(DEFAULT_INDEX), c.DRIVERS.index(USD_GBP)
    matrix[i, j] = matrix[j, i] = -0.5
    drawer = c.YearShocks(np.broadcast_to(matrix, (n, K, K)))
    joint, monthly = drawer.draw(rng.standard_normal((n, K)), rng.standard_normal((12, n, 3)))
    within = np.corrcoef(monthly[DEFAULT_INDEX][4], monthly[USD_GBP][4])[0, 1]
    assert within == pytest.approx(-0.5, abs=0.03)
    np.testing.assert_allclose(monthly[USD_GBP].sum(axis=0) / np.sqrt(12.0), joint[:, j])


def test_monthly_yield_path_matches_the_yearly_step() -> None:
    """Check that twelve monthly steps without shocks reach the yearly step's yield."""
    p = {
        k: np.array([v])
        for k, v in {
            "mean": 0.04,
            "persistence": 0.7,
            "shock_scale": 0.01,
            "pass_through": 0.6,
        }.items()
    }
    paths = c.linked_yield_paths(p, 0.05, np.array([[0.01]]), np.zeros((12, 1)))
    np.testing.assert_allclose(paths[-1], c.next_yield(p, 0.05, 0.01))


def test_energy_score() -> None:
    """Check the energy score on a hand-computed sample."""
    samples = np.array([[0.0, 0.0], [2.0, 0.0]])
    assert c.energy_score(samples, np.array([1.0, 0.0])) == pytest.approx(0.5)


def test_correlation_checks_need_sign_and_size() -> None:
    """Check that a flipped sign or a gap above 0.3 fails."""
    seen = _matrix(0.5)
    assert all(check.status == "pass" for check in c.correlation_checks(seen, _matrix(0.3)))
    assert all(check.status == "fail" for check in c.correlation_checks(seen, _matrix(0.1)))
    assert all(
        check.status == "fail" for check in c.correlation_checks(_matrix(0.1), _matrix(-0.1))
    )


def test_fit_is_saved_with_evidence_and_validation(tmp_path: Any) -> None:
    """Check that a synthetic fit is saved in the saved-fit format."""
    rng = np.random.default_rng(0)
    record = {years: rng.normal(0.03, 0.08 / np.sqrt(years), 300) for years in (1, 5, 10)}
    fit, scores = c.fit_driver_correlations(_history(), record, n_draws=200, backtest_paths=60)
    assert read_fit(write_fit(fit, tmp_path / "fit.json")) == fit
    assert fit.driver == c.DRIVER and fit.evidence_strength in ("moderate", "strong")
    names = {check.name for check in fit.validation}
    assert "Joint score against the historical distribution" in names
    assert "Bond: 1-year width" in names
    for label in ("CPI", "Bank Rate", "Mortgage rate", "House prices", "Equity", "USD/GBP"):
        assert f"{label}: Spread" in names
    assert "Mortgage rate: Largest yearly jump" in names
    assert np.isfinite(scores["model"])


def test_rare_mortgage_jump_is_an_accepted_limit() -> None:
    """Check that a mortgage jump beyond the simulated histories is recorded as a limit."""
    history = _history()
    drivers = c.fit_drivers(history, 200, 1)
    spread = history.yearly[MORTGAGE_SPREAD].copy()
    spread[15] += 0.2
    history = replace(history, yearly=dict(history.yearly) | {MORTGAGE_SPREAD: spread})
    checks = c.driver_checks(history, drivers, np.broadcast_to(_matrix(), (200, K, K)), 2)
    jump = next(x for x in checks if x.name == "Mortgage rate: Largest yearly jump")
    assert jump.status == "warn" and c.MORTGAGE_JUMP_LIMIT in jump.detail


def test_short_or_invalid_history_is_rejected() -> None:
    """Check that too little or malformed history raises a clear error."""
    with pytest.raises(ValueError, match="backtest needs"):
        c.fit_driver_correlations(_history(12), {})
    history = _history()
    with pytest.raises(ValueError, match="one finite value"):
        replace(history, yearly=dict(history.yearly) | {c.CPI: np.zeros(3)})
    with pytest.raises(ValueError, match="12 monthly values"):
        replace(history, monthly=dict(history.monthly) | {USD_GBP: np.zeros((30, 11))})


def test_command_refuses_the_repository() -> None:
    """Check that the fitting command will not write inside the repository."""
    with pytest.raises(SystemExit):
        c.main([str(c.REPOSITORY_ROOT / "fits"), "data"])


def test_correlations_do_not_import_pymc() -> None:
    """Check that the module loads no PyMC or ArviZ."""
    code = (
        "import sys\n"
        "from household_planner import correlations\n"
        "correlations._models()\n"
        "assert not {'pymc', 'arviz', 'pytensor'} & set(sys.modules)\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_shift_crosses_years() -> None:
    """Check the month arithmetic used to align histories."""
    assert c._shift("2000-01", -1) == "1999-12"
    assert c._shift("1999-12", 12) == "2000-12"
    item = type(
        "Item", (), {"source": "s", "release_date": _source("x").release_date, "version": "v"}
    )
    source = c._source(item, ("2000-01", "2001-01"))
    assert isinstance(source, DataSource) and source.end == CalendarMonth(2001, 1)
