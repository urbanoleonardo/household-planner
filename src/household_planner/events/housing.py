"""The current home's remortgaging and the `new_home` purchase primitive.

A rent household does not remortgage. Its New home check uses zero current equity and
mortgage balance, the event's payment limit and term, and the market mortgage rate with no
loan-to-value premium. The purchase itself uses the new loan's loan-to-value rate.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar

import numpy as np

from household_planner.config import (
    NON_NEGATIVE,
    POSITIVE,
    SHARE,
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
from household_planner.events.job import base_salaries
from household_planner.growth import carry_forward, carry_forward_factor
from household_planner.house_prices import HOUSE_PRICES
from household_planner.ledger import ISA, Growth, HouseholdState, Ledger, Outflow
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
PRICE_REPORTS = ("home_price_1", "home_price_2", "home_price_3")
"""Reports of the median new home price at each budget check, in the same order."""
COULD_NOT_BUY = "could_not_buy_pct"
"""Result field for the share of futures that could not buy the new home."""
LTV_POT = "ltv_pot"
FITTED_NEW_HOME_LTV = 0.75
"""Loan-to-value of the fitted mortgage rate used for a rent household's New home check."""
AMOUNT_BASES = ("today", "start_month")
FITTED_BANDS = (0.60, 0.75, 0.85, 0.90, 0.95, 1.0)
FIXED_BANDS = (0.60, 0.75, 0.85, 0.90, 1.0)
DEFAULT_SELLING_COST_RATE = 0.10
DEFAULT_MAX_LOAN_TO_INCOME = 4.5
DEFAULT_MAX_LTV = 0.95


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


def purchase_mortgage_rate(run: RunState, ltv: np.ndarray) -> np.ndarray:
    """Return the purchase mortgage rate for each loan-to-value ratio."""
    supplied = run.macro.supplied_paths
    rates = run.macro.interest_rates
    if supplied is not None and MORTGAGE_RATE in supplied:
        market = np.clip(supplied.now(MORTGAGE_RATE), *run.priors.mortgage_rate_bounds)
        if rates is not None:
            premium = rates.mortgage_rate(ltv) - rates.mortgage_rate(
                np.full(ltv.shape, FITTED_NEW_HOME_LTV)
            )
            return np.clip(market + premium, *run.priors.mortgage_rate_bounds)
        return np.clip(market + ltv_rate_spread(ltv), *run.priors.mortgage_rate_bounds)
    if rates is not None:
        return rates.mortgage_rate(ltv)
    return np.clip(
        _fixed_market_mortgage_rate(run) + ltv_rate_spread(ltv), *run.priors.mortgage_rate_bounds
    )


def _band_caps(run: RunState) -> tuple[float, ...]:
    """Return the loan-to-value caps used when choosing a purchase loan."""
    if run.macro.interest_rates is not None:
        return FITTED_BANDS
    return FIXED_BANDS


