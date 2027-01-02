"""Baseline household spending for a simulation run, including rent when the household rents."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np

from household_planner.config import (
    EstateChargeSettings,
    GrowthSetting,
    MarketPriors,
    SavingsPot,
    SpendingConfig,
    SpendingItem,
    StartingHousehold,
)
from household_planner.draws import DrawSource
from household_planner.growth import MONTHS_PER_YEAR, driver_path, growth_index, spending_index
from household_planner.inflation import EstateChargeConfig, RpiWedgeConfig, step_estate_charge
from household_planner.ledger import Account, Growth, Outflow
from household_planner.macro import Inflation

if TYPE_CHECKING:
    from household_planner.engine import MonthState
    from household_planner.events.base import MonthContext, Phase
    from household_planner.ledger import HouseholdState

GOAL_PREFIX = "spending_goal:"
"""Prefix of a savings pot's account name and of a goal's growth draw source."""


def goal_name(goal_id: str) -> str:
    """Return the account and draw-source name kept from the earlier spending goal."""
    return f"{GOAL_PREFIX}{goal_id}"


def growth_from_start(
    setting: GrowthSetting, month: int, start: int, inflation: Any, opening: np.ndarray | float
) -> np.ndarray | float:
    """Return growth from `start` through `month`, counting `month - start + 1` months.

    `opening` is the driver's index at the start of month `start`. Month 0 uses the same
    growth as an item in the starting setup.
    """
    if start == 0:
        return growth_index(setting, month, inflation)
    years = (month - start + 1) / MONTHS_PER_YEAR
    if setting.mode == "fixed":
        return (1.0 + setting.rate) ** years
    relative = driver_path(setting, inflation).cumulative / opening
    if setting.rate == 0.0:
        return relative
    yearly = relative ** (1.0 / years) - 1.0 + setting.rate
    return np.maximum(0.0, 1.0 + yearly) ** years


class Spending:
    """Monthly baseline spending for one simulation run.

    Args:
        config: Household spending inputs.
        estate: Estate charge inputs.
        priors: Market assumptions.
        draws: The run's draw source.
        n_paths: Number of simulated paths.
        use_estate_charge: Whether to add the estate charge on top of fixed bills.
        rent_monthly_gbp: Monthly rent in today's money, or `None` when the household has a
            mortgage.
    """

    def __init__(
        self,
        config: SpendingConfig,
        estate: EstateChargeSettings,
        priors: MarketPriors,
        draws: DrawSource,
        n_paths: int,
        use_estate_charge: bool,
        rent_monthly_gbp: float | None = None,
    ) -> None:
        self._config = config
        self._draws = draws
        self._rent = rent_monthly_gbp
        self._bills_multiplier = priors.fixed_bills_cpi_multiplier
        self._use_estate_charge = use_estate_charge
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
        """Return this month's living costs, held at or above their floor.

        Without `living_growth`, noise varies around the level indexed with cumulative CPI.
        The noise and the floor affect only this month.
        """
        config = self._config
        if (growth := config.living_growth) is not None:
            living = self._grown(config.living_monthly_gbp, growth, inflation, "spending.living")
            return np.maximum(config.living_floor_monthly_gbp, living)
        level = config.living_monthly_gbp * inflation.cumulative
        noise = self._draws.normal("spending.living", 0.0, config.living_noise_std_gbp)
        return np.maximum(config.living_floor_monthly_gbp, level + noise)

    def discretionary(self, inflation: Inflation) -> np.ndarray:
        """Return this month's discretionary spending, indexed with cumulative CPI."""
        config = self._config
        if (growth := config.discretionary_growth) is not None:
            return self._grown(
                config.discretionary_monthly_gbp, growth, inflation, "spending.discretionary"
            )
        return config.discretionary_monthly_gbp * inflation.cumulative

    def rent(self, inflation: Inflation) -> np.ndarray | None:
        """Return this month's rent, indexed with cumulative CPI.

        Returns `None` when the household starts with a mortgage.
        """
        if self._rent is None:
            return None
        return self._rent * inflation.cumulative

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


class SpendingItemRun:
    """A spending item bound to a run."""

    def __init__(
        self,
        item: SpendingItem,
        draws: DrawSource,
        changes: tuple[tuple[str, int], ...] = (),
    ) -> None:
        self._item = item
        self._draws = draws
        self._changes = changes

    def start(self) -> int:
        """Return the first month the item is spent."""
        return 0

    def end(self) -> int | None:
        """Return the first month the item is no longer spent."""
        return self._item.end

    def phases(self) -> tuple[Phase, ...]:
        """Return the phases this item uses."""
        from household_planner.events.base import Phase as RunPhase

        return (RunPhase.SPENDING,)

    def active(self, month: int) -> bool:
        """Return whether the item is spent in `month`."""
        end = self._item.end
        if any(item == self._item.id and start <= month for item, start in self._changes):
            return False
        return month >= 0 and (end is None or month < end)

    def step(self, phase: Phase, month: MonthContext) -> None:
        """Spend this month's amount."""
        from household_planner.events.base import Phase as RunPhase

        if phase is not RunPhase.SPENDING or not self.active(month.month):
            return
        state: MonthState = month.state
        item = self._item
        index = spending_index(
            item.growth, month.month, state.inflation, self._draws, goal_name(item.id)
        )
        state.ledger.add_outflow(Outflow.OUTFLOW_GOALS, item.monthly_gbp * index)


class SavingsPotRun:
    """A savings pot bound to a run."""

    def __init__(self, pot: SavingsPot, account: Account, draws: DrawSource) -> None:
        self._pot = pot
        self._account = account
        self._draws = draws

    def start(self) -> int:
        """Return the first month the pot is filled."""
        return 0 if self._pot.start is None else self._pot.start

    def end(self) -> int | None:
        """Return the first month the pot stops filling."""
        return self._pot.end

    def phases(self) -> tuple[Phase, ...]:
        """Return the phases this pot uses."""
        from household_planner.events.base import Phase as RunPhase

        return (RunPhase.SAVING,)

    def active(self, month: int) -> bool:
        """Return whether the pot is filled in `month`."""
        end = self._pot.end
        return month >= self.start() and (end is None or month < end)

    def step(self, phase: Phase, month: MonthContext) -> None:
        """Add this month's saving, up to the target."""
        from household_planner.events.base import Phase as RunPhase

        if phase is not RunPhase.SAVING or not self.active(month.month):
            return
        state: MonthState = month.state
        pot = self._pot
        amount: np.ndarray | float = pot.monthly_gbp
        if pot.growth is not None:
            index = spending_index(
                pot.growth, month.month, state.inflation, self._draws, goal_name(pot.id)
            )
            amount = pot.monthly_gbp * index
        room = np.maximum(0.0, pot.target_gbp - self._account.balance)
        state.ledger.add_surplus_saving(goal_name(pot.id), np.minimum(amount, room))


def bind_goals(
    household: StartingHousehold,
    state: HouseholdState,
    draws: DrawSource,
    changes: tuple[tuple[str, int], ...] = (),
) -> tuple[SpendingItemRun | SavingsPotRun, ...]:
    """Declare each savings pot's account and bind the household's items and pots."""
    items = tuple(SpendingItemRun(item, draws, changes) for item in household.spending.items)
    pots = []
    for pot in household.savings_pots:
        account = state.declare_account(
            goal_name(pot.id), Growth.NONE, liquid=True, cap=pot.target_gbp
        )
        pots.append(SavingsPotRun(pot, account, draws))
    return (*items, *pots)
