"""Tests for inflation and investment returns."""

import numpy as np
import pytest

from household_planner.calendar import Calendar, CalendarMonth
from household_planner.config import DEFAULT_CONFIG_FOLDER, MarketPriors, load_market_priors
from household_planner.draws import DrawSource
from household_planner.fits import FitError
from household_planner.macro import Macro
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


def test_draws_need_saved_fits(priors: MarketPriors) -> None:
    """Check that inflation and returns cannot be drawn without saved fits."""
    macro = Macro(priors, DrawSource(SEED, N_PATHS), N_PATHS)

    with pytest.raises(FitError, match="inflation fits"):
        macro.inflation(0)
    with pytest.raises(FitError, match="investment fits"):
        macro.isa_return()
    with pytest.raises(FitError, match="investment fits"):
        macro.pension_return()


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
