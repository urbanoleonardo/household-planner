"""Resolution of a scenario's events and their monthly timeline."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from household_planner.config import StartingHousehold
from household_planner.events import PrimitiveRegistry
from household_planner.events.base import (
    Claim,
    EventConfig,
    EventInstance,
    MonthContext,
    Phase,
    Primitive,
    ResolvedEvent,
    ResolvedTiming,
    RunContext,
    ScenarioView,
    event_error,
)
from household_planner.events.timing import resolve_timing


def _primitive(
    registry: PrimitiveRegistry, scenario_name: str, event: EventConfig[Any]
) -> Primitive[Any]:
    """Return the primitive for an event and check its config type."""
    if event.type not in registry:
        raise event_error(scenario_name, event.id, "type", f"unknown event type '{event.type}'.")
    primitive = registry.get(event.type)
    if not isinstance(event.config, primitive.config_type):
        raise event_error(
            scenario_name, event.id, "config", f"must be a {primitive.config_type.__name__}."
        )
    return primitive


def _claim_span(timing: ResolvedTiming, claim: Claim) -> tuple[int, float]:
    """Return the absolute months a claim covers."""
    start = timing.start + claim.start_offset_months
    if claim.end_offset_months is not None:
        return start, timing.start + claim.end_offset_months
    return start, math.inf if timing.end is None else timing.end


def _check_claims(
    scenario: ScenarioView, claims: Sequence[tuple[ResolvedEvent[Any], Claim]]
) -> None:
    """Raise if two claims hold the same resource in the same month."""
    held: dict[str, list[tuple[str, int, float]]] = {}
    for event, claim in claims:
        start, end = _claim_span(event.timing, claim)
        if end <= start:
            continue
        spans = held.setdefault(claim.resource, [])
        for other_id, other_start, other_end in spans:
            if start < other_end and other_start < end:
                raise scenario.error(
                    event.id,
                    "timing",
                    f"overlaps event '{other_id}' on resource '{claim.resource}'.",
                )
        spans.append((event.id, start, end))


def resolve_scenario(
    events: Sequence[EventConfig[Any]],
    horizon: int,
    scenario_name: str,
    members: Sequence[str],
    registry: PrimitiveRegistry,
    starting: frozenset[str] = frozenset(),
    spending_items: Sequence[Any] = (),
    savings_pots: Sequence[Any] = (),
) -> ScenarioView:
    """Resolve and validate the events of one scenario.

    Args:
        events: The scenario's events in order.
        horizon: Number of simulated months.
        scenario_name: Name of the scenario.
        members: Ids of the household's members, in order.
        registry: The primitives the events may use.
        starting: Ids of the events that stand for the household's starting situation.
        spending_items: Named spending items after the scenario's overrides.
        savings_pots: Savings pots after the scenario's overrides.

    Returns:
        The resolved scenario.

    Raises:
        ConfigError: If an event type is unknown, an id repeats, timing is invalid, two
            claims overlap, or a primitive rejects its event.
    """
    primitives = [_primitive(registry, scenario_name, event) for event in events]

    resolved = resolve_timing(
        events,
        horizon,
        scenario_name,
        lambda event: registry.get(event.type).milestones(event),
    )
    done_events = resolved.events
    for type_name in dict.fromkeys(event.type for event in events):
        arrange = getattr(registry.get(type_name), "arrange", None)
        if arrange is not None:
            done_events = arrange(done_events, scenario_name, starting)
    scenario = ScenarioView(
        scenario_name, horizon, tuple(members), done_events, resolved.resolve_month
    )
    claims = [
        (done, claim)
        for event, done, primitive in zip(events, done_events, primitives, strict=True)
        for claim in primitive.claims(event)
    ]
    _check_claims(scenario, claims)
    caps = []
    for done, primitive in zip(done_events, primitives, strict=True):
        held = getattr(primitive, "income_caps", None)
        if held is not None:
            caps += held(done, scenario)
    scenario = replace(
        scenario,
        income_caps=tuple(caps),
        spending_items=tuple(spending_items),
        savings_pots=tuple(savings_pots),
    )
    for done, primitive in zip(done_events, primitives, strict=True):
        primitive.validate(done, scenario)
        _member_position(scenario, done)
    return scenario


def _member_position(scenario: ScenarioView, event: ResolvedEvent[Any]) -> int:
    """Return the position of the member an event's config names, or 0."""
    member = getattr(event.config, "member", None)
    if member is None:
        return 0
    if member not in scenario.members:
        raise scenario.error(event.id, "config.member", f"unknown member '{member}'.")
    return scenario.members.index(member)


class Timeline:
    """Runs a scenario's active events in a fixed order within each phase.

    Events run in order of start month, then the position of the member named by their
    config's `member` field (0 when absent), then their position in the event list.
    Spending items and savings pots run after current jobs and before the other events.
    """

    def __init__(
        self,
        run: RunContext,
        registry: PrimitiveRegistry,
        household: StartingHousehold | None = None,
    ) -> None:
        scenario = run.scenario
        slots: list[tuple[int, int, float, ResolvedTiming, str, Any]] = []
        current = 0
        for i, event in enumerate(scenario.events):
            if event.id.startswith("members."):
                current = i + 1
            slots.append(
                (
                    event.timing.start,
                    _member_position(scenario, event),
                    float(i if i < current else i + 1000),
                    event.timing,
                    "event",
                    i,
                )
            )
        if household is not None:
            from household_planner.events.housing import bind_home
            from household_planner.spending import bind_goals

            home = bind_home(household, run.state)
            if home is not None:
                timing = ResolvedTiming(0, None, {"start": 0})
                slots.append((0, 0, -1.0, timing, "home", home))
            changes = tuple(
                (event.config.item, event.timing.start)
                for event in scenario.events
                if event.type == "spending_change"
            )
            goals = bind_goals(household, run.state.household, run.state.draws, changes)
            for j, goal in enumerate(goals):
                timing = ResolvedTiming(goal.start(), goal.end(), {"start": goal.start()})
                slots.append((goal.start(), 0, float(current) + j / 1000.0, timing, "goal", goal))
        slots.sort(key=lambda slot: (slot[0], slot[1], slot[2]))
        self._phases: dict[Phase, list[tuple[ResolvedTiming, EventInstance]]] = {
            phase: [] for phase in Phase
        }
        for _start, _member, _order, timing, kind, payload in slots:
            if kind == "event":
                event = scenario.events[payload]
                primitive = registry.get(event.type)
                instance = primitive.bind(event, run)
                phases = primitive.phases
            else:
                instance = payload
                phases = payload.phases()
            for phase in phases:
                self._phases[phase].append((timing, instance))

    def step(self, phase: Phase, month: MonthContext) -> None:
        """Call every active instance registered for `phase`.

        A new home also reports its budget on earlier check months, which fall before it starts.
        """
        for timing, instance in self._phases[phase]:
            extra = getattr(instance, "outside", None)
            if timing.is_active(month.month) or (extra is not None and extra(month.month)):
                instance.step(phase, month)
