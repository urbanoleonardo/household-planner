"""Baseline household spending for a simulation run."""

from __future__ import annotations

import numpy as np

from household_planner.config import (
    EstateChargeSettings,
    GrowthSetting,
    MarketPriors,
    SpendingConfig,
)
from household_planner.draws import DrawSource
from household_planner.growth import growth_index, spending_index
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

    def _grown(
        self, amount: float, growth: GrowthSetting, inflation: Inflation, source: str
    ) -> np.ndarray:
        """Return an amount scaled by its growth setting for this month."""
        index = spending_index(growth, self._draws.month, inflation, self._draws, source)
        return np.asarray(amount * index)

    def fixed_bills(self, inflation: Inflation) -> np.ndarray:
        """Raise fixed bills by this month's CPI and return them."""
        if (growth := self._config.fixed_bills_growth) is not None:
            return self._grown(
                self._config.fixed_bills_monthly_gbp, growth, inflation, "spending.fixed_bills"
            )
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
        if (growth := config.living_growth) is not None:
            living = self._grown(config.living_monthly_gbp, growth, inflation, "spending.living")
            return np.maximum(config.living_floor_monthly_gbp, living)
        self._living = np.maximum(
            config.living_floor_monthly_gbp,
            self._living * (1.0 + inflation.monthly)
            + self._draws.normal("spending.living", 0.0, config.living_noise_std_gbp),
        )
        return self._living

    def discretionary(self, inflation: Inflation) -> np.ndarray:
        """Return this month's discretionary spending, indexed with cumulative CPI."""
        config = self._config
        if (growth := config.discretionary_growth) is not None:
            return self._grown(
                config.discretionary_monthly_gbp, growth, inflation, "spending.discretionary"
            )
        return config.discretionary_monthly_gbp * inflation.cumulative

    def shock(self, inflation: Inflation | None = None) -> np.ndarray | float:
        """Draw this month's one-off costs, which are zero on paths without a shock.

        With `shock_growth`, the costs are their expected monthly amount scaled by that growth.
        Turning its variation on scales the random draws instead.
        """
        config = self._config
        if (growth := config.shock_growth) is not None:
            if inflation is None:
                raise ValueError("One-off costs with shock_growth need this month's inflation.")
            index = growth_index(growth, self._draws.month, inflation)
            if growth.variation_std == 0.0:
                size = (config.shock_min_gbp + config.shock_max_gbp) / 2.0
                return config.shock_annual_probability / 12.0 * size * index
            return self._random_shock() * index
        return self._random_shock()

    def _random_shock(self) -> np.ndarray:
        """Draw one-off costs at their configured frequency and size."""
        config = self._config
        return (self._draws.random("spending.shock") < (config.shock_annual_probability / 12.0)) * (
            self._draws.uniform("spending.shock_size", config.shock_min_gbp, config.shock_max_gbp)
        )
