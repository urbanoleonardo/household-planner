"""Stage 1: Bayesian calibration of market & macro priors using PyMC."""

from __future__ import annotations

import numpy as np
import pymc as pm
import xarray as xr


def fit_fat_tailed_returns(
    monthly_returns: np.ndarray,
    draws: int = 2_000,
    tune: int = 1_000,
    seed: int = 2026,
    progressbar: bool = False,
) -> xr.DataTree:
    """Fit a Bayesian Student-t model to historical monthly equity returns."""
    with pm.Model():
        mu = pm.Normal("mu", mu=0.006, sigma=0.01)
        sigma = pm.HalfNormal("sigma", sigma=0.05)
        nu = pm.Exponential("nu_minus_2", lam=1 / 10) + 2.0

        pm.StudentT("obs", nu=nu, mu=mu, sigma=sigma, observed=monthly_returns)
        idata = pm.sample(
            draws=draws,
            tune=tune,
            random_seed=seed,
            target_accept=0.9,
            progressbar=progressbar,
        )
    return idata


def sample_priors_for_engine(
    idata: xr.DataTree, n_paths: int = 50_000, seed: int = 2026
) -> dict[str, np.ndarray]:
    """Draw parameter tuples from the PyMC posterior for Stage 2 Monte Carlo."""
    rng = np.random.default_rng(seed)
    post = idata.posterior
    mu_s = post["mu"].values.ravel()
    sigma_s = post["sigma"].values.ravel()
    nu_s = post["nu_minus_2"].values.ravel() + 2.0

    idx = rng.integers(0, len(mu_s), size=n_paths)
    return {"mu": mu_s[idx], "sigma": sigma_s[idx], "nu": nu_s[idx]}
