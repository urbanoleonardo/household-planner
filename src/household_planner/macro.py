"""Inflation and investment returns for a simulation run."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from household_planner.config import MarketPriors
from household_planner.draws import DrawSource


@dataclass(frozen=True)
class Inflation:
    """CPI inflation for one simulated month.

    Attributes:
        annual: Annual CPI rate drawn for this month.
        monthly: The same rate as a monthly rate.
        cumulative: CPI index since the start of the simulation, including this month.
    """

    annual: np.ndarray
    monthly: np.ndarray
    cumulative: np.ndarray


def cash_isa_monthly_rate(priors: MarketPriors) -> float:
    """Return the monthly cash ISA rate, after applying the annual floor."""
    annual = max(
        priors.cash_isa_rate_floor,
        priors.central_bank_rate_initial + priors.cash_isa_tracker_spread,
    )
    return (1.0 + annual) ** (1.0 / 12.0) - 1.0


class Macro:
    """Market and inflation draws for one simulation run.

    Creating it draws the shared macro shock, so create it before any other draw.

    Args:
        priors: Market assumptions.
        draws: The run's draw source.
        n_paths: Number of simulated paths.
    """

    def __init__(self, priors: MarketPriors, draws: DrawSource, n_paths: int) -> None:
        self._priors = priors
        self._draws = draws
        self.shared_shock = draws.normal("macro.shared", 0.0, 1.0)
        self._cumulative = np.ones(n_paths)

    def inflation(self, month: int) -> Inflation:
        """Draw this month's CPI and add it to the cumulative index."""
        priors = self._priors
        corr = priors.macro_correlation
        year = min(month // 12, len(priors.cpi_path) - 1)
        z_cpi = corr * self.shared_shock + np.sqrt(1.0 - corr**2) * self._draws.normal(
            "macro.cpi", 0.0, 1.0
        )
        annual = np.clip(priors.cpi_path[year] + priors.cpi_std * z_cpi, *priors.cpi_bounds)
        monthly = (1.0 + annual) ** (1.0 / 12.0) - 1.0
        self._cumulative = self._cumulative * (1.0 + monthly)
        return Inflation(annual=annual, monthly=monthly, cumulative=self._cumulative)

    def isa_return(self) -> np.ndarray:
        """Draw this month's fat-tailed ISA return."""
        priors = self._priors
        df = priors.isa_tail_df
        loading = priors.isa_macro_loading * priors.macro_correlation
        z_t = self._draws.standard_t("macro.isa", df) / np.sqrt(df / (df - 2.0))
        z_isa = -loading * self.shared_shock + np.sqrt(1.0 - loading**2) * z_t
        return priors.isa_return_mean / 12.0 + (priors.isa_return_std / np.sqrt(12.0)) * z_isa

    def pension_return(self) -> np.ndarray:
        """Draw this month's pension return."""
        priors = self._priors
        return self._draws.normal(
            "macro.pension",
            priors.pension_return_mean / 12.0,
            priors.pension_return_std / np.sqrt(12.0),
        )