def purchase_loan(
    price: np.ndarray,
    payment_limit: np.ndarray,
    term: int,
    run: RunState,
    limit: np.ndarray | float = np.inf,
    max_ltv: float = 1.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Return the largest matching loan and its rate on each path.

    The loan is at most `limit` and at most `max_ltv` times the price.
    """
    loan = np.zeros_like(price)
    rate = np.zeros_like(price)
    previous = 0.0
    for cap in _band_caps(run):
        band_rate = purchase_mortgage_rate(run, np.full(price.shape, cap))
        affordable = loan_for_payment(payment_limit, band_rate, term)
        candidate = np.minimum(price, np.minimum(affordable, min(cap, max_ltv) * price))
        candidate = np.minimum(candidate, limit)
        take = (candidate > loan) & (candidate > previous * price)
        loan = np.where(take, candidate, loan)
        rate = np.where(take, band_rate, rate)
        previous = cap
    payment_ok = monthly_pmt(loan, rate, np.full(price.shape, float(term))) <= payment_limit + 1e-8
    loan = np.where(payment_ok, loan, 0.0)
    return loan, rate


def transaction_tax(price: np.ndarray, jurisdiction: Any) -> np.ndarray:
    """Return the property transaction tax on each price."""
    return np.array([jurisdiction.property_transaction_tax(float(value)) for value in price])


def accessible_savings(state: HouseholdState) -> np.ndarray:
    """Return cash, the savings pots, and the ISA. The remortgage pot is left out."""
    total = state.cash + state.account(ISA).balance
    for name, account in state.accounts.items():
        if account.liquid and name != ISA and account.growth is Growth.NONE:
            total = total + account.balance
    return total


def take_accessible(state: HouseholdState, amount: np.ndarray, mask: np.ndarray) -> None:
    """Take `amount` from cash, then the savings pots, then the ISA, on `mask` paths."""
    remaining = np.where(mask, np.maximum(amount, 0.0), 0.0)
    from_cash = np.minimum(remaining, np.maximum(state.cash, 0.0))
    state.cash = state.cash - from_cash
    remaining = remaining - from_cash
    sources = [
        account
        for name, account in state.accounts.items()
        if account.liquid and name != ISA and account.growth is Growth.NONE
    ]
    sources.append(state.account(ISA))
    for account in sources:
        taken = np.minimum(remaining, np.maximum(account.balance, 0.0))
        account.balance = account.balance - taken
        remaining = remaining - taken


def scaled_amount(amount: float, basis: str, inflation: Any) -> np.ndarray:
    """Return an amount in the money of the month that uses it."""
    if basis == "today":
        return carry_forward(amount, inflation)
    return np.full_like(carry_forward_factor(inflation), amount, dtype=float)


@dataclass(frozen=True)
class NewHomeConfig:
    """Inputs for a planned new home, its purchase, and its budget checks.

    The home is bought at the event's start. The budget is checked at that start and at each
    earlier check. Those earlier months may fall before the event starts. Checks map in date
    order onto `HOUSE_REPORTS`. `max_loan_to_income` caps the loan as a multiple of household
    gross income, and `None` turns that cap off. `max_ltv` caps it as a share of the price.
    """

    price_gbp: float
    contingency_gbp: float
    max_monthly_mortgage_gbp: float
    mortgage_term_months: int
    move_fees_gbp: float
    earlier_checks: tuple[Month, ...]
    selling_cost_rate: float = DEFAULT_SELLING_COST_RATE
    amount_basis: str = "today"
    max_loan_to_income: float | None = DEFAULT_MAX_LOAN_TO_INCOME
    max_ltv: float = DEFAULT_MAX_LTV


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
            grown = state.home_value * np.clip(
                priors.remortgage_valuation_mean + priors.remortgage_valuation_std * z_val,
                *priors.remortgage_valuation_bounds,
            )
            state.home_value = np.where(state.owns_home, grown, state.home_value)
        elif month > self._first and (month - self._first) % 12 == 0:
            raw = draws.normal(
                "housing.home_value_growth",
                priors.home_value_growth_mean,
                priors.home_value_growth_std,
            )
            growth = np.clip(raw, *priors.home_value_growth_bounds)
            if self._supplied is not None and HOME_VALUE_GROWTH in self._supplied:
                growth = 1.0 + self._supplied.now(HOME_VALUE_GROWTH)
            state.home_value = np.where(
                state.owns_home, state.home_value * growth, state.home_value
            )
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
        state.pay_down_mortgage(np.where(state.owns_home, lump, 0.0), LTV_POT)

    def _refinance(self, month: int, ledger: Ledger) -> None:
        """Draw a new mortgage rate and recompute the payment."""
        priors = self._run.priors
        loan = self._state.mortgage
        if month == self._first:
            self._pay_down()

        home_value = np.where(self._state.home_value > 0.0, self._state.home_value, 1.0)
        ltv = np.where(self._state.owns_home, loan.balance / home_value, 0.0)
        rates = self._run.macro.interest_rates
        drawn = self._fixed_rate(ltv) if rates is None else rates.mortgage_rate(ltv)
        payment = monthly_pmt(
            loan.balance,
            drawn,
            np.maximum(loan.remaining_months, priors.min_remaining_term_months),
        )
        loan.rate = np.where(self._state.owns_home, drawn, loan.rate)
        loan.payment = np.where(self._state.owns_home, payment, loan.payment)
        if month == self._first:
            owning = self._state.owns_home
            reported = ltv[owning] if np.any(owning) else ltv
            ledger.reports["ltv_within_threshold_pct"] = float(
                np.mean(reported <= priors.ltv_report_threshold) * 100.0
            )
            ledger.reports["remortgage_payment_p50"] = _median(
                loan.payment[owning] if np.any(owning) else loan.payment
            )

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
        self._start = event.timing.start
        self._horizon = run.scenario.horizon
        self._months = budget_months(event, run.scenario)
        self._renting = not bool(np.any(self._state.owns_home))
        self._tried = False
        self._could_not_buy: float | None = None
        supplied = self._run.macro.supplied_paths
        if supplied is not None:
            months = list(self._months)
            if self._start < self._horizon:
                months.append(self._start)
            if self._renting or self._start < self._horizon:
                supplied.require(MORTGAGE_RATE, sorted(set(months)))

    def outside(self, month: int) -> bool:
        """Return whether a budget check falls in `month`."""
        return month in self._months

    def step(self, phase: Phase, month: MonthContext) -> None:
        """Buy the home in the start month, or report a budget check."""
        state: MonthState = month.state
        if phase is Phase.PLANS and month.month == self._start and not self._tried:
            if self._start in self._months:
                self._report_budget(state, month.month)
            self._purchase(state)
            self._tried = True
            return
        if phase is not Phase.REPORT:
            return
        if self._could_not_buy is not None and month.month == self._start:
            state.ledger.reports[COULD_NOT_BUY] = self._could_not_buy
        if month.month not in self._months or month.month == self._start:
            return
        self._report_budget(state, month.month)

    def _scaled(self, amount: float, inflation: Any) -> np.ndarray:
        """Scale an event amount for the month that uses it."""
        return scaled_amount(amount, self._goal.amount_basis, inflation)

    def _price(self) -> np.ndarray:
        """Return the price in this month's money, following house prices from today."""
        price = np.full(self._state.n_paths, float(self._goal.price_gbp))
        if self._goal.amount_basis == "today":
            return price * getattr(self._run, "house_price_index", 1.0)
        return price

    def _income_limit(self, ledger: Ledger) -> np.ndarray:
        """Return the largest loan household gross income allows on each path."""
        multiple = self._goal.max_loan_to_income
        if multiple is None:
            return np.full(self._state.n_paths, np.inf)
        return np.full(self._state.n_paths, multiple * base_salaries(ledger))

    def _reserve(self, inflation: Any) -> np.ndarray:
        """Return the later emergency-fund target and extra savings, in this month's money."""
        later = carry_forward(self._run.emergency.later_target_gbp, inflation)
        return later + self._scaled(self._goal.contingency_gbp, inflation)

    def _net_sale(self) -> np.ndarray:
        """Return sale proceeds after selling costs and the mortgage still owed."""
        state = self._state
        costs = self._goal.selling_cost_rate * state.home_value
        proceeds = state.home_value - costs - state.mortgage.balance
        return np.where(state.owns_home, proceeds, 0.0)

    def _report_budget(self, state: MonthState, month: int) -> None:
        """Record the median budget for a future home in this month's money."""
        budget = self._budget(state.inflation, state.ledger)
        names = zip(HOUSE_REPORTS, PRICE_REPORTS, self._months, strict=False)
        for name, price_name, report_month in names:
            if report_month == month:
                state.ledger.reports[name] = budget
                state.ledger.reports[price_name] = _median(self._price())

    def _budget(self, inflation: Any, ledger: Ledger) -> float:
        """Return the median budget for a future home."""
        goal = self._goal
        state = self._state
        payment = self._scaled(goal.max_monthly_mortgage_gbp, inflation)
        fees = self._scaled(goal.move_fees_gbp, inflation)
        if self._renting:
            rate = market_mortgage_rate(self._run)
        else:
            rate = state.mortgage.rate
        max_loan = _median(loan_for_payment(payment, rate, goal.mortgage_term_months))
        if goal.max_loan_to_income is not None:
            max_loan = min(max_loan, _median(self._income_limit(ledger)))
        usable = (
            accessible_savings(state) + self._net_sale() - self._reserve(inflation) - state.unpaid
        )
        return solve_max_house(
            max_loan,
            _median(usable),
            _median(fees),
            self._run.jurisdiction,
            goal.max_ltv,
        )

    def _purchase(self, month: MonthState) -> None:
        """Try to buy the new home on each path."""
        if self._start >= self._horizon:
            return
        state = self._state
        inflation = month.inflation
        price = self._price()
        payment_limit = self._scaled(self._goal.max_monthly_mortgage_gbp, inflation)
        fees = self._scaled(self._goal.move_fees_gbp, inflation)
        tax = transaction_tax(price, self._run.jurisdiction)
        reserve = self._reserve(inflation)
        loan, rate = purchase_loan(
            price,
            payment_limit,
            self._goal.mortgage_term_months,
            self._run,
            self._income_limit(month.ledger),
            self._goal.max_ltv,
        )
        deposit = np.maximum(0.0, price - loan)
        payment = monthly_pmt(
            loan, rate, np.full(price.shape, float(self._goal.mortgage_term_months))
        )
        sale = self._net_sale()
        shortfall = np.maximum(0.0, -sale)
        proceeds = np.maximum(0.0, sale)
        funds = accessible_savings(state) - state.unpaid
        # A sale with proceeds has no shortfall to cover, so those proceeds can repay `unpaid`.
        can_sell = (~state.owns_home) | (shortfall <= 0.0) | (shortfall <= funds + 1e-8)
        after_sale = funds + proceeds - shortfall
        needed = deposit + fees + tax
        can_pay = after_sale + 1e-8 >= needed + reserve
        bought = can_sell & can_pay & (price > 0.0)
        self._apply_purchase(bought, price, loan, rate, payment, proceeds, shortfall, needed)
        self._could_not_buy = float(np.mean(~bought) * 100.0)

    def _apply_purchase(
        self,
        bought: np.ndarray,
        price: np.ndarray,
        loan: np.ndarray,
        rate: np.ndarray,
        payment: np.ndarray,
        proceeds: np.ndarray,
        shortfall: np.ndarray,
        needed: np.ndarray,
    ) -> None:
        """Sell, repay the unpaid balance, and buy on the paths that can complete it."""
        state = self._state
        selling = bought & state.owns_home
        if not np.any(bought):
            return
        state.cash = state.cash + np.where(selling, proceeds, 0.0)
        take_accessible(state, state.unpaid, bought)
        state.unpaid = np.where(bought, 0.0, state.unpaid)
        take_accessible(state, shortfall, selling)
        take_accessible(state, needed, bought)
        mortgage = state.mortgage
        mortgage.balance = np.where(bought, loan, mortgage.balance)
        mortgage.rate = np.where(bought, rate, mortgage.rate)
        mortgage.payment = np.where(bought, payment, mortgage.payment)
        mortgage.remaining_months = np.where(
            bought, float(self._goal.mortgage_term_months), mortgage.remaining_months
        )
        state.home_value = np.where(bought, price, state.home_value)
        state.owns_home = state.owns_home | bought
        state.bought_new_home = state.bought_new_home | bought
        state.home_value = np.where(state.owns_home, state.home_value, 0.0)
        mortgage.balance = np.where(state.owns_home, mortgage.balance, 0.0)


class NewHomePrimitive:
    """A planned purchase of a new home."""

    type: ClassVar[str] = "new_home"
    config_type: ClassVar[type] = NewHomeConfig
    phases: ClassVar[tuple[Phase, ...]] = (Phase.PLANS, Phase.REPORT)

    def milestones(self, event: EventConfig[NewHomeConfig]) -> Mapping[str, int]:
        """Return no extra milestones."""
        return {}

    def claims(self, event: EventConfig[NewHomeConfig]) -> tuple[Claim, ...]:
        """Hold the household's planned move."""
        return (Claim("housing"),)

    def validate(self, event: ResolvedEvent[NewHomeConfig], scenario: ScenarioView) -> None:
        """Check that there is one new home with a price, and that its checks fall before it."""
        others = [e.id for e in scenario.events if e.type == self.type and e.id != event.id]
        if others:
            raise scenario.error(
                event.id, "type", f"only one new home event is allowed; '{others[0]}' also exists."
            )
        goal = event.config
        check_event_values(
            goal,
            {
                "max_ltv": (lambda v: 0 < v <= 1, "must be above 0 and at most 1."),
                **({} if goal.max_loan_to_income is None else {"max_loan_to_income": POSITIVE}),
                "price_gbp": POSITIVE,
                "selling_cost_rate": SHARE,
                "contingency_gbp": NON_NEGATIVE,
                "max_monthly_mortgage_gbp": NON_NEGATIVE,
                "mortgage_term_months": POSITIVE,
                "move_fees_gbp": NON_NEGATIVE,
            },
            scenario.name,
            event.id,
            "config",
        )
        if goal.amount_basis not in AMOUNT_BASES:
            raise scenario.error(event.id, "config.amount_basis", "must be today or start_month.")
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
        """Bind the purchase and the budget checks."""
        return NewHomeInstance(event, run)
