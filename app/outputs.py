"""Labels, groups, and money bases for the engine's outputs."""

from __future__ import annotations

import calendar as month_names
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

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
    SWING = "swing"
    HOUSING = "housing"
    RISKS = "risks"


BUDGET_NOTE = (
    "Typical budget for a next home. The loan is in future pounds and the deposit is in "
    "today's money."
)
AFTER_END = "After the simulation ends"
"""The note shown for a housing output whose month falls after the simulation ends."""

GROUP_NOTES: Mapping[Group, str] = MappingProxyType(
    {
        Group.TYPICAL: (
            "Total wealth is accessible savings plus pension. It leaves out home equity and "
            "child savings. The parts are separate medians, so they need not add up to the total."
        ),
        Group.SWING: (
            "Only 1 in 10 simulated futures ends below the pessimistic outcome, and only 1 in 10 "
            "ends above the optimistic one."
        ),
        Group.HOUSING: BUDGET_NOTE,
    }
)
"""A note shown under a group's heading."""

_GROUPS: Mapping[Group, tuple[str, str]] = MappingProxyType(
    {
        Group.TYPICAL: ("Typical outcome in {end}", "median, today's money"),
        Group.SWING: ("How far total wealth could swing", "today's money"),
        Group.HOUSING: ("Typical housing costs and budget", "median"),
        Group.RISKS: ("Risks and chances", "share of simulated futures"),
    }
)

_OUTPUTS: tuple[tuple[str, str, Basis, Group], ...] = (
    ("end_wealth_p50", "Total wealth", Basis.TODAYS_MONEY, Group.TYPICAL),
    ("end_liquid", "Accessible savings", Basis.TODAYS_MONEY, Group.TYPICAL),
    ("end_pension", "Pension", Basis.TODAYS_MONEY, Group.TYPICAL),
    ("end_child_savings", "Child savings (not in total wealth)", Basis.TODAYS_MONEY, Group.TYPICAL),
    ("end_wealth_p10", "Pessimistic (10th percentile)", Basis.TODAYS_MONEY, Group.SWING),
    ("end_wealth_p90", "Optimistic (90th percentile)", Basis.TODAYS_MONEY, Group.SWING),
    ("home_budget_1", "Next-home budget {when}", Basis.MIXED, Group.HOUSING),
    ("home_budget_2", "Next-home budget {when}", Basis.MIXED, Group.HOUSING),
    ("home_budget_3", "Next-home budget {when}", Basis.MIXED, Group.HOUSING),
    (
        "remortgage_payment_p50",
        "Monthly mortgage payment after the current home's first remortgage (in future pounds)",
        Basis.NOMINAL,
        Group.HOUSING,
    ),
    (
        "low_cash_pct",
        "Chance cash runs below £{cash:,.0f} at some point",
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

_GROUP_OF = {key: group for key, _, _, group in _OUTPUTS}


@dataclass(frozen=True)
class Output:
    """One labeled output of a scenario.

    Attributes:
        key: Name of the field in `SimulationResult`.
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

    @property
    def group(self) -> Group:
        """The group the output is shown in."""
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
    remortgage = scenario.household.mortgage.remortgage
    if remortgage is not None:
        months["ltv_within_threshold_pct"] = remortgage.fixed_until
        months["remortgage_payment_p50"] = remortgage.fixed_until
    view = scenario.view(horizon)
    for event in view.events:
        if event.type == NewHomePrimitive.type:
            checks = budget_months(event, view)
            months |= dict(zip(HOUSE_REPORTS, checks, strict=False))
            break
    return months


def describe_outputs(
    result: SimulationResult, scenario: ResolvedScenario, market: MarketPriors, horizon: int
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
    outputs = []
    for key, label, basis, _ in _OUTPUTS:
        month = months.get(key) if key in checks else None
        date = None if month is None else month_label(calendar.month_at(month))
        when = checks.get(key, "") if date is None else f"in {date}"
        text = label.format(ltv=ltv, cash=cash, when=when)
        value = getattr(result, key)
        late = value is None and key in months and months[key] >= horizon
        threshold = thresholds.get(key)
        outputs.append(Output(key, text, basis, value, month, date, threshold, period, late))
    return tuple(outputs)
