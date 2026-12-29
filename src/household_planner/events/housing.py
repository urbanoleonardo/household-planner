"""The current home's remortgaging and the `new_home` budget primitive.

A rent household does not remortgage. Its New home check uses zero current equity and
mortgage balance, the event's payment limit and term, and the market mortgage rate with no
loan-to-value premium.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar

import numpy as np

from household_planner.config import (
    NON_NEGATIVE,
    POSITIVE,
    RemortgageConfig,
    StartingHousehold,
    check_event_values,
)
from household_planner.events.base import (
    Claim,
    EventConfig,
    Month,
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
LTV_POT = "ltv_pot"
FITTED_NEW_HOME_LTV = 0.75
"""Loan-to-value of the fitted mortgage rate used for a rent household's New home check."""


def _median(values: np.ndarray) -> float:
    """Return the median across paths."""
    return float(np.percentile(values, 50))


def _fixed_market_mortgage_rate(run: RunState) -> np.ndarray:
    """Draw the fixed-assumption mortgage rate before any loan-to-value spread."""
    priors = run.priors
    corr = priors.macro_correlation
    z_rate = corr * run.macro.shared_shock + np.sqrt(1.0 - corr**2) * (
        run.draws.normal("housing.mortgage_rate", 0.0, 1.0)
    )
    position = 1.0 / (1.0 + np.exp(-priors.mortgage_rate_mapping_slope * z_rate))
    u_rate = np.clip(position, *priors.mortgage_rate_mapping_bounds)
    lo, md, hi = priors.mortgage_rate_triangle
    fc = (md - lo) / (hi - lo)
    rate = np.where(
        u_rate < fc,
        lo + np.sqrt(u_rate * (hi - lo) * (md - lo)),
        hi - np.sqrt((1.0 - u_rate) * (hi - lo) * (hi - md)),
    )
    supplied = run.macro.supplied_paths
    if supplied is not None and MORTGAGE_RATE in supplied:
        rate = supplied.now(MORTGAGE_RATE)
    if (paths := run.macro.market_paths) is not None:
        paths.observe(MORTGAGE_RATE, rate, clipped=u_rate != position)
    return np.clip(rate, *priors.mortgage_rate_bounds)


def market_mortgage_rate(run: RunState) -> np.ndarray:
    """Return the market mortgage rate for a new loan, with no loan-to-value premium.

    With saved interest-rate fits, this is that year's 75% loan-to-value rate. Without those
    fits, it is the fixed assumptions' rate at the 85% reference, held within the market
    bounds. A supplied mortgage-rate path is that market rate.
    """
    supplied = run.macro.supplied_paths
    if supplied is not None and MORTGAGE_RATE in supplied:
        return np.clip(supplied.now(MORTGAGE_RATE), *run.priors.mortgage_rate_bounds)
    rates = run.macro.interest_rates
    if rates is not None:
        return rates.mortgage_rate(np.full(run.household.n_paths, FITTED_NEW_HOME_LTV))
    return _fixed_market_mortgage_rate(run)


@dataclass(frozen=True)
class NewHomeConfig:
    """Inputs for a planned new home and its budget checks.

    The budget is checked at the event's start and at each earlier check. Those earlier
    months may fall before the event starts. Checks map in date order onto `HOUSE_REPORTS`.
    """

    contingency_gbp: float
    max_monthly_mortgage_gbp: float
    mortgage_term_months: int
    move_fees_gbp: float
    earlier_checks: tuple[Month, ...]


def budget_months(event: ResolvedEvent[NewHomeConfig], scenario: ScenarioView) -> tuple[int, ...]:
    """Return the new home's budget-check months in date order."""
    months = [event.timing.start]
    for i, value in enumerate(event.config.earlier_checks):
        months.append(scenario.resolve_month(value, event.id, f"config.earlier_checks[{i}]"))
    return tuple(sorted(months))


class HomeInstance:
    """Remortgaging of the current home, bound to a run."""

    def __init__(self, remortgage: RemortgageConfig, run: RunState) -> None:
        self._run = run
        self._state = run.household
        self._remortgage = remortgage
        self._fitted_prices = HOUSE_PRICES in run.macro.processes
        self._first = remortgage.fixed_until
        self._pot = self._state.declare_account(
            LTV_POT, Growth.CASH_ISA, liquid=True, transfer_after=Outflow.MORTGAGE, before=ISA
        )
        self._supplied = run.macro.supplied_paths
        if self._supplied is not None:
            months = list(range(self._first, self._supplied.months))
            interval = remortgage.interval_months
            self._supplied.require(
                MORTGAGE_RATE, [m for m in months if (m - self._first) % interval == 0]
            )
            self._supplied.require(
                HOME_VALUE_GROWTH,
                [m for m in months if m > self._first and (m - self._first) % 12 == 0],
            )

    def phases(self) -> tuple[Phase, ...]:
        """Return the phases remortgaging uses."""
        return (Phase.HOME_VALUE, Phase.FINANCING, Phase.SAVING)

    def step(self, phase: Phase, month: MonthContext) -> None:
        """Update the home value, refinance, or save into the LTV pot."""
        state: MonthState = month.state
        m = month.month
        if phase is Phase.HOME_VALUE:
            if not self._fitted_prices:
                self._update_home_value(m)
        elif phase is Phase.FINANCING:
            if m >= self._first and (m - self._first) % self._remortgage.interval_months == 0:
                self._refinance(m, state.ledger)
        elif phase is Phase.SAVING and m < self._first:
            state.ledger.add_transfer(LTV_POT, self._remortgage.ltv_pot_monthly_gbp)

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


