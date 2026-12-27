"""Labels and money bases for the engine's outputs."""

from __future__ import annotations

import calendar as month_names
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from household_planner.calendar import CalendarMonth
from household_planner.config import MarketPriors
from household_planner.events.housing import HOUSE_REPORTS, HousingPrimitive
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
        Basis.TODAYS_MONEY: "Wealth at the end of the simulation (today's money)",
        Basis.MIXED: "House budget (mixed basis: nominal loan, deposit in today's money)",
        Basis.NOMINAL: "Nominal amounts",
        Basis.PERCENTAGE: "Chances",
    }
)
"""The heading under which outputs of each basis are grouped."""

_OUTPUTS: tuple[tuple[str, str, Basis], ...] = (
    ("y10_p50", "Median wealth", Basis.TODAYS_MONEY),
    ("y10_p10", "Low wealth (10th percentile)", Basis.TODAYS_MONEY),
    ("y10_p90", "High wealth (90th percentile)", Basis.TODAYS_MONEY),
    ("y10_liq", "Liquid savings (median)", Basis.TODAYS_MONEY),
    ("y10_pen", "Pension (median)", Basis.TODAYS_MONEY),
    ("y10_jisa", "Child savings (median)", Basis.TODAYS_MONEY),
    ("age6_house", "House budget {when}", Basis.MIXED),
    ("age7_house", "House budget {when}", Basis.MIXED),
    ("age9_house", "House budget {when}", Basis.MIXED),
    ("pmt_p50", "Monthly mortgage payment after remortgage (median)", Basis.NOMINAL),
    ("p_under_85", "Chance of LTV at or below {ltv:.2f}% at remortgage", Basis.PERCENTAGE),
    ("crunch_pct", "Chance of cash stress", Basis.PERCENTAGE),
)
"""Each output's result field, label, and basis, in display order."""


@dataclass(frozen=True)
class Output:
    """One labeled output of a scenario.

    Attributes:
        key: Name of the field in `SimulationResult`.
        label: Generic label for display.
        basis: What the value measures.
        value: The engine's value, or `None` when the output is empty.
        check_month: Month of a house budget check, counted from 0 at the start of the
            simulation, or `None` for other outputs and scenarios without housing.
        check_date: The same check month as a calendar month, such as `Jan 2036`.
        threshold: The LTV threshold in percent for the LTV chance, or `None` otherwise.
    """

    key: str
    label: str
    basis: Basis
    value: int | float | None
    check_month: int | None = None
    check_date: str | None = None
    threshold: float | None = None


def month_label(month: CalendarMonth) -> str:
    """Return a calendar month such as `Jan 2030`."""
    return f"{month_names.month_abbr[month.month]} {month.year}"


def _check_months(scenario: ResolvedScenario, horizon: int) -> dict[str, int]:
    """Return the absolute month of each house budget check."""
    for event in scenario.view(horizon).events:
        if event.type == HousingPrimitive.type:
            offsets = event.config.goal.report_offsets_months
            return {
                key: event.timing.start + offset
                for key, offset in zip(HOUSE_REPORTS, offsets, strict=True)
            }
    return {}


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
        The outputs in display order, grouped by basis.
    """
    months = _check_months(scenario, horizon)
    ltv = market.ltv_report_threshold * 100.0
    checks = {key: f"(check {i})" for i, key in enumerate(HOUSE_REPORTS, start=1)}
    outputs = []
    for key, label, basis in _OUTPUTS:
        month = months.get(key)
        date = None if month is None else month_label(scenario.calendar.month_at(month))
        when = checks.get(key, "") if date is None else f"in {date}"
        text = label.format(ltv=ltv, when=when)
        threshold = ltv if "{ltv" in label else None
        outputs.append(Output(key, text, basis, getattr(result, key), month, date, threshold))
    return tuple(outputs)
