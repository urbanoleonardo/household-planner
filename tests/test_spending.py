"""Tests for baseline household spending."""

import dataclasses

import numpy as np
import pytest

from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    EstateChargeSettings,
    MarketPriors,
    SpendingConfig,
    load_market_priors,
)
from household_planner.draws import DrawSource
from household_planner.macro import Inflation
from household_planner.spending import Spending

N_PATHS = 20
SEED = 11

CONFIG = SpendingConfig(
    living_monthly_gbp=1000.0,
    living_floor_monthly_gbp=600.0,
    living_noise_std_gbp=50.0,
    fixed_bills_monthly_gbp=800.0,
    discretionary_monthly_gbp=200.0,
    shock_annual_probability=0.1,
    shock_min_gbp=500.0,
    shock_max_gbp=1500.0,
    items=(),
)
ESTATE = EstateChargeSettings(
    initial_monthly_gbp=100.0, index_type="fixed_pct", fixed_annual_pct=0.05, annual_reset_month=3
)


@pytest.fixture
def priors() -> MarketPriors:
    """Return the example market assumptions with a fixed-bills multiplier of 1.5."""
    example = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
    return dataclasses.replace(example, fixed_bills_cpi_multiplier=1.5)


def _inflation(monthly: float = 0.01, cumulative: float = 1.0) -> Inflation:
    """Return the same inflation on every path."""
    return Inflation(
        annual=np.full(N_PATHS, 0.03),
        monthly=np.full(N_PATHS, monthly),
        cumulative=np.full(N_PATHS, cumulative),
    )


def _spending(
    priors: MarketPriors, config: SpendingConfig = CONFIG, use_estate_charge: bool = False
) -> Spending:
    """Return a spending model with a fixed seed."""
    return Spending(config, ESTATE, priors, DrawSource(SEED, N_PATHS), N_PATHS, use_estate_charge)


def test_fixed_bills_compound_scaled_cpi(priors: MarketPriors) -> None:
    """Check that fixed bills grow each month by CPI times the multiplier."""
    spending = _spending(priors)

    np.testing.assert_allclose(spending.fixed_bills(_inflation()), 800.0 * 1.015)
    np.testing.assert_allclose(spending.fixed_bills(_inflation()), 800.0 * 1.015**2)


def test_estate_charge_steps_on_reset_month(priors: MarketPriors) -> None:
    """Check that the estate charge rises only on its reset month."""
    spending = _spending(priors, use_estate_charge=True)

    np.testing.assert_allclose(spending.estate_charge(2, _inflation()), 100.0)
    np.testing.assert_allclose(spending.estate_charge(3, _inflation()), 105.0)


def test_bills_add_estate_charge_only_when_on(priors: MarketPriors) -> None:
    """Check that bills include the estate charge only when it is switched on."""
    off = _spending(priors).bills(3, _inflation(monthly=0.0))
    on = _spending(priors, use_estate_charge=True).bills(3, _inflation(monthly=0.0))

    np.testing.assert_allclose(off, 800.0)
    np.testing.assert_allclose(on, 905.0)


def _steady(month: int, annual: float = 0.03, n_paths: int = N_PATHS) -> Inflation:
    """Return steady CPI spread evenly over the months, through `month`."""
    return Inflation(
        annual=np.full(n_paths, annual),
        monthly=np.full(n_paths, (1.0 + annual) ** (1.0 / 12.0) - 1.0),
        cumulative=np.full(n_paths, (1.0 + annual) ** ((month + 1) / 12.0)),
    )


def _fixed_noise(monkeypatch: pytest.MonkeyPatch, *values: float) -> None:
    """Make successive living-cost draws return `values` on every path."""
    pending = iter(values)

    def normal(self: DrawSource, source: str, mean: float, std: float) -> np.ndarray:
        assert source == "spending.living"
        return np.full(N_PATHS, next(pending))

    monkeypatch.setattr(DrawSource, "normal", normal)


def test_living_adds_noise_to_the_cpi_level(priors: MarketPriors) -> None:
    """Check that each month's living costs add that month's noise to the CPI-indexed level."""
    draws = DrawSource(SEED, N_PATHS)
    spending = Spending(CONFIG, ESTATE, priors, draws, N_PATHS, False)
    reference = DrawSource(SEED, N_PATHS)

    for month, index in enumerate((1.01, 1.0201)):
        draws.set_month(month)
        reference.set_month(month)
        expected = 1000.0 * index + reference.normal("spending.living", 0.0, 50.0)
        np.testing.assert_allclose(spending.living(_inflation(cumulative=index)), expected)


