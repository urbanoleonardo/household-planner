"""Labels, groups, and money bases for the engine's outputs."""

from __future__ import annotations

import calendar as month_names
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from household_planner.calendar import CalendarMonth
from household_planner.config import MarketPriors
from household_planner.events.housing import HOUSE_REPORTS, NewHomePrimitive, budget_months
from household_planner.events.scenario import ResolvedScenario
from household_planner.result import SimulationResult


class Basis(StrEnum):
    """What an output's value measures in the app."""

    TODAYS_MONEY = "todays_money"
    MIXED = "mixed"
    NOMINAL = "nominal"
    PERCENTAGE = "percentage"


BASIS_HEADINGS: Mapping[Basis, str] = MappingProxyType(
    {
        Basis.TODAYS_MONEY: "Today's money",
        Basis.MIXED: "Mixed basis: loan in future pounds, deposit in today's money",
        Basis.NOMINAL: "In future pounds",
        Basis.PERCENTAGE: "Share of simulated futures",
    }
)
"""A description of each basis."""


class Group(StrEnum):
    """The question a group of outputs answers."""

    TYPICAL = "typical"
    PENSION_PERSON = "pension_person"
    SAVINGS_ACCOUNT = "savings_account"
    WEALTH_PERSON = "wealth_person"
    SWING = "swing"
    UNPAID = "unpaid"
    HOUSING = "housing"
    RISKS = "risks"


BUDGET_NOTE = (
    "Typical budget for a next home, in the money of the month that checks it. "
    "The typical price follows house prices into that same month's money, so the two can be "
    "compared. "
    "A price below the typical budget can still fail on some futures."
)
START_MONTH_NOTE = (
    "Each budget is in the money of the month that checks it. "
    "The price is in the money of the start month. "
    "The purchase-month check uses that start-month money. "
    "Earlier checks use different money, so those amounts should not be subtracted. "
    "A price below the typical budget can still fail on some futures."
)
START_MONTH_MARK = "money of the start month"
AFTER_END = "After the simulation ends"
"""The note shown for a housing output whose month falls after the simulation ends."""

PENSION_PERSON_NOTE = (
    "Each pension belongs to the person who holds it. Adults can reach pension access at "
    "different times. Pensions are shown after the tax rate set for later withdrawals. The "
    "household Pension after tax row stays the combined figure."
)
SAVINGS_ACCOUNT_NOTE = (
    "Emergency cash, the household ISA, and other savings are household accounts. These parts "
    "are separate medians, so they need not add up to accessible savings."
)
WEALTH_PERSON_NOTE = (
    "Savings, home equity, and any unpaid balance are split equally among adults. Pensions, "
    "after tax, stay with the person who holds them. Children get no share. Child savings are listed separately. The parts are "
    "separate medians, so they need not add up to household total wealth."
)

ASSUMPTIONS_TOPIC = "Assumptions for this range"
"""The heading of the assumptions shown beside the wealth range."""

TODAYS_MONEY_NOTE = "Wealth is in today's money."
"""The money basis of the quoted wealth range."""


def pension_tax_note(rate: float) -> str:
    """Say how much later tax the run took off pension balances."""
    if rate == 0:
        return "Pensions count in full, with 0.00% taken off for tax in later life."
    return f"Pensions count after {rate * 100:.2f}% tax for withdrawals in later life."


PESSIMISTIC_NOTE = "Pessimistic means 1 in 10 futures ends below that figure. It is not a floor."
"""What the pessimistic end of the wealth range means."""

DRIVER_GROUPS: tuple[tuple[str, str], ...] = (
    ("Inflation", "cpi"),
    ("Investment returns", "equity_developed"),
    ("House prices", "housing"),
    ("Interest rates", "policy"),
)
"""Fitted driver groups named beside the range, with the Models page each group opens."""

DRIVERS_NOTE = (
    "Inflation, investment returns, house prices, and interest rates use data-driven fits, "
    "including how those drivers move together."
)
"""The fitted driver groups, without the full fit list."""

SYNTHETIC_FIT_VERSION = "synthetic-1"
"""The data version that marks a synthetic saved fit."""


def assumption_lead(versions: tuple[str, ...]) -> str:
    """Say that the run used data-driven fits, naming UK or synthetic history when known."""
    if not versions:
        return "This run used data-driven fits."
    if SYNTHETIC_FIT_VERSION in versions:
        return "This run used synthetic data-driven fits, not UK history."
    return "This run used UK data-driven fits."


STRESS_TOPIC = "Stress cases"
"""The heading of the named cases."""

STRESS_BADGE = "Not the Monte Carlo range"
"""The label that keeps a stress case separate from Pessimistic."""

