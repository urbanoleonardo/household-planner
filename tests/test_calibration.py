"""Tests for Stage 1 calibration. Skipped when the calibration extra is missing."""

from typing import get_type_hints

import numpy as np
import pytest

pytest.importorskip("pymc", reason="requires the calibration extra")
pytest.importorskip("arviz", reason="requires the calibration extra")

import xarray as xr

from household_planner.calibration_pymc import fit_fat_tailed_returns, sample_priors_for_engine


def test_fit_and_sample_priors_for_engine() -> None:
    """Check that a short fit on synthetic returns yields engine draws of the requested length."""
    monthly_returns = np.random.default_rng(0).normal(loc=0.005, scale=0.03, size=60)
    n_paths = 25

    idata = fit_fat_tailed_returns(monthly_returns, draws=10, tune=10, seed=0)
    priors = sample_priors_for_engine(idata, n_paths=n_paths, seed=0)

    assert isinstance(idata, xr.DataTree)
    assert get_type_hints(fit_fat_tailed_returns)["return"] is xr.DataTree
    assert get_type_hints(sample_priors_for_engine)["idata"] is xr.DataTree
    assert set(priors) == {"mu", "sigma", "nu"}
    for values in priors.values():
        assert values.shape == (n_paths,)
        assert np.isfinite(values).all()
    assert (priors["sigma"] > 0).all()
    assert (priors["nu"] > 2).all()
