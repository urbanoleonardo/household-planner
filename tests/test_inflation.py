"""Tests for estate-charge escalation."""

import numpy as np
import pytest

from household_planner.inflation import EstateChargeConfig, step_estate_charge


def test_estate_charge_config_requires_initial_charge() -> None:
    """Check that the initial monthly charge has no default."""
    with pytest.raises(TypeError, match="initial_monthly_gbp"):
        EstateChargeConfig()


def test_cpi_mode_applies_cpi_rate() -> None:
    """Check that CPI mode raises each path's charge by its CPI rate."""
    cfg = EstateChargeConfig(initial_monthly_gbp=100.0, index_type="cpi", annual_reset_month=6)
    charge = np.array([100.0, 200.0])
    cpi = np.array([0.02, 0.05])

    result = step_estate_charge(charge, cpi, 18, cfg)

    np.testing.assert_allclose(result, [102.0, 210.0])


def test_cpi_mode_clips_extreme_rates() -> None:
    """Check that CPI mode clips the rate to between 0.5% and 10%."""
    cfg = EstateChargeConfig(initial_monthly_gbp=100.0, index_type="cpi", annual_reset_month=6)
    charge = np.array([100.0, 100.0])
    cpi = np.array([-0.02, 0.20])

    result = step_estate_charge(charge, cpi, 6, cfg)

    np.testing.assert_allclose(result, [100.5, 110.0])


def test_fixed_pct_mode_ignores_cpi() -> None:
    """Check that fixed-percentage mode applies the configured rate on every path."""
    cfg = EstateChargeConfig(
        initial_monthly_gbp=100.0,
        index_type="fixed_pct",
        fixed_annual_pct=0.04,
        annual_reset_month=6,
    )
    charge = np.array([100.0, 200.0])
    cpi = np.array([-0.02, 0.20])

    result = step_estate_charge(charge, cpi, 6, cfg)

    np.testing.assert_allclose(result, [104.0, 208.0])


@pytest.mark.parametrize("index_type", ["cpi", "fixed_pct"])
@pytest.mark.parametrize(("reset_month", "month_idx"), [(6, 5), (0, 0)])
def test_charge_unchanged_outside_reset(index_type: str, reset_month: int, month_idx: int) -> None:
    """Check that the charge stays the same off the reset month and at month 0."""
    cfg = EstateChargeConfig(
        initial_monthly_gbp=100.0, index_type=index_type, annual_reset_month=reset_month
    )
    charge = np.array([100.0])
    cpi = np.array([0.02])

    result = step_estate_charge(charge, cpi, month_idx, cfg)

    np.testing.assert_array_equal(result, charge)
