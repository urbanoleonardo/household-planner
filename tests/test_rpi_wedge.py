"""Tests for the April RPI wedge step of the estate charge."""

import numpy as np
import pytest

from household_planner.inflation import EstateChargeConfig, RpiWedgeConfig, step_estate_charge

CHARGE_CFG = EstateChargeConfig(
    initial_monthly_gbp=100.0,
    index_type="rpi",
    fixed_annual_pct=0.03,
    annual_reset_month=3,
)
WEDGE_CFG = RpiWedgeConfig(wedge_pre_2030=0.008, wedge_post_2030=0.004, reform_month_offset=38)
CPI_RATE = 0.025


def test_charge_unchanged_outside_april() -> None:
    """Check that every non-April month leaves the charge unchanged."""
    charge = np.array([100.0, 200.0])
    cpi = np.full(2, CPI_RATE)

    for month_idx in range(120):
        if month_idx % 12 == 3:
            continue
        result = step_estate_charge(charge, cpi, month_idx, CHARGE_CFG, WEDGE_CFG)
        np.testing.assert_array_equal(result, charge, err_msg=f"month {month_idx}")


def test_pre_reform_april_uses_larger_wedge() -> None:
    """Check that month 27 raises the charge by CPI plus the 0.8pp wedge."""
    charge = np.array([100.0, 200.0])
    cpi = np.full(2, CPI_RATE)

    result = step_estate_charge(charge, cpi, 27, CHARGE_CFG, WEDGE_CFG)

    np.testing.assert_allclose(result, charge * 1.033)


def test_post_reform_april_uses_smaller_wedge() -> None:
    """Check that month 39 raises the charge by CPI plus the 0.4pp wedge."""
    charge = np.array([100.0, 200.0])
    cpi = np.full(2, CPI_RATE)

    result = step_estate_charge(charge, cpi, 39, CHARGE_CFG, WEDGE_CFG)

    np.testing.assert_allclose(result, charge * 1.029)


@pytest.mark.parametrize("month_idx", [27, 39])
def test_rpi_rate_clips_extreme_cpi(month_idx: int) -> None:
    """Check that extreme CPI is clipped to RPI rates of 0.5% and 12%."""
    charge = np.array([100.0, 100.0])
    cpi = np.array([-0.05, 0.20])

    result = step_estate_charge(charge, cpi, month_idx, CHARGE_CFG, WEDGE_CFG)

    np.testing.assert_allclose(result, charge * np.array([1.005, 1.12]))
