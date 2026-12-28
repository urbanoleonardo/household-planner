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


def test_living_adds_cpi_and_noise(priors: MarketPriors) -> None:
    """Check that living costs carry forward with CPI and noise."""
    draws = DrawSource(SEED, N_PATHS)
    spending = Spending(CONFIG, ESTATE, priors, draws, N_PATHS, False)
    reference = DrawSource(SEED, N_PATHS)
    first = 1000.0 * 1.01 + reference.normal("spending.living", 0.0, 50.0)
    reference.set_month(1)
    second = first * 1.01 + reference.normal("spending.living", 0.0, 50.0)

    np.testing.assert_allclose(spending.living(_inflation()), first)
    draws.set_month(1)
    np.testing.assert_allclose(spending.living(_inflation()), second)


def test_living_respects_floor(priors: MarketPriors) -> None:
    """Check that living costs do not fall below their floor."""
    config = dataclasses.replace(CONFIG, living_monthly_gbp=100.0, living_noise_std_gbp=0.0)

    np.testing.assert_allclose(_spending(priors, config).living(_inflation()), 600.0)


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
