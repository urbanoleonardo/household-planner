"""The `spending_change` life-event primitive."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar

import numpy as np

from household_planner.config import GrowthSetting, check_event_growth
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
from household_planner.growth import around_level, carry_forward, carry_forward_factor
from household_planner.ledger import Outflow
from household_planner.spending import goal_name, growth_from_start

if TYPE_CHECKING:
    from household_planner.engine import MonthState, RunState

ACTIONS = ("add", "change", "stop")
AMOUNT_BASES = ("today", "start_month")
_STOP_UNUSED = ("item_name", "monthly_gbp", "growth", "item_end", "amount_basis")


@dataclass(frozen=True)
class SpendingChangeConfig:
    """Settings of a `spending_change` event.

    `action` is `add`, `change`, or `stop`. `item` is the id of the new item for `add`, or of
    an existing item. Keys the chosen action does not use stay `None`. A missing
    `amount_basis` on add or change is read as `start_month`. A stop leaves it unset.
    """

    action: str
    item: str
    item_name: str | None = None
    monthly_gbp: float | None = None
    growth: GrowthSetting | None = None
    item_end: Month | None = None
    amount_basis: str | None = None


def amount_basis(config: SpendingChangeConfig) -> str | None:
    """Return the basis used by an add or change, or `None` for a stop."""
    if config.action == "stop":
        return None
    return "start_month" if config.amount_basis is None else config.amount_basis


def latest_change(
    events: tuple[ResolvedEvent[Any], ...], item: str, month: int
) -> ResolvedEvent[Any] | None:
    """Return the latest Spending change for `item` that has started by `month`."""
    latest: ResolvedEvent[Any] | None = None
    for event in events:
        if event.type != "spending_change" or event.config.item != item:
            continue
        if event.timing.start <= month and (
            latest is None or event.timing.start > latest.timing.start
        ):
            latest = event
    return latest


def _unused(config: SpendingChangeConfig) -> tuple[str, ...]:
    """Return keys the chosen action does not use."""
    if config.action == "add":
        return ()
    if config.action == "change":
        return ("item_name",)
    return _STOP_UNUSED


def _added_start(scenario: ScenarioView, item: str, skip: str = "") -> int | None:
    """Return the start month of the add that creates `item`, if any."""
    starts = [
        event.timing.start
        for event in scenario.events
        if event.type == "spending_change"
        and event.id != skip
        and event.config.action == "add"
        and event.config.item == item
    ]
    return min(starts) if starts else None


class SpendingChangeInstance:
    """One Spending change bound to a run."""

    def __init__(
        self,
        event: ResolvedEvent[SpendingChangeConfig],
        run: RunState,
        scenario: ScenarioView,
        item_end: int | None,
    ) -> None:
        self._event = event
        self._run = run
        self._scenario = scenario
        self._item_end = item_end
        self._scaled: np.ndarray | float | None = None
        self._opening: np.ndarray | float | None = None

    def step(self, phase: Phase, month: MonthContext) -> None:
        """Spend the item while this change is the latest one that has started."""
        if phase is not Phase.SPENDING:
            return
        config = self._event.config
        if config.action == "stop":
            return
        latest = latest_change(self._scenario.events, config.item, month.month)
        if latest is None or latest.id != self._event.id:
            return
        if self._item_end is not None and month.month >= self._item_end:
            return
        state: MonthState = month.state
        if self._scaled is None:
            self._scaled = self._start_amount(state.inflation)
            self._opening = carry_forward_factor(state.inflation)
        growth = config.growth
        if growth is None or self._opening is None:
            return
        level = self._scaled * growth_from_start(
            growth, month.month, self._event.timing.start, state.inflation, self._opening
        )
        amount = around_level(level, growth, self._run.draws, goal_name(config.item))
        state.ledger.add_outflow(Outflow.OUTFLOW_GOALS, amount)

    def _start_amount(self, inflation: Any) -> np.ndarray | float:
        """Return the item's amount in the change's start month, after any carry-forward."""
        amount = self._event.config.monthly_gbp
        if amount is None:
            return 0.0
        if amount_basis(self._event.config) == "today":
            return carry_forward(amount, inflation)
        return amount


class SpendingChangePrimitive:
    """Adds, changes, or stops one named spending item from the event's start month."""

    type: ClassVar[str] = "spending_change"
    config_type: ClassVar[type] = SpendingChangeConfig
    phases: ClassVar[tuple[Phase, ...]] = (Phase.SPENDING,)

    def milestones(self, event: EventConfig[SpendingChangeConfig]) -> Mapping[str, int]:
        """Return no extra milestones."""
        return {}

    def claims(self, event: EventConfig[SpendingChangeConfig]) -> tuple[Claim, ...]:
        """Return no claims."""
        return ()

    def validate(self, event: ResolvedEvent[SpendingChangeConfig], scenario: ScenarioView) -> None:
        """Check the action, the item, unused keys, and the other Spending changes."""
        config = event.config
        if config.action not in ACTIONS:
            raise scenario.error(event.id, "config.action", "must be add, change, or stop.")
        if not config.item.strip():
            raise scenario.error(event.id, "config.item", "must be a non-empty string.")
        if event.timing.end is not None:
            raise scenario.error(event.id, "timing.end", "must be null.")
        for key in _unused(config):
            if getattr(config, key) is not None:
                raise scenario.error(
                    event.id, f"config.{key}", f"is not used by action '{config.action}'."
                )
        if config.action in ("add", "change"):
            self._check_level(event, scenario)
        self._check_item(event, scenario)
        self._check_same_month(event, scenario)

    def _check_level(
        self, event: ResolvedEvent[SpendingChangeConfig], scenario: ScenarioView
    ) -> None:
        """Check the amount, growth, end, and basis of an add or change."""
        config = event.config
        if config.action == "add" and (config.item_name is None or not config.item_name.strip()):
            raise scenario.error(event.id, "config.item_name", "is required for add.")
        if config.monthly_gbp is None:
            raise scenario.error(event.id, "config.monthly_gbp", "is required.")
        if config.monthly_gbp < 0:
            raise scenario.error(event.id, "config.monthly_gbp", "must be 0 or more.")
        if config.growth is None:
            raise scenario.error(event.id, "config.growth", "is required.")
        check_event_growth(config.growth, scenario.name, event.id)
        if config.amount_basis is not None and config.amount_basis not in AMOUNT_BASES:
            raise scenario.error(event.id, "config.amount_basis", "must be today or start_month.")
        if config.item_end is not None:
            end = scenario.resolve_month(config.item_end, event.id, "config.item_end")
            if end <= event.timing.start:
                raise scenario.error(
                    event.id,
                    "config.item_end",
                    f"month {end} must be after the start month {event.timing.start}.",
                )

    def _check_item(
        self, event: ResolvedEvent[SpendingChangeConfig], scenario: ScenarioView
    ) -> None:
        """Check that the named item exists, or that an add's id is free."""
        config = event.config
        starting = {item.id for item in scenario.spending_items}
        pots = {pot.id for pot in scenario.savings_pots}
        added = _added_start(scenario, config.item, event.id)
        if config.action == "add":
            if config.item in starting or added is not None:
                raise scenario.error(
                    event.id, "config.item", "is already used by another spending item."
                )
            if config.item in pots:
                raise scenario.error(event.id, "config.item", "is already used by a savings pot.")
            return
        if config.item not in starting and added is None:
            raise scenario.error(event.id, "config.item", f"unknown spending item '{config.item}'.")
        if config.item not in starting and added is not None and event.timing.start < added:
            raise scenario.error(
                event.id,
                "timing.start",
                f"starts before the add that creates item '{config.item}'.",
            )

    def _check_same_month(
        self, event: ResolvedEvent[SpendingChangeConfig], scenario: ScenarioView
    ) -> None:
        """Reject two Spending changes for the same item in the same month."""
        for other in scenario.events:
            if (
                other.type == "spending_change"
                and other.id != event.id
                and other.config.item == event.config.item
                and other.timing.start == event.timing.start
            ):
                raise scenario.error(
                    event.id,
                    "timing.start",
                    f"starts in the same month as event '{other.id}' for the same item.",
                )

    def bind(
        self, event: ResolvedEvent[SpendingChangeConfig], run: RunContext
    ) -> SpendingChangeInstance:
        """Create the change and resolve its item end."""
        item_end = None
        if event.config.item_end is not None:
            item_end = run.scenario.resolve_month(
                event.config.item_end, event.id, "config.item_end"
            )
        return SpendingChangeInstance(event, run.state, run.scenario, item_end)