STRESS_TITLE = "Four named cases to test"
"""The takeaway title of the stress-case section."""

STRESS_FAILED = (
    "This stress case did not finish. The wealth range above is unchanged. "
    "Fix the problem named above, then run again."
)
"""What to do when a named stress case cannot quote a figure."""

STRESS_PENDING = "Waiting for this stress case."
"""Shown while a named case is still running."""

STRESS_CASES: tuple[tuple[str, str, str], ...] = (
    (
        "2008-style crash",
        "2008-style crash",
        "One named path: investments and house prices fall sharply, then recover slowly.",
    ),
    (
        "2022-style inflation",
        "2022-style inflation",
        "One named path: a burst of high inflation with weaker real returns.",
    ),
    (
        "job loss",
        "Job loss",
        "A household change: the highest-paid job pays nothing for the first 6 months, then resumes.",
    ),
    (
        "Bank of England stress path",
        "Bank of England stress path",
        "One named path: a published stress path for rates, inflation, and house prices.",
    ),
)
"""Each named stress case, its display name, and the sentence that says what the case is."""


def stress_note(end: str) -> str:
    """Say that each stress figure is typical ending wealth in today's money."""
    return (
        f"Each figure is typical ending total wealth in {end}, in today's money. "
        "These cases are not the 10th percentile, and they do not redraw the Monte Carlo range."
    )


def stress_money(value: int) -> str:
    """Format ending typical wealth as whole pounds."""
    sign = "-" if value < 0 else ""
    return f"{sign}£{abs(value):,.0f}"


def stress_label(case: str) -> str:
    """Return the display name of a named stress case."""
    for name, label, _about in STRESS_CASES:
        if name == case:
            return label
    return case


def stress_about(case: str) -> str:
    """Return the sentence that says what a named stress case is."""
    for name, _label, about in STRESS_CASES:
        if name == case:
            return about
    return case


GROUP_NOTES: Mapping[Group, str] = MappingProxyType(
    {
        Group.TYPICAL: (
            "Total wealth is accessible savings plus pension after tax plus home equity, minus "
            "any unpaid balance. Home equity is "
            "the home's value minus the mortgage still owed. It is not cash. Child savings stay "
            "separate. The parts are separate medians, so they need not add up to the total."
        ),
        Group.PENSION_PERSON: PENSION_PERSON_NOTE,
        Group.SAVINGS_ACCOUNT: SAVINGS_ACCOUNT_NOTE,
        Group.WEALTH_PERSON: WEALTH_PERSON_NOTE,
        Group.SWING: (
            "Only 1 in 10 simulated futures ends below the pessimistic outcome, and only 1 in 10 "
            "ends above the optimistic one."
        ),
        Group.UNPAID: (
            "Spending that savings could not cover. It carries no interest, and later surplus "
            "repays it before anything is saved. Only 1 in 10 simulated futures ends with a "
            "lower balance than the lower figure, and only 1 in 10 with a higher balance than "
            "the higher one."
        ),
        Group.HOUSING: BUDGET_NOTE,
    }
)
"""A note shown under a group's heading."""

_GROUPS: Mapping[Group, tuple[str, str]] = MappingProxyType(
    {
        Group.TYPICAL: ("Typical outcome in {end}", "median, today's money"),
        Group.PENSION_PERSON: ("Typical pension after tax by person", "median, today's money"),
        Group.SAVINGS_ACCOUNT: ("Typical savings, by account", "median, today's money"),
        Group.WEALTH_PERSON: ("Typical wealth by person", "median, today's money"),
        Group.SWING: ("How far total wealth could swing", "today's money"),
        Group.UNPAID: ("How high the unpaid balance could go", "today's money"),
        Group.HOUSING: ("Typical housing costs and budget", "median"),
        Group.RISKS: ("Risks and chances", "share of simulated futures"),
    }
)