@pytest.mark.parametrize(("month", "expected"), [(0, 1_002.47), (11, 1_030.00)])
def test_living_follows_cpi(priors: MarketPriors, month: int, expected: float) -> None:
    """Check the first-month and one-year worked examples without noise."""
    config = dataclasses.replace(CONFIG, living_noise_std_gbp=0.0)

    living = _spending(priors, config).living(_steady(month))

    np.testing.assert_allclose(living, expected, rtol=0.0, atol=0.005)


def test_living_noise_does_not_carry_over(
    priors: MarketPriors, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that each month's noise is added to the level alone."""
    _fixed_noise(monkeypatch, 80.0, -50.0)
    spending = _spending(priors)

    np.testing.assert_allclose(spending.living(_inflation(cumulative=1.03)), 1_110.0)
    np.testing.assert_allclose(spending.living(_inflation(cumulative=1.03)), 980.0)


def test_living_floor_applies_for_one_month(
    priors: MarketPriors, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that a month held at the floor does not raise the next month."""
    _fixed_noise(monkeypatch, -150.0, 0.0)
    spending = _spending(priors, dataclasses.replace(CONFIG, living_floor_monthly_gbp=900.0))

    np.testing.assert_allclose(spending.living(_inflation()), 900.0)
    np.testing.assert_allclose(spending.living(_inflation()), 1_000.0)


@pytest.mark.parametrize(("noise", "tolerance"), [(0.0, 1e-6), (50.0, 0.5)])
def test_living_does_not_drift_over_ten_years(
    priors: MarketPriors, noise: float, tolerance: float
) -> None:
    """Check that average living costs in today's money stay at the entered amount."""
    n_paths = 2_000
    config = dataclasses.replace(CONFIG, living_floor_monthly_gbp=0.0, living_noise_std_gbp=noise)
    draws = DrawSource(SEED, n_paths)
    spending = Spending(config, ESTATE, priors, draws, n_paths, False)
    real = []
    for month in range(120):
        draws.set_month(month)
        inflation = _steady(month, n_paths=n_paths)
        real.append(np.mean(spending.living(inflation) / inflation.cumulative))

    assert np.mean(real) == pytest.approx(1_000.0, abs=tolerance)
    assert np.mean(real[-12:]) == pytest.approx(1_000.0, abs=3 * tolerance)


def test_living_respects_floor(priors: MarketPriors) -> None:
    """Check that living costs do not fall below their floor."""
    config = dataclasses.replace(CONFIG, living_monthly_gbp=100.0, living_noise_std_gbp=0.0)

    np.testing.assert_allclose(_spending(priors, config).living(_inflation()), 600.0)


def test_rent_follows_cumulative_cpi(priors: MarketPriors) -> None:
    """Check the rent and falling-prices worked examples."""
    draws = DrawSource(SEED, N_PATHS)
    spending = Spending(CONFIG, ESTATE, priors, draws, N_PATHS, False, rent_monthly_gbp=1_400.0)
    rents = np.array([spending.rent(_steady(month)) for month in range(60)])

    np.testing.assert_allclose(
        rents[[0, 11, 59], 0], [1_403.45, 1_442.00, 1_622.98], rtol=0.0, atol=0.005
    )
    np.testing.assert_allclose(rents[:12].sum(axis=0), 17_071.77, rtol=0.0, atol=0.005)
    falling = np.asarray(spending.rent(_steady(11, annual=-0.01)))
    np.testing.assert_allclose(falling, 1_386.00)


def test_mortgage_household_has_no_rent(priors: MarketPriors) -> None:
    """Check that a household without rent returns no rent amount."""
    assert _spending(priors).rent(_inflation()) is None


def test_discretionary_follows_cumulative_cpi(priors: MarketPriors) -> None:
    """Check that discretionary spending is scaled by cumulative CPI."""
    spending = _spending(priors)

    np.testing.assert_allclose(spending.discretionary(_inflation(cumulative=1.1)), 220.0)


def test_shock_is_zero_or_within_range(priors: MarketPriors) -> None:
    """Check that shocks occur with the monthly probability and fall within their range."""
    config = dataclasses.replace(CONFIG, shock_annual_probability=6.0)
    reference = DrawSource(SEED, N_PATHS)
    occurs = reference.random("spending.shock") < 0.5
    size = reference.uniform("spending.shock_size", 500.0, 1500.0)

    shock = _spending(priors, config).shock()

    np.testing.assert_allclose(shock, np.where(occurs, size, 0.0))
    assert occurs.any() and not occurs.all()
