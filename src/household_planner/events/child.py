"""The `child` life-event primitive."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields
from typing import TYPE_CHECKING, ClassVar, cast

import numpy as np

from household_planner.config import (
    NON_NEGATIVE,
    GrowthSetting,
    check_event_growth,
    check_event_values,
)
from household_planner.draws import DrawSource
from household_planner.events.base import (
    Claim,
    EventConfig,
    Month,
    MonthContext,
    Phase,
    ResolvedEvent,
    ResolvedIncomeCap,
    RunContext,
    ScenarioView,
)
from household_planner.events.job import (
    ADJUSTED_NET_INCOME,
    PARENTAL_LEAVE,
    JobConfig,
    LeaveFact,
)
from household_planner.growth import spending_index
from household_planner.ledger import Growth, HouseholdState, Ledger, Outflow, entries_total

if TYPE_CHECKING:
    from household_planner.engine import MonthState, RunState

ACCOUNT_PREFIX = "child:"
ROUNDING_TOLERANCE = 0.005
"""Income over the limit that still counts as at the limit, so cap rounding keeps support."""
AGES = (
    "childcare_start_age_months",
    "childcare_end_age_months",
    "childcare_fee_change_age_months",
    "savings_start_age_months",
)


@dataclass(frozen=True)
class ParentalLeave:
    """One member's parental leave, starting at birth."""

    member: str
    months: int
    unpaid_monthly_pay_gbp: float


@dataclass(frozen=True)
class IncomeCap:
    """An income cap held by extra pension contributions in whichever job a member holds.

    Attributes:
        member: Id of the member whose income is capped.
        cap_gbp: Annual income cap.
        start: First month the cap applies. It may fall before the child's birth.
        end: First month the cap no longer applies, or `None` to keep it through the horizon.
    """

    member: str
    cap_gbp: float
    start: Month
    end: Month | None


@dataclass(frozen=True)
class ChildConfig:
    """Settings of a `child` event. Ages are months from birth.

    `childcare_support_monthly_gbp` is received while every member holds a job and has adjusted
    net income within the country's limit.
    `growth` optionally replaces CPI for the childcare fees and the costs after childcare.
    """

    parental_leave: tuple[ParentalLeave, ...]
    childcare_start_age_months: int
    childcare_end_age_months: int
    childcare_early_monthly_gbp: float
    childcare_late_monthly_gbp: float
    childcare_fee_change_age_months: int
    childcare_support_monthly_gbp: float
    income_caps: tuple[IncomeCap, ...]
    after_childcare_monthly_gbp: float
    savings_start_age_months: int
    savings_monthly_gbp: float
    growth: GrowthSetting | None = None


def child_savings(state: HouseholdState) -> np.ndarray:
    """Return the total of every child's savings account."""
    balances = [
        account.balance
        for name, account in state.accounts.items()
        if name.startswith(ACCOUNT_PREFIX)
    ]
    return cast(np.ndarray, entries_total(balances)) if balances else np.zeros(state.n_paths)


class ChildInstance:
    """A `child` event bound to a run."""

    def __init__(
        self,
        event: ResolvedEvent[ChildConfig],
        account: str,
        members: tuple[str, ...],
        income_limit: float,
        draws: DrawSource | None = None,
    ) -> None:
        self._config = event.config
        self._birth = event.timing.start
        self._account = account
        self._members = members
        self._income_limit = income_limit
        self._draws = draws

    def _support(self, ledger: Ledger) -> np.ndarray | float:
        """Return this month's childcare support in each path."""
        incomes = ledger.facts.get(ADJUSTED_NET_INCOME, {})
        if any(member not in incomes for member in self._members):
            return 0.0
        limit = self._income_limit + ROUNDING_TOLERANCE
        eligible = np.logical_and.reduce([incomes[member] <= limit for member in self._members])
        return np.where(eligible, self._config.childcare_support_monthly_gbp, 0.0)

    def step(self, phase: Phase, month: MonthContext) -> None:
        """Publish parental leave, record child costs, or add child savings."""
        state: MonthState = month.state
        ledger = state.ledger
        config = self._config
        age = month.month - self._birth
        if phase is Phase.PLANS:
            for leave in config.parental_leave:
                if age < leave.months:
                    ledger.facts.setdefault(PARENTAL_LEAVE, {})[leave.member] = LeaveFact(
                        age, leave.unpaid_monthly_pay_gbp
                    )
        elif phase is Phase.SPENDING:
            cpi_cum = state.inflation.cumulative
            if config.growth is not None:
                cpi_cum = spending_index(
                    config.growth,
                    month.month,
                    state.inflation,
                    cast(DrawSource, self._draws),
                    self._account,
                )
            if config.childcare_start_age_months <= age < config.childcare_end_age_months:
                fee = (
                    config.childcare_early_monthly_gbp
                    if age < config.childcare_fee_change_age_months
                    else config.childcare_late_monthly_gbp
                )
                support = self._support(ledger)
                ledger.add_outflow(Outflow.CHILD, np.maximum(0.0, fee * cpi_cum - support))
            elif age >= config.childcare_end_age_months:
                ledger.add_outflow(Outflow.CHILD, config.after_childcare_monthly_gbp * cpi_cum)
        elif phase is Phase.SAVING and age >= config.savings_start_age_months:
            ledger.add_transfer(self._account, config.savings_monthly_gbp)


