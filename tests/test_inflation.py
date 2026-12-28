"""Tests for estate-charge escalation."""

import dataclasses

import numpy as np
import pytest

from household_planner.inflation import EstateChargeConfig, RpiWedgeConfig, step_estate_charge

WEDGE_CFG = RpiWedgeConfig(wedge_pre_2030=0.008, wedge_post_2030=0.004, reform_month_offset=38)
CHARGE_CFG = EstateChargeConfig(
    initial_monthly_gbp=100.0,
    index_type="cpi",
    fixed_annual_pct=0.04,
    annual_reset_month=6,
)


@pytest.mark.parametrize("config", [CHARGE_CFG, WEDGE_CFG], ids=["estate_charge", "rpi_wedge"])
def test_configs_require_every_field(config: EstateChargeConfig | RpiWedgeConfig) -> None:
    """Check that no estate charge or RPI wedge field has a default."""
    values = dataclasses.asdict(config)
    for name in values:
        partial = {key: value for key, value in values.items() if key != name}
        with pytest.raises(TypeError, match=name):
            type(config)(**partial)


def test_cpi_mode_applies_cpi_rate() -> None:
    """Check that CPI mode raises each path's charge by its CPI rate."""
    charge = np.array([100.0, 200.0])
    cpi = np.array([0.02, 0.05])

    result = step_estate_charge(charge, cpi, 18, CHARGE_CFG, WEDGE_CFG)

    np.testing.assert_allclose(result, [102.0, 210.0])


def test_cpi_mode_clips_extreme_rates() -> None:
    """Check that CPI mode clips the rate to between 0.5% and 10%."""
    charge = np.array([100.0, 100.0])
    cpi = np.array([-0.02, 0.20])

    result = step_estate_charge(charge, cpi, 6, CHARGE_CFG, WEDGE_CFG)

    np.testing.assert_allclose(result, [100.5, 110.0])


def test_fixed_pct_mode_ignores_cpi() -> None:
    """Check that fixed-percentage mode applies the configured rate on every path."""
    cfg = dataclasses.replace(CHARGE_CFG, index_type="fixed_pct")
    charge = np.array([100.0, 200.0])
    cpi = np.array([-0.02, 0.20])

    result = step_estate_charge(charge, cpi, 6, cfg, WEDGE_CFG)

    np.testing.assert_allclose(result, [104.0, 208.0])


@pytest.mark.parametrize("index_type", ["cpi", "fixed_pct"])
@pytest.mark.parametrize(("reset_month", "month_idx"), [(6, 5), (0, 0)])
def test_charge_unchanged_outside_reset(index_type: str, reset_month: int, month_idx: int) -> None:
    """Check that the charge stays the same off the reset month and at month 0."""
    cfg = dataclasses.replace(CHARGE_CFG, index_type=index_type, annual_reset_month=reset_month)
    charge = np.array([100.0])
    cpi = np.array([0.02])

    result = step_estate_charge(charge, cpi, month_idx, cfg, WEDGE_CFG)

    np.testing.assert_array_equal(result, charge)