_OUTPUTS: tuple[tuple[str, str, Basis, Group], ...] = (
    ("end_wealth_p50", "Total wealth", Basis.TODAYS_MONEY, Group.TYPICAL),
    ("end_liquid", "Accessible savings", Basis.TODAYS_MONEY, Group.TYPICAL),
    ("end_pension", "Pension after tax", Basis.TODAYS_MONEY, Group.TYPICAL),
    ("end_home_equity", "Home equity", Basis.TODAYS_MONEY, Group.TYPICAL),
    ("unpaid_p50", "Unpaid balance (taken off total wealth)", Basis.TODAYS_MONEY, Group.TYPICAL),
    ("end_child_savings", "Child savings (not in total wealth)", Basis.TODAYS_MONEY, Group.TYPICAL),
    ("end_wealth_p10", "Pessimistic (10th percentile)", Basis.TODAYS_MONEY, Group.SWING),
    ("end_wealth_p90", "Optimistic (90th percentile)", Basis.TODAYS_MONEY, Group.SWING),
    ("unpaid_p10", "Lower unpaid balance (10th percentile)", Basis.TODAYS_MONEY, Group.UNPAID),
    ("unpaid_p90", "Higher unpaid balance (90th percentile)", Basis.TODAYS_MONEY, Group.UNPAID),
    ("home_budget_1", "Next-home budget {when}", Basis.NOMINAL, Group.HOUSING),
    ("home_price_1", "New home price {when}", Basis.NOMINAL, Group.HOUSING),
    ("home_budget_2", "Next-home budget {when}", Basis.NOMINAL, Group.HOUSING),
    ("home_price_2", "New home price {when}", Basis.NOMINAL, Group.HOUSING),
    ("home_budget_3", "Next-home budget {when}", Basis.NOMINAL, Group.HOUSING),
    ("home_price_3", "New home price {when}", Basis.NOMINAL, Group.HOUSING),
    (
        "remortgage_payment_p50",
        "Monthly mortgage payment after the current home's first remortgage (in future pounds)",
        Basis.NOMINAL,
        Group.HOUSING,
    ),
    (
        "could_not_buy_pct",
        "Chance the household could not buy the new home",
        Basis.PERCENTAGE,
        Group.RISKS,
    ),
    (
        "low_cash_pct",
        "Chance cash runs below £{cash:,.0f} at some point",
        Basis.PERCENTAGE,
        Group.RISKS,
    ),
    (
        "unpaid_ever_pct",
        "Chance savings run out and spending goes unpaid at some point",
        Basis.PERCENTAGE,
        Group.RISKS,
    ),
    (
        "unpaid_end_pct",
        "Chance spending is still unpaid at the end",
        Basis.PERCENTAGE,
        Group.RISKS,
    ),
    (
        "ltv_within_threshold_pct",
        "Chance loan-to-value is at or below {ltv:.2f}% at the current home's first remortgage",
        Basis.PERCENTAGE,
        Group.RISKS,
    ),
)
"""Each output's result field, label, basis, and group, in display order."""


UNPAID_FIELDS: Mapping[str, str] = MappingProxyType(
    {
        "unpaid_p50": "end_p50",
        "unpaid_p10": "end_p10",
        "unpaid_p90": "end_p90",
        "unpaid_ever_pct": "ever_pct",
        "unpaid_end_pct": "end_pct",
    }
)
"""Each unpaid-balance output and its field in `UnpaidSummary`."""

UNPAID_CHANCE = "unpaid_ever_pct"
"""The chance of an unpaid balance, shown even when no future has one."""


def is_unpaid(key: str) -> bool:
    """Return whether an output describes the unpaid balance."""
    return key in UNPAID_FIELDS or key.endswith(":unpaid_share")


def hidden_unpaid(outputs: Iterable[Output]) -> frozenset[str]:
    """Return the unpaid-balance outputs to hide across a set of results.

    When no future in any scenario has an unpaid balance, only the chance of one stays.
    """
    found = [output for output in outputs if is_unpaid(output.key)]
    if any(output.value for output in found):
        return frozenset()
    return frozenset(
        output.key for output in found if output.key != UNPAID_CHANCE or output.value is None
    )


def is_budget(key: str) -> bool:
    """Return whether an output is a next-home budget check."""
    return key.startswith("home_budget_")


def is_price(key: str) -> bool:
    """Return whether an output is the new-home price at a budget check."""
    return key.startswith("home_price_")


def is_home_check(key: str) -> bool:
    """Return whether an output belongs to a next-home budget check."""
    return is_budget(key) or is_price(key)


def housing_note(outputs: Iterable[Output]) -> str:
    """Return the housing note for a set of labeled outputs.

    Today's-money prices are carried into each check month. A start-month price stays in
    start-month money, so earlier checks are not on the same basis as that price.
    """
    if any(START_MONTH_MARK in output.label for output in outputs):
        return START_MONTH_NOTE
    return BUDGET_NOTE


HOUSE_PRICES = ("home_price_1", "home_price_2", "home_price_3")
"""The new-home price outputs, in the same check order as `HOUSE_REPORTS`."""


SAVINGS_CASH = "savings_emergency_cash"
SAVINGS_ISA = "savings_isa"
SAVINGS_OTHER = "savings_other"
"""Keys of the household savings-account rows."""

