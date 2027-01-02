"""Tests that a run needs a complete synthetic saved-fit set."""

from __future__ import annotations

import numpy as np
import pytest

from household_planner.config import DEFAULT_CONFIG_FOLDER, load_market_priors
from household_planner.engine import run_simulation
from household_planner.events.scenario import load_scenarios
from household_planner.fits import FitError, read_fit
from household_planner.growth import typical_carry_forward_factor
from household_planner.investments import USD_GBP
from tests.example_fixture import EARLIER_EXAMPLE
from tests.synthetic_fits import FITS_FOLDER, synthetic_fits

SCENARIO = load_scenarios(EARLIER_EXAMPLE)[0]
MARKET = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")


def test_complete_synthetic_set_can_run() -> None:
    """Check that the synthetic household runs on the complete synthetic fit set."""
    fits = synthetic_fits()

    result = run_simulation(SCENARIO, MARKET, n_paths=8, months=13, seed=7, fits=fits)

    assert np.isfinite(result.end_wealth_p50)
    assert all(source.version == "synthetic-1" for fit in fits.values() for source in fit.data)


def test_missing_fit_set_stops_the_run() -> None:
    """Check that a run with no saved fits stops and quotes no range."""
    with pytest.raises(FitError, match="complete saved-fit set"):
        run_simulation(SCENARIO, MARKET, n_paths=8, months=13, seed=7)


def test_missing_driver_stops_the_run() -> None:
    """Check the note's missing-driver example: every fit except `usd_gbp`."""
    fits = {driver: fit for driver, fit in synthetic_fits().items() if driver != USD_GBP}

    with pytest.raises(FitError, match="usd_gbp"):
        run_simulation(SCENARIO, MARKET, n_paths=8, months=13, seed=7, fits=fits)


def test_carry_forward_uses_the_cpi_fit() -> None:
    """Check that today's-money carry-forward uses the CPI fit, not `cpi_path`."""
    fit = read_fit(FITS_FOLDER / "cpi.json")

    with pytest.raises(FitError, match="CPI fit"):
        typical_carry_forward_factor(MARKET, 24)
    factor = typical_carry_forward_factor(MARKET, 24, fit)
    assert factor != pytest.approx(1.03 * 1.028)
    assert typical_carry_forward_factor(MARKET, 0, fit) == 1.0
