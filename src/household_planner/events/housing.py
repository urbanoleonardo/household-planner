"""The `housing` life-event primitive."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar

import numpy as np

from household_planner.config import NON_NEGATIVE, POSITIVE, SHARE, check_event_values
from household_planner.events.base import (
    Claim,
    EventConfig,
    MonthContext,
    Phase,
    ResolvedEvent,
    RunContext,
    ScenarioView,
)
from household_planner.house_prices import HOUSE_PRICES
from household_planner.ledger import ISA, Growth, Ledger, Outflow
from household_planner.market_paths import HOME_VALUE_GROWTH, MORTGAGE_RATE
from household_planner.tax_and_mortgage import (
    loan_for_payment,
    ltv_rate_spread,
    monthly_pmt,
    solve_max_house,
)

if TYPE_CHECKING:
    from household_planner.engine import MonthState, RunState

HOUSE_REPORTS = ("home_budget_1", "home_budget_2", "home_budget_3")
"""Result fields for the house budgets, in report order."""
LTV_MODES = ("lump_always", "lump_if_under_trigger")
LTV_POT = "ltv_pot"


@dataclass(frozen=True)
class RemortgageConfig:
    """How the existing mortgage is refinanced."""

    offset_months: int
    ltv_pot_monthly_gbp: float
    target_ltv: float
    interval_months: int
    ltv_mode: str
    lump_trigger_gbp: float


@dataclass(frozen=True)
class HousingGoalConfig:
    """Inputs for the budget of a future home purchase."""

    contingency_gbp: float
    max_monthly_mortgage_gbp: float
    mortgage_term_months: int
    move_fees_gbp: float
    report_offsets_months: tuple[int, ...]


@dataclass(frozen=True)
class HousingConfig:
    """Settings of a `housing` event."""

    remortgage: RemortgageConfig
    goal: HousingGoalConfig


def _median(values: np.ndarray) -> float:
    """Return the median across paths."""
    return float(np.percentile(values, 50))


class HousingInstance:
    """A `housing` event bound to a run."""

    def __init__(self, event: ResolvedEvent[HousingConfig], run: RunState) -> None:
        self._run = run
        self._state = run.household
        self._remortgage = event.config.remortgage
        self._goal = event.config.goal
        self._fitted_prices = HOUSE_PRICES in run.macro.processes
        start = event.timing.start
        self._first = start + self._remortgage.offset_months
        self._report_months = tuple(start + offset for offset in self._goal.report_offsets_months)
        self._reserve = run.emergency.later_target_gbp + self._goal.contingency_gbp
        self._pot = self._state.declare_account(
            LTV_POT, Growth.CASH_ISA, liquid=True, transfer_after=Outflow.MORTGAGE, before=ISA
        )
        self._supplied = run.macro.supplied_paths
        if self._supplied is not None:
            months = [
                m for m in range(self._first, self._supplied.months) if event.timing.is_active(m)
            ]
            interval = self._remortgage.interval_months
            self._supplied.require(
                MORTGAGE_RATE, [m for m in months if (m - self._first) % interval == 0]
            )
            self._supplied.require(
                HOME_VALUE_GROWTH,
                [m for m in months if m > self._first and (m - self._first) % 12 == 0],
            )

    def step(self, phase: Phase, month: MonthContext) -> None:
        """Update the home value, refinance, save into the LTV pot, or report the budget."""
        state: MonthState = month.state
        m = month.month
        if phase is Phase.HOME_VALUE:
            if not self._fitted_prices:
                self._update_home_value(m)
        elif phase is Phase.FINANCING:
            if m >= self._first and (m - self._first) % self._remortgage.interval_months == 0:
                self._refinance(m, state.ledger)
        elif phase is Phase.SAVING:
            if m < self._first:
                state.ledger.add_transfer(LTV_POT, self._remortgage.ltv_pot_monthly_gbp)
        elif phase is Phase.REPORT and m in self._report_months:
            budget = self._budget(state.inflation.cumulative)
            for name, report_month in zip(HOUSE_REPORTS, self._report_months, strict=True):
                if report_month == m:
                    state.ledger.reports[name] = budget

    def _update_home_value(self, month: int) -> None:
        """Value the home at the first remortgage and grow it each year after."""
        priors = self._run.priors
        draws = self._run.draws
        state = self._state
        if month == self._first:
            corr = priors.macro_correlation
            z_val = -corr * self._run.macro.shared_shock + np.sqrt(1.0 - corr**2) * draws.normal(
                "housing.valuation", 0.0, 1.0
            )
            state.home_value = state.home_value * np.clip(
                priors.remortgage_valuation_mean + priors.remortgage_valuation_std * z_val,
                *priors.remortgage_valuation_bounds,
            )
        elif month > self._first and (month - self._first) % 12 == 0:
            raw = draws.normal(
                "housing.home_value_growth",
                priors.home_value_growth_mean,
                priors.home_value_growth_std,
            )
            growth = np.clip(raw, *priors.home_value_growth_bounds)
            if self._supplied is not None and HOME_VALUE_GROWTH in self._supplied:
                growth = 1.0 + self._supplied.now(HOME_VALUE_GROWTH)
            state.home_value *= growth
            if (paths := self._run.macro.market_paths) is not None:
                paths.observe(HOME_VALUE_GROWTH, growth - 1.0, clipped=growth != raw)

    def _pay_down(self) -> None:
        """Pay down the mortgage toward the target LTV at the first remortgage."""
        config = self._remortgage
        state = self._state
        needed = np.maximum(0.0, state.mortgage.balance - config.target_ltv * state.home_value)
        pot = self._pot.balance
        if config.ltv_mode == "lump_always":
            lump = np.minimum(needed, pot + np.maximum(0.0, state.account(ISA).balance))
        else:
            lump = np.where(needed <= config.lump_trigger_gbp, np.minimum(needed, pot), 0.0)
        state.pay_down_mortgage(lump, LTV_POT)

    def _refinance(self, month: int, ledger: Ledger) -> None:
        """Draw a new mortgage rate and recompute the payment."""
        priors = self._run.priors
        loan = self._state.mortgage
        if month == self._first:
            self._pay_down()

        ltv = loan.balance / self._state.home_value
        rates = self._run.macro.interest_rates
        loan.rate = self._fixed_rate(ltv) if rates is None else rates.mortgage_rate(ltv)
        loan.payment = monthly_pmt(
            loan.balance,
            loan.rate,
            np.maximum(loan.remaining_months, priors.min_remaining_term_months),
        )
        if month == self._first:
            ledger.reports["ltv_within_threshold_pct"] = float(
                np.mean(ltv <= priors.ltv_report_threshold) * 100.0
            )
            ledger.reports["remortgage_payment_p50"] = _median(loan.payment)

    def _fixed_rate(self, ltv: np.ndarray) -> np.ndarray:
        """Draw a mortgage rate from the fixed assumptions."""
        priors = self._run.priors
        corr = priors.macro_correlation
        z_rate = corr * self._run.macro.shared_shock + np.sqrt(1.0 - corr**2) * (
            self._run.draws.normal("housing.mortgage_rate", 0.0, 1.0)
        )
        position = 1.0 / (1.0 + np.exp(-priors.mortgage_rate_mapping_slope * z_rate))
        u_rate = np.clip(position, *priors.mortgage_rate_mapping_bounds)
        lo, md, hi = priors.mortgage_rate_triangle
        fc = (md - lo) / (hi - lo)
        r_base = np.where(
            u_rate < fc,
            lo + np.sqrt(u_rate * (hi - lo) * (md - lo)),
            hi - np.sqrt((1.0 - u_rate) * (hi - lo) * (hi - md)),
        )
        if self._supplied is not None and MORTGAGE_RATE in self._supplied:
            r_base = self._supplied.now(MORTGAGE_RATE)
        if (paths := self._run.macro.market_paths) is not None:
            paths.observe(MORTGAGE_RATE, r_base, clipped=u_rate != position)
        return np.clip(r_base + ltv_rate_spread(ltv), *priors.mortgage_rate_bounds)

    def _budget(self, cpi_cum: np.ndarray) -> float:
        """Return the median budget for a future home."""
        goal = self._goal
        state = self._state
        loan = state.mortgage
        max_loan = loan_for_payment(
            goal.max_monthly_mortgage_gbp, loan.rate, goal.mortgage_term_months
        )
        equity = np.maximum(0.0, state.home_value - loan.balance) / cpi_cum
        usable = (
            max(0.0, _median(equity)) + _median(state.liquid_wealth() / cpi_cum) - self._reserve
        )
        return solve_max_house(
            _median(max_loan), usable, goal.move_fees_gbp, self._run.jurisdiction
        )


class HousingPrimitive:
    """Remortgaging of the existing loan and the budget for a future home."""

    type: ClassVar[str] = "housing"
    config_type: ClassVar[type] = HousingConfig
    phases: ClassVar[tuple[Phase, ...]] = (
        Phase.HOME_VALUE,
        Phase.FINANCING,
        Phase.SAVING,
        Phase.REPORT,
    )

    def milestones(self, event: EventConfig[HousingConfig]) -> Mapping[str, int]:
        """Return the first remortgage milestone."""
        return {"remortgage": event.config.remortgage.offset_months}

    def claims(self, event: EventConfig[HousingConfig]) -> tuple[Claim, ...]:
        """Hold the household's housing."""
        return (Claim("housing"),)

    def validate(self, event: ResolvedEvent[HousingConfig], scenario: ScenarioView) -> None:
        """Check that there is one housing event and that its months fall within it."""
        others = [e.id for e in scenario.events if e.type == self.type and e.id != event.id]
        if others:
            raise scenario.error(
                event.id, "type", f"only one housing event is allowed; '{others[0]}' also exists."
            )
        remortgage, goal = event.config.remortgage, event.config.goal
        check_event_values(
            remortgage,
            {
                "offset_months": NON_NEGATIVE,
                "ltv_pot_monthly_gbp": NON_NEGATIVE,
                "target_ltv": SHARE,
                "interval_months": POSITIVE,
                "lump_trigger_gbp": NON_NEGATIVE,
            },
            scenario.name,
            event.id,
            "config.remortgage",
        )
        check_event_values(
            goal,
            {
                "contingency_gbp": NON_NEGATIVE,
                "max_monthly_mortgage_gbp": NON_NEGATIVE,
                "mortgage_term_months": POSITIVE,
                "move_fees_gbp": NON_NEGATIVE,
            },
            scenario.name,
            event.id,
            "config.goal",
        )
        if remortgage.ltv_mode not in LTV_MODES:
            raise scenario.error(
                event.id,
                "config.remortgage.ltv_mode",
                "must be lump_always or lump_if_under_trigger.",
            )
        if len(goal.report_offsets_months) != len(HOUSE_REPORTS):
            raise scenario.error(
                event.id, "config.goal.report_offsets_months", "must have three months."
            )
        checks = [("config.remortgage.offset_months", remortgage.offset_months, "the remortgage")]
        checks += [
            ("config.goal.report_offsets_months", offset, "house budget report months")
            for offset in goal.report_offsets_months
        ]
        for key, offset, what in checks:
            month = event.timing.start + offset
            if not event.timing.is_active(month):
                raise scenario.error(event.id, key, f"{what} must fall within the event.")

    def bind(self, event: ResolvedEvent[HousingConfig], run: RunContext) -> HousingInstance:
        """Declare the LTV pot."""
        return HousingInstance(event, run.state)