_GROUP_OF = {key: group for key, _, _, group in _OUTPUTS} | {
    SAVINGS_CASH: Group.SAVINGS_ACCOUNT,
    SAVINGS_ISA: Group.SAVINGS_ACCOUNT,
    SAVINGS_OTHER: Group.SAVINGS_ACCOUNT,
}


def member_output_key(member_id: str, field: str) -> str:
    """Return the output key for one person's reporting figure."""
    return f"member:{member_id}:{field}"


def share_of_wealth_pct(share: int, household_wealth: int) -> float | None:
    """Return a savings share as a percentage of household total wealth, with 2 decimals.

    Returns `None` when household total wealth is zero or negative, so a percentage would
    mean nothing.
    """
    if household_wealth <= 0:
        return None
    return round(share / household_wealth * 100.0, 2)


@dataclass(frozen=True)
class Output:
    """One labeled output of a scenario.

    Attributes:
        key: Name of the household field in `SimulationResult`, or a person or savings-account
            reporting key.
        label: Generic label for display.
        basis: What the value measures.
        value: The engine's value, or `None` when the output is empty.
        check_month: Month of a house budget check, counted from 0 at the start of the
            simulation, or `None` for other outputs and scenarios without a New home event.
        check_date: The same check month as a calendar month, such as `Jan 2036`.
        threshold: The threshold of a chance: pounds for running low on cash and percent for
            loan-to-value, or `None` otherwise.
        period: The first and last calendar months of the simulation.
        after_end: Whether the output is empty because its month falls after the simulation
            ends.
        in_group: The group to show the output in, or `None` to use the household output map.
        share_of_wealth: A savings share as a percentage of household total wealth, or `None`.
    """

    key: str
    label: str
    basis: Basis
    value: int | float | None
    check_month: int | None = None
    check_date: str | None = None
    threshold: float | None = None
    period: tuple[str, str] = ("", "")
    after_end: bool = False
    in_group: Group | None = None
    share_of_wealth: float | None = None

    @property
    def group(self) -> Group:
        """The group the output is shown in."""
        if self.in_group is not None:
            return self.in_group
        return _GROUP_OF[self.key]


def group_heading(output: Output) -> tuple[str, str]:
    """Return the heading of an output's group and the short note beside it."""
    heading, note = _GROUPS[output.group]
    return heading.format(end=output.period[1]), note


def month_label(month: CalendarMonth) -> str:
    """Return a calendar month such as `Jan 2030`."""
    return f"{month_names.month_abbr[month.month]} {month.year}"


def _housing_months(scenario: ResolvedScenario, horizon: int) -> dict[str, int]:
    """Return the absolute month of each housing output."""
    months: dict[str, int] = {}
    mortgage = scenario.household.mortgage
    remortgage = None if mortgage is None else mortgage.remortgage
    if remortgage is not None:
        months["ltv_within_threshold_pct"] = remortgage.fixed_until
        months["remortgage_payment_p50"] = remortgage.fixed_until
    view = scenario.view(horizon)
    for event in view.events:
        if event.type == NewHomePrimitive.type:
            checks = budget_months(event, view)
            months |= dict(zip(HOUSE_REPORTS, checks, strict=False))
            months |= dict(zip(HOUSE_PRICES, checks, strict=False))
            break
    return months


def _new_home(scenario: ResolvedScenario, horizon: int) -> Any:
    """Return the scenario's New home event, if it has one."""
    view = scenario.view(horizon)
    return next((event for event in view.events if event.type == NewHomePrimitive.type), None)