def bind_home(household: StartingHousehold, run: Any) -> HomeInstance | None:
    """Bind remortgaging of the current home, or `None` when it does not remortgage."""
    mortgage = household.mortgage
    remortgage = None if mortgage is None else mortgage.remortgage
    if remortgage is None:
        return None
    return HomeInstance(remortgage, run)


class NewHomeInstance:
    """A `new_home` event bound to a run."""

    def __init__(self, event: ResolvedEvent[NewHomeConfig], run: RunContext) -> None:
        self._run = run.state
        self._state = run.state.household
        self._goal = event.config
        self._months = budget_months(event, run.scenario)
        self._reserve = run.state.emergency.later_target_gbp + self._goal.contingency_gbp
        self._renting = not self._state.owns_home
        supplied = self._run.macro.supplied_paths
        if self._renting and supplied is not None:
            supplied.require(MORTGAGE_RATE, self._months)

    def outside(self, month: int) -> bool:
        """Return whether a budget check falls in `month`."""
        return month in self._months

    def step(self, phase: Phase, month: MonthContext) -> None:
        """Report the house budget on each check month."""
        if phase is not Phase.REPORT or month.month not in self._months:
            return
        state: MonthState = month.state
        budget = self._budget(state.inflation.cumulative)
        for name, report_month in zip(HOUSE_REPORTS, self._months, strict=False):
            if report_month == month.month:
                state.ledger.reports[name] = budget

    def _budget(self, cpi_cum: np.ndarray) -> float:
        """Return the median budget for a future home."""
        goal = self._goal
        state = self._state
        if self._renting:
            rate = market_mortgage_rate(self._run)
            equity = np.zeros_like(cpi_cum)
        else:
            loan = state.mortgage
            rate = loan.rate
            equity = np.maximum(0.0, state.home_value - loan.balance) / cpi_cum
        max_loan = loan_for_payment(goal.max_monthly_mortgage_gbp, rate, goal.mortgage_term_months)
        usable = (
            max(0.0, _median(equity)) + _median(state.liquid_wealth() / cpi_cum) - self._reserve
        )
        return solve_max_house(
            _median(max_loan), usable, goal.move_fees_gbp, self._run.jurisdiction
        )


class NewHomePrimitive:
    """The budget for a planned new home."""

    type: ClassVar[str] = "new_home"
    config_type: ClassVar[type] = NewHomeConfig
    phases: ClassVar[tuple[Phase, ...]] = (Phase.REPORT,)

    def milestones(self, event: EventConfig[NewHomeConfig]) -> Mapping[str, int]:
        """Return no extra milestones."""
        return {}

    def claims(self, event: EventConfig[NewHomeConfig]) -> tuple[Claim, ...]:
        """Hold the household's planned move."""
        return (Claim("housing"),)

    def validate(self, event: ResolvedEvent[NewHomeConfig], scenario: ScenarioView) -> None:
        """Check that there is one new home and that its checks fall before it starts."""
        others = [e.id for e in scenario.events if e.type == self.type and e.id != event.id]
        if others:
            raise scenario.error(
                event.id, "type", f"only one new home event is allowed; '{others[0]}' also exists."
            )
        goal = event.config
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
            "config",
        )
        if len(goal.earlier_checks) > 2:
            raise scenario.error(event.id, "config.earlier_checks", "must have at most two months.")
        months = []
        for i, value in enumerate(goal.earlier_checks):
            month = scenario.resolve_month(value, event.id, f"config.earlier_checks[{i}]")
            if month < 0 or month >= event.timing.start:
                raise scenario.error(
                    event.id,
                    f"config.earlier_checks[{i}]",
                    "must fall before the new home starts.",
                )
            months.append(month)
        if len(set(months)) != len(months):
            raise scenario.error(event.id, "config.earlier_checks", "must be unique.")

    def bind(self, event: ResolvedEvent[NewHomeConfig], run: RunContext) -> NewHomeInstance:
        """Bind the budget checks."""
        return NewHomeInstance(event, run)
