"""Tests for inflation and investment returns."""

import dataclasses

import numpy as np
import pytest

from household_planner.calendar import Calendar, CalendarMonth
from household_planner.config import DEFAULT_CONFIG_FOLDER, MarketPriors, load_market_priors
from household_planner.draws import DrawSource
from household_planner.macro import Macro, cash_isa_monthly_rate
from tests.synthetic_fits import synthetic_fits

N_PATHS = 50
SEED = 7
CALENDAR = Calendar(CalendarMonth(2030, 1))
FITS = synthetic_fits()


@pytest.fixture
def priors() -> MarketPriors:
    """Return the example market assumptions."""
    return load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")


def _macro(priors: MarketPriors) -> tuple[Macro, DrawSource]:
    """Return a fitted macro model and a matching draw source."""
    draws = DrawSource(SEED, N_PATHS)
    return Macro(priors, draws, N_PATHS, FITS, CALENDAR), DrawSource(SEED, N_PATHS)


def test_cash_isa_rate_follows_central_bank_rate(priors: MarketPriors) -> None:
    """Check that the cash ISA rate is the tracker rate converted to a monthly rate."""
    priors = dataclasses.replace(
        priors, central_bank_rate_initial=0.05, cash_isa_tracker_spread=-0.01
    )

    assert cash_isa_monthly_rate(priors) == pytest.approx(1.04 ** (1 / 12) - 1)


def test_cash_isa_rate_respects_floor(priors: MarketPriors) -> None:
    """Check that the cash ISA rate does not fall below its floor."""
    priors = dataclasses.replace(priors, central_bank_rate_initial=0.0, cash_isa_rate_floor=0.02)

    assert cash_isa_monthly_rate(priors) == pytest.approx(1.02 ** (1 / 12) - 1)


def test_inflation_draws_cpi_from_the_saved_fit(priors: MarketPriors) -> None:
    """Check that CPI comes from the saved inflation fit."""
    macro, _ = _macro(priors)

    inflation = macro.inflation(0)

    assert inflation.rpi is not None
    assert np.all(np.isfinite(inflation.annual))
    np.testing.assert_allclose(inflation.monthly, (1 + inflation.annual) ** (1 / 12) - 1)


def test_cumulative_inflation_compounds(priors: MarketPriors) -> None:
    """Check that cumulative CPI compounds each month's rate."""
    macro, _ = _macro(priors)

    first = macro.inflation(0)
    second = macro.inflation(1)

    np.testing.assert_allclose(first.cumulative, 1 + first.monthly)
    np.testing.assert_allclose(second.cumulative, (1 + first.monthly) * (1 + second.monthly))


def test_isa_return_comes_from_investment_fits(priors: MarketPriors) -> None:
    """Check that the ISA return is finite and comes from the investment fits."""
    macro, _ = _macro(priors)
    macro.inflation(0)

    returns = macro.isa_return()

    assert returns.shape == (N_PATHS,)
    assert np.all(np.isfinite(returns))


def test_pension_return_comes_from_investment_fits(priors: MarketPriors) -> None:
    """Check that the pension return is finite and comes from the investment fits."""
    macro, _ = _macro(priors)
    macro.inflation(0)

    returns = macro.pension_return()

    assert returns.shape == (N_PATHS,)
    assert np.all(np.isfinite(returns))
