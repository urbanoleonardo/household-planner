"""Resolution of a scenario's events and their monthly timeline."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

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
) -> ScenarioView:
    """Resolve and validate the events of one scenario.

    Args:
        events: The scenario's events in order.
        horizon: Number of simulated months.
        scenario_name: Name of the scenario.
        members: Ids of the household's members, in order.
        registry: The primitives the events may use.
        starting: Ids of the events that stand for the household's starting situation.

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
    scenario = replace(scenario, income_caps=tuple(caps))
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
    """

    def __init__(self, run: RunContext, registry: PrimitiveRegistry) -> None:
        scenario = run.scenario
        order = sorted(
            range(len(scenario.events)),
            key=lambda i: (
                scenario.events[i].timing.start,
                _member_position(scenario, scenario.events[i]),
                i,
            ),
        )
        self._phases: dict[Phase, list[tuple[ResolvedTiming, EventInstance]]] = {
            phase: [] for phase in Phase
        }
        for i in order:
            event = scenario.events[i]
            primitive = registry.get(event.type)
            instance = primitive.bind(event, run)
            for phase in primitive.phases:
                self._phases[phase].append((event.timing, instance))

    def step(self, phase: Phase, month: MonthContext) -> None:
        """Call every active instance registered for `phase`."""
        for timing, instance in self._phases[phase]:
            if timing.is_active(month.month):
                instance.step(phase, month)