def _check_income_caps(event: ResolvedEvent[ChildConfig], scenario: ScenarioView) -> None:
    """Check a child's income caps against the scenario's other caps and jobs."""
    for i, cap in enumerate(event.config.income_caps):
        key = f"config.income_caps[{i}]"
        check_event_values(cap, {"cap_gbp": NON_NEGATIVE}, scenario.name, event.id, key)
        if cap.member not in scenario.members:
            raise scenario.error(event.id, f"{key}.member", f"unknown member '{cap.member}'.")
    for position, cap in enumerate(scenario.income_caps):
        if cap.event_id != event.id:
            continue
        for other in scenario.income_caps[:position]:
            if other.member == cap.member and cap.overlaps(other.start, other.end):
                raise scenario.error(
                    event.id,
                    f"{cap.key}.start",
                    f"overlaps {other.key} of event '{other.event_id}' for the same member.",
                )
        for job in scenario.events:
            if (
                isinstance(job.config, JobConfig)
                and job.config.member == cap.member
                and job.config.pay_rules == "flat_salary"
                and cap.overlaps(job.timing.start, job.timing.end)
            ):
                raise scenario.error(
                    event.id,
                    f"{cap.key}.member",
                    f"cannot cap income while event '{job.id}' uses flat_salary.",
                )


class ChildPrimitive:
    """A child born at the event's start."""

    type: ClassVar[str] = "child"
    config_type: ClassVar[type] = ChildConfig
    phases: ClassVar[tuple[Phase, ...]] = (Phase.PLANS, Phase.SPENDING, Phase.SAVING)

    def milestones(self, event: EventConfig[ChildConfig]) -> Mapping[str, int]:
        """Return the childcare and savings milestones."""
        config = event.config
        return {
            "childcare_start": config.childcare_start_age_months,
            "childcare_end": config.childcare_end_age_months,
            "savings_start": config.savings_start_age_months,
        }

    def claims(self, event: EventConfig[ChildConfig]) -> tuple[Claim, ...]:
        """Hold each member's parental leave."""
        return tuple(
            Claim(f"leave:{leave.member}", 0, leave.months) for leave in event.config.parental_leave
        )

    def income_caps(
        self, event: ResolvedEvent[ChildConfig], scenario: ScenarioView
    ) -> tuple[ResolvedIncomeCap, ...]:
        """Resolve the months of the child's income caps."""
        found = []
        for i, cap in enumerate(event.config.income_caps):
            key = f"config.income_caps[{i}]"
            start = scenario.resolve_month(cap.start, event.id, f"{key}.start")
            end = (
                None if cap.end is None else scenario.resolve_month(cap.end, event.id, f"{key}.end")
            )
            if start < 0:
                raise scenario.error(event.id, f"{key}.start", f"month {start} is before month 0.")
            if end is not None and end <= start:
                raise scenario.error(
                    event.id, f"{key}.end", f"month {end} must be after the start month {start}."
                )
            found.append(ResolvedIncomeCap(event.id, key, cap.member, cap.cap_gbp, start, end))
        return tuple(found)

    def validate(self, event: ResolvedEvent[ChildConfig], scenario: ScenarioView) -> None:
        """Check the ages, amounts, members on leave, and income caps."""
        config = event.config
        amounts = {f.name: NON_NEGATIVE for f in fields(config) if f.name.endswith("_gbp")}
        check_event_values(config, amounts, scenario.name, event.id)
        check_event_growth(config.growth, scenario.name, event.id)
        for key in AGES:
            if getattr(config, key) < 0:
                raise scenario.error(event.id, f"config.{key}", "must be 0 or more.")
        if config.childcare_end_age_months <= config.childcare_start_age_months:
            raise scenario.error(
                event.id,
                "config.childcare_end_age_months",
                "must be after childcare_start_age_months.",
            )
        for i, leave in enumerate(config.parental_leave):
            check_event_values(
                leave,
                {"months": NON_NEGATIVE, "unpaid_monthly_pay_gbp": NON_NEGATIVE},
                scenario.name,
                event.id,
                f"config.parental_leave[{i}]",
            )
            if leave.member not in scenario.members:
                raise scenario.error(
                    event.id,
                    f"config.parental_leave[{i}].member",
                    f"unknown member '{leave.member}'.",
                )
        _check_income_caps(event, scenario)

    def bind(self, event: ResolvedEvent[ChildConfig], run: RunContext) -> ChildInstance:
        """Declare the child's savings account."""
        state: RunState = run.state
        name = f"{ACCOUNT_PREFIX}{event.id}"
        state.household.declare_account(name, Growth.ISA, liquid=False)
        draws = state.draws if event.config.growth is not None else None
        limit = state.jurisdiction.childcare_income_limit
        return ChildInstance(event, name, run.scenario.members, limit, draws)
