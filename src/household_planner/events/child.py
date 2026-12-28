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
    MonthContext,
    Phase,
    ResolvedEvent,
    RunContext,
    ScenarioView,
)
from household_planner.events.job import INCOME_CAP_ACTIVE, PARENTAL_LEAVE, LeaveFact
from household_planner.growth import spending_index
from household_planner.ledger import Growth, HouseholdState, Outflow, entries_total

if TYPE_CHECKING:
    from household_planner.engine import MonthState, RunState

ACCOUNT_PREFIX = "child:"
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
class ChildConfig:
    """Settings of a `child` event. Ages are months from birth.

    `growth` optionally replaces CPI for the childcare fees and the costs after childcare.
    """

    parental_leave: tuple[ParentalLeave, ...]
    childcare_start_age_months: int
    childcare_end_age_months: int
    childcare_early_monthly_gbp: float
    childcare_late_monthly_gbp: float
    childcare_fee_change_age_months: int
    childcare_support_monthly_gbp: float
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
        self, event: ResolvedEvent[ChildConfig], account: str, draws: DrawSource | None = None
    ) -> None:
        self._config = event.config
        self._birth = event.timing.start
        self._account = account
        self._draws = draws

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
                support = (
                    config.childcare_support_monthly_gbp
                    if ledger.facts.get(INCOME_CAP_ACTIVE)
                    else 0.0
                )
                ledger.add_outflow(Outflow.CHILD, np.maximum(0.0, fee * cpi_cum - support))
            elif age >= config.childcare_end_age_months:
                ledger.add_outflow(Outflow.CHILD, config.after_childcare_monthly_gbp * cpi_cum)
        elif phase is Phase.SAVING and age >= config.savings_start_age_months:
            ledger.add_transfer(self._account, config.savings_monthly_gbp)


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

    def validate(self, event: ResolvedEvent[ChildConfig], scenario: ScenarioView) -> None:
        """Check the ages, amounts, and members on leave."""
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

    def bind(self, event: ResolvedEvent[ChildConfig], run: RunContext) -> ChildInstance:
        """Declare the child's savings account."""
        state: RunState = run.state
        name = f"{ACCOUNT_PREFIX}{event.id}"
        state.household.declare_account(name, Growth.ISA, liquid=False)
        draws = state.draws if event.config.growth is not None else None
        return ChildInstance(event, name, draws)
