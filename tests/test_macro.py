"""Tests for inflation and investment returns."""

import dataclasses

import numpy as np
import pytest

from household_planner.config import DEFAULT_CONFIG_FOLDER, MarketPriors, load_market_priors
from household_planner.draws import DrawSource
from household_planner.macro import Macro, cash_isa_monthly_rate

N_PATHS = 50
SEED = 7


@pytest.fixture
def priors() -> MarketPriors:
    """Return the example market assumptions."""
    return load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")


def _macro(priors: MarketPriors) -> tuple[Macro, DrawSource]:
    """Return a macro model and a reference source positioned after the shared shock."""
    macro = Macro(priors, DrawSource(SEED, N_PATHS), N_PATHS)
    reference = DrawSource(SEED, N_PATHS)
    np.testing.assert_array_equal(macro.shared_shock, reference.normal("macro.shared", 0.0, 1.0))
    return macro, reference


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


def test_inflation_draws_cpi_around_path(priors: MarketPriors) -> None:
    """Check that the CPI draw combines the shared shock with its own draw."""
    macro, reference = _macro(priors)
    corr = priors.macro_correlation
    z = corr * macro.shared_shock + np.sqrt(1 - corr**2) * reference.normal("macro.cpi", 0.0, 1.0)

    inflation = macro.inflation(0)

    expected = np.clip(priors.cpi_path[0] + priors.cpi_std * z, *priors.cpi_bounds)
    np.testing.assert_allclose(inflation.annual, expected)
    np.testing.assert_allclose(inflation.monthly, (1 + expected) ** (1 / 12) - 1)


def test_inflation_uses_last_path_value_and_bounds(priors: MarketPriors) -> None:
    """Check that later years reuse the last path value and stay within the bounds."""
    priors = dataclasses.replace(priors, cpi_path=(0.01, 0.03), cpi_std=0.0)
    macro, _ = _macro(priors)

    np.testing.assert_allclose(macro.inflation(11).annual, 0.01)
    np.testing.assert_allclose(macro.inflation(12).annual, 0.03)
    np.testing.assert_allclose(macro.inflation(60).annual, 0.03)

    bounded, _ = _macro(dataclasses.replace(priors, cpi_bounds=(0.02, 0.025)))
    np.testing.assert_allclose(bounded.inflation(0).annual, 0.02)
    np.testing.assert_allclose(bounded.inflation(12).annual, 0.025)


def test_cumulative_inflation_compounds(priors: MarketPriors) -> None:
    """Check that cumulative CPI compounds each month's rate."""
    macro, _ = _macro(priors)

    first = macro.inflation(0)
    second = macro.inflation(1)

    np.testing.assert_allclose(first.cumulative, 1 + first.monthly)
    np.testing.assert_allclose(second.cumulative, (1 + first.monthly) * (1 + second.monthly))


def test_isa_return_uses_scaled_t_draw(priors: MarketPriors) -> None:
    """Check that the ISA return scales a Student-t draw against the shared shock."""
    macro, reference = _macro(priors)
    df = priors.isa_tail_df
    loading = priors.isa_macro_loading * priors.macro_correlation
    z_t = reference.standard_t("macro.isa", df) / np.sqrt(df / (df - 2))
    z = -loading * macro.shared_shock + np.sqrt(1 - loading**2) * z_t

    expected = priors.isa_return_mean / 12 + priors.isa_return_std / np.sqrt(12) * z
    np.testing.assert_allclose(macro.isa_return(), expected)


def test_pension_return_is_monthly_normal(priors: MarketPriors) -> None:
    """Check that the pension return is a normal draw with monthly parameters."""
    macro, reference = _macro(priors)

    expected = reference.normal(
        "macro.pension", priors.pension_return_mean / 12, priors.pension_return_std / np.sqrt(12)
    )
    np.testing.assert_allclose(macro.pension_return(), expected)
