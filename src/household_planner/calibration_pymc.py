"""Stage 1: Bayesian calibration of market & macro priors using PyMC."""

from __future__ import annotations

from typing import Any

import arviz as az
import numpy as np
import pymc as pm
import xarray as xr

from household_planner.fits import Diagnostics
from household_planner.model_helpers import MAX_PERSISTENCE, Prior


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


def fit_fat_tailed_ar1(
    rates: np.ndarray,
    prior: Prior,
    n_draws: int = 4_000,
    seed: int = 2026,
    tune: int = 1_000,
) -> tuple[dict[str, np.ndarray], Diagnostics]:
    """Fit a yearly autoregression with Student-t shocks and return draws and diagnostics."""
    rates = np.asarray(rates, dtype=float)
    chains = 4
    with pm.Model():
        mean = pm.Normal("mean", mu=prior.mean, sigma=prior.mean_sd)
        persistence = pm.TruncatedNormal(
            "persistence",
            mu=prior.persistence,
            sigma=prior.persistence_sd,
            lower=0.0,
            upper=MAX_PERSISTENCE,
        )
        scale = pm.HalfNormal("shock_scale", sigma=prior.shock_sd * 1.25)
        tail = pm.Deterministic("tail_df", pm.Gamma("tail_excess", alpha=2.0, beta=0.1) + 2.0)
        expected = mean + persistence * (rates[:-1] - mean)
        pm.StudentT("obs", nu=tail, mu=expected, sigma=scale, observed=rates[1:])
        idata = pm.sample(
            draws=-(-n_draws // chains),
            tune=tune,
            chains=chains,
            cores=1,
            random_seed=seed,
            target_accept=0.95,
            progressbar=False,
        )
    names = ["mean", "persistence", "shock_scale", "tail_df"]
    summary: Any = az.summary(idata, var_names=names, round_to="none")
    diagnostics = Diagnostics(
        max_r_hat=float(summary["r_hat"].max()),
        min_effective_sample_size=float(summary["ess_bulk"].min()),
        divergences=int(idata.sample_stats["diverging"].values.sum()),
    )
    draws = {name: idata.posterior[name].values.ravel()[:n_draws] for name in names}
    return draws, diagnostics
