"""The `spending_goal` life-event primitive."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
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
from household_planner.growth import spending_index
from household_planner.ledger import Account, Growth, Outflow

if TYPE_CHECKING:
    from household_planner.engine import MonthState, RunState

KINDS = ("outflow", "reserve")


@dataclass(frozen=True)
class SpendingGoalConfig:
    """Settings of a `spending_goal` event.

    Attributes:
        kind: `outflow` to spend the amount each month, or `reserve` to save it.
        monthly_gbp: Nominal monthly amount. For `reserve`, the most added in a month.
        target_gbp: Balance at which a `reserve` stops filling. Must be 0 for `outflow`.
        growth: Optional growth of `monthly_gbp` from the start of the simulation.
    """

    kind: str
    monthly_gbp: float
    target_gbp: float
    growth: GrowthSetting | None = None


class SpendingGoalInstance:
    """A `spending_goal` event bound to a run."""

    def __init__(
        self,
        name: str,
        config: SpendingGoalConfig,
        account: Account | None,
        draws: DrawSource | None = None,
    ) -> None:
        self._name = name
        self._config = config
        self._account = account
        self._draws = draws

    def _monthly(self, month: MonthContext) -> np.ndarray | float:
        """Return this month's amount, grown when the goal has a growth setting."""
        config = self._config
        if config.growth is None:
            return config.monthly_gbp
        source = self._name if self._account is not None else f"spending_goal:{self._name}"
        index = spending_index(
            config.growth, month.month, month.state.inflation, cast(DrawSource, self._draws), source
        )
        return config.monthly_gbp * index

    def step(self, phase: Phase, month: MonthContext) -> None:
        """Spend this month's outflow or add this month's reserve saving."""
        state: MonthState = month.state
        config = self._config
        if self._account is None:
            if phase is Phase.SPENDING:
                state.ledger.add_outflow(Outflow.OUTFLOW_GOALS, self._monthly(month))
        elif phase is Phase.SAVING:
            room = np.maximum(0.0, config.target_gbp - self._account.balance)
            state.ledger.add_surplus_saving(self._name, np.minimum(self._monthly(month), room))


class SpendingGoalPrimitive:
    """A monthly amount set aside for a goal during the event's months."""

    type: ClassVar[str] = "spending_goal"
    config_type: ClassVar[type] = SpendingGoalConfig
    phases: ClassVar[tuple[Phase, ...]] = (Phase.SPENDING, Phase.SAVING)

    def milestones(self, event: EventConfig[SpendingGoalConfig]) -> Mapping[str, int]:
        """Return no extra milestones."""
        return {}

    def claims(self, event: EventConfig[SpendingGoalConfig]) -> tuple[Claim, ...]:
        """Hold no exclusive resources."""
        return ()

    def validate(self, event: ResolvedEvent[SpendingGoalConfig], scenario: ScenarioView) -> None:
        """Check the goal's kind and amounts, and that an outflow has no target."""
        config = event.config
        check_event_values(
            config,
            {"monthly_gbp": NON_NEGATIVE, "target_gbp": NON_NEGATIVE},
            scenario.name,
            event.id,
        )
        check_event_growth(config.growth, scenario.name, event.id)
        if config.kind not in KINDS:
            raise scenario.error(event.id, "config.kind", "must be outflow or reserve.")
        if config.kind == "outflow" and config.target_gbp != 0.0:
            raise scenario.error(event.id, "config.target_gbp", "must be 0 for an outflow.")

    def bind(
        self, event: ResolvedEvent[SpendingGoalConfig], run: RunContext
    ) -> SpendingGoalInstance:
        """Create the goal and declare a reserve's account."""
        config = event.config
        state: RunState = run.state
        draws = state.draws if config.growth is not None else None
        if config.kind == "outflow":
            return SpendingGoalInstance(event.id, config, None, draws)
        name = f"spending_goal:{event.id}"
        account = state.household.declare_account(
            name, Growth.NONE, liquid=True, cap=config.target_gbp
        )
        return SpendingGoalInstance(name, config, account, draws)
