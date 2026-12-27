"""Baseline household spending for a simulation run."""

from __future__ import annotations

import numpy as np

from household_planner.config import EstateChargeSettings, MarketPriors, SpendingConfig
from household_planner.draws import DrawSource
from household_planner.inflation import EstateChargeConfig, RpiWedgeConfig, step_estate_charge
from household_planner.macro import Inflation


class Spending:
    """Monthly baseline spending for one simulation run.

    Args:
        config: Household spending inputs.
        estate: Estate charge inputs.
        priors: Market assumptions.
        draws: The run's draw source.
        n_paths: Number of simulated paths.
        use_estate_charge: Whether to add the estate charge on top of fixed bills.
    """

    def __init__(
        self,
        config: SpendingConfig,
        estate: EstateChargeSettings,
        priors: MarketPriors,
        draws: DrawSource,
        n_paths: int,
        use_estate_charge: bool,
    ) -> None:
        self._config = config
        self._draws = draws
        self._bills_multiplier = priors.fixed_bills_cpi_multiplier
        self._use_estate_charge = use_estate_charge
        self._living = np.full(n_paths, config.living_monthly_gbp)
        self._fixed_bills = np.full(n_paths, config.fixed_bills_monthly_gbp)
        self._estate_charge = np.full(n_paths, estate.initial_monthly_gbp)
        self._estate_cfg = EstateChargeConfig(
            initial_monthly_gbp=estate.initial_monthly_gbp,
            index_type=estate.index_type,
            fixed_annual_pct=estate.fixed_annual_pct,
            annual_reset_month=estate.annual_reset_month,
        )
        self._wedge_cfg = RpiWedgeConfig(
            wedge_pre_2030=priors.rpi_wedge_pre_reform,
            wedge_post_2030=priors.rpi_wedge_post_reform,
            reform_month_offset=priors.rpi_reform_month_offset,
        )

    def fixed_bills(self, inflation: Inflation) -> np.ndarray:
        """Raise fixed bills by this month's CPI and return them."""
        self._fixed_bills = self._fixed_bills * (1.0 + inflation.monthly * self._bills_multiplier)
        return self._fixed_bills

    def estate_charge(self, month: int, inflation: Inflation) -> np.ndarray:
        """Step the estate charge for this month and return it."""
        self._estate_charge = step_estate_charge(
            self._estate_charge, inflation.annual, month, self._estate_cfg, self._wedge_cfg
        )
        return self._estate_charge

    def bills(self, month: int, inflation: Inflation) -> np.ndarray:
        """Return this month's fixed bills, plus the estate charge when it is on."""
        fixed_bills = self.fixed_bills(inflation)
        if self._use_estate_charge:
            return fixed_bills + self.estate_charge(month, inflation)
        return fixed_bills

    def living(self, inflation: Inflation) -> np.ndarray:
        """Raise living costs by CPI, add noise, and return them above their floor."""
        config = self._config
        self._living = np.maximum(
            config.living_floor_monthly_gbp,
            self._living * (1.0 + inflation.monthly)
            + self._draws.normal("spending.living", 0.0, config.living_noise_std_gbp),
        )
        return self._living

    def discretionary(self, inflation: Inflation) -> np.ndarray:
        """Return this month's discretionary spending, indexed with cumulative CPI."""
        return self._config.discretionary_monthly_gbp * inflation.cumulative

    def shock(self) -> np.ndarray:
        """Draw this month's one-off costs, which are zero on paths without a shock."""
        config = self._config
        return (self._draws.random("spending.shock") < (config.shock_annual_probability / 12.0)) * (
            self._draws.uniform("spending.shock_size", config.shock_min_gbp, config.shock_max_gbp)
        )