def describe_outputs(
    result: SimulationResult,
    scenario: ResolvedScenario,
    market: MarketPriors,
    horizon: int,
) -> tuple[Output, ...]:
    """Label every output of one scenario's result.

    Args:
        result: The engine's result for the scenario.
        scenario: The scenario that produced the result.
        market: The market assumptions used for the run.
        horizon: Number of simulated months.

    Returns:
        The outputs in display order, grouped by the question they answer.
    """
    months = _housing_months(scenario, horizon)
    calendar = scenario.calendar
    period = (month_label(calendar.start), month_label(calendar.month_at(horizon - 1)))
    ltv = market.ltv_report_threshold * 100.0
    cash = scenario.household.emergency_fund.cash_stress_threshold_gbp
    thresholds = {"ltv_within_threshold_pct": ltv, "low_cash_pct": cash}
    checks = {key: f"(check {i})" for i, key in enumerate(HOUSE_REPORTS, start=1)}
    checks |= {key: f"(check {i})" for i, key in enumerate(HOUSE_PRICES, start=1)}
    home = _new_home(scenario, horizon)
    prices: dict[str, int] = dict(zip(HOUSE_PRICES, result.home_prices, strict=False))
    outputs = []
    for key, label, basis, group in _OUTPUTS:
        month = months.get(key) if key in checks else None
        date = None if month is None else month_label(calendar.month_at(month))
        when = checks.get(key, "") if date is None else f"in {date}"
        text = label.format(ltv=ltv, cash=cash, when=when)
        if is_price(key):
            late = month is not None and month >= horizon
            value = None if home is None or month is None or late else prices.get(key)
            if home is not None and home.config.amount_basis != "today" and date is not None:
                text = f"New home price in {date} ({START_MONTH_MARK})"
        elif key in UNPAID_FIELDS:
            value = None if result.unpaid is None else getattr(result.unpaid, UNPAID_FIELDS[key])
            late = False
        else:
            value = getattr(result, key)
            late = value is None and key in months and months[key] >= horizon
            if (
                is_budget(key)
                and home is not None
                and home.config.amount_basis != "today"
                and month is not None
                and date is not None
                and month != home.timing.start
            ):
                text = f"Next-home budget in {date} (money of that check month)"
        threshold = thresholds.get(key)
        outputs.append(Output(key, text, basis, value, month, date, threshold, period, late, group))
        if key == "end_child_savings":
            outputs.extend(_reporting_outputs(result, scenario, period))
    return tuple(outputs)


def _member_names(scenario: ResolvedScenario) -> dict[str, str]:
    """Return each member's display name, keyed by member id."""
    return {member.id: member.name for member in scenario.household.members}


def _reporting_outputs(
    result: SimulationResult, scenario: ResolvedScenario, period: tuple[str, str]
) -> list[Output]:
    """Return the person and savings-account rows that follow the household totals."""
    names = _member_names(scenario)
    outputs: list[Output] = []
    for member in result.members:
        name = names.get(member.member, member.member)
        outputs.append(
            Output(
                member_output_key(member.member, "pension"),
                f"{name}: pension after tax",
                Basis.TODAYS_MONEY,
                member.end_pension,
                period=period,
                in_group=Group.PENSION_PERSON,
            )
        )
        outputs.append(
            Output(
                member_output_key(member.member, "pension_added"),
                f"{name}: pension added after tax",
                Basis.TODAYS_MONEY,
                member.pension_added,
                period=period,
                in_group=Group.PENSION_PERSON,
            )
        )
    if result.savings is not None:
        savings = result.savings
        outputs.extend(
            (
                Output(
                    SAVINGS_CASH,
                    "Emergency cash",
                    Basis.TODAYS_MONEY,
                    savings.emergency_cash,
                    period=period,
                    in_group=Group.SAVINGS_ACCOUNT,
                ),
                Output(
                    SAVINGS_ISA,
                    "ISA",
                    Basis.TODAYS_MONEY,
                    savings.isa,
                    period=period,
                    in_group=Group.SAVINGS_ACCOUNT,
                ),
                Output(
                    SAVINGS_OTHER,
                    "Other savings",
                    Basis.TODAYS_MONEY,
                    savings.other_savings,
                    period=period,
                    in_group=Group.SAVINGS_ACCOUNT,
                ),
            )
        )
    for member in result.members:
        name = names.get(member.member, member.member)
        share = share_of_wealth_pct(member.savings_share, result.end_wealth_p50)
        outputs.append(
            Output(
                member_output_key(member.member, "wealth"),
                f"{name}: wealth",
                Basis.TODAYS_MONEY,
                member.end_wealth,
                period=period,
                in_group=Group.WEALTH_PERSON,
            )
        )
        outputs.append(
            Output(
                member_output_key(member.member, "savings_share"),
                f"{name}: share of savings",
                Basis.TODAYS_MONEY,
                member.savings_share,
                period=period,
                in_group=Group.WEALTH_PERSON,
                share_of_wealth=share,
            )
        )
        outputs.append(
            Output(
                member_output_key(member.member, "equity_share"),
                f"{name}: share of home equity",
                Basis.TODAYS_MONEY,
                member.equity_share,
                period=period,
                in_group=Group.WEALTH_PERSON,
            )
        )
        outputs.append(
            Output(
                member_output_key(member.member, "unpaid_share"),
                f"{name}: share of unpaid balance",
                Basis.TODAYS_MONEY,
                member.unpaid_share,
                period=period,
                in_group=Group.WEALTH_PERSON,
            )
        )
        outputs.append(
            Output(
                member_output_key(member.member, "wealth_added"),
                f"{name}: wealth added",
                Basis.TODAYS_MONEY,
                member.wealth_added,
                period=period,
                in_group=Group.WEALTH_PERSON,
            )
        )
    return outputs
