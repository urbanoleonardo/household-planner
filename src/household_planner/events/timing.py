"""Resolution of life-event timing before a run."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from household_planner.config import ConfigError
from household_planner.events.base import (
    EventConfig,
    Month,
    ResolvedEvent,
    ResolvedTiming,
    TimingReference,
)

MilestoneSource = Callable[[EventConfig[Any]], Mapping[str, int]]
"""Returns an event's named milestones as offsets from its start."""


class TimingError(ConfigError):
    """Raised when an event's timing cannot be resolved or is out of range."""


def _no_milestones(event: EventConfig[Any]) -> Mapping[str, int]:
    """Return no milestones beyond `start` and `end`."""
    return {}


class _Resolver:
    """Resolves the start and end of each event in one scenario."""

    def __init__(
        self,
        events: Sequence[EventConfig[Any]],
        scenario_name: str,
        milestones: MilestoneSource,
    ) -> None:
        self.scenario_name = scenario_name
        self.events: dict[str, EventConfig[Any]] = {}
        self.offsets: dict[str, Mapping[str, int]] = {}
        self._resolved: dict[tuple[str, str], int | None] = {}
        self._path: list[tuple[str, str]] = []
        for event in events:
            if event.id in self.events:
                raise self.error(event.id, "id", "repeats an earlier event id.")
            offsets = dict(milestones(event))
            for name in ("start", "end"):
                if name in offsets:
                    raise self.error(event.id, "type", f"redefines the '{name}' milestone.")
            self.events[event.id] = event
            self.offsets[event.id] = offsets

    def error(self, event_id: str, key: str, problem: str) -> TimingError:
        """Build an error that names the scenario, the event, and the key."""
        return TimingError(f"scenario '{self.scenario_name}', event '{event_id}', {key}: {problem}")

    def start(self, event_id: str) -> int:
        """Return the resolved start of an event."""
        start = self._endpoint(event_id, "start", self.events[event_id].timing.start)
        if start is None:
            raise self.error(event_id, "timing.start", "must be a month.")
        return start

    def end(self, event_id: str) -> int | None:
        """Return the resolved end of an event, or `None` if it is open-ended."""
        return self._endpoint(event_id, "end", self.events[event_id].timing.end)

    def _endpoint(self, event_id: str, name: str, value: Month | None) -> int | None:
        """Resolve one endpoint once and reject cycles."""
        node = (event_id, name)
        if node in self._resolved:
            return self._resolved[node]
        if node in self._path:
            cycle = [*self._path[self._path.index(node) :], node]
            chain = " -> ".join(f"{i}.{n}" for i, n in cycle)
            raise self.error(event_id, f"timing.{name}", f"is part of a timing cycle: {chain}.")
        self._path.append(node)
        month = None if value is None else self.month(value, event_id, f"timing.{name}")
        self._path.pop()
        self._resolved[node] = month
        return month

    def month(self, value: Month, event_id: str, key: str) -> int:
        """Return the absolute month of an integer or a reference."""
        if not isinstance(value, TimingReference):
            return value
        target = value.event
        if target not in self.events:
            raise self.error(event_id, key, f"refers to unknown event '{target}'.")
        if value.milestone == "start":
            base = self.start(target)
        elif value.milestone == "end":
            end = self.end(target)
            if end is None:
                raise self.error(event_id, key, f"refers to the open-ended end of '{target}'.")
            base = end
        elif value.milestone in self.offsets[target]:
            base = self.start(target) + self.offsets[target][value.milestone]
        else:
            raise self.error(
                event_id, key, f"refers to unknown milestone '{value.milestone}' of '{target}'."
            )
        return base + value.offset_months


@dataclass(frozen=True)
class ResolvedEvents:
    """The events of one scenario with their timing resolved.

    Attributes:
        events: Resolved events in their configured order.
    """

    events: tuple[ResolvedEvent[Any], ...]
    _resolver: _Resolver = field(repr=False, compare=False)

    def resolve_month(self, value: Month, event_id: str, key: str) -> int:
        """Resolve a month stored in an event's config, such as an income cap end.

        Args:
            value: An integer month or a reference to an event's milestone.
            event_id: Id of the event that holds the value, used in errors.
            key: Config key of the value, used in errors.

        Returns:
            The absolute month.

        Raises:
            TimingError: If the reference names an unknown event or milestone, or an
                open-ended end.
        """
        return self._resolver.month(value, event_id, key)


def _check_range(
    resolver: _Resolver, event_id: str, start: int, end: int | None, horizon: int
) -> None:
    """Raise if the start is before month 0 or the end is not after the start."""
    if start < 0:
        raise resolver.error(
            event_id, "timing.start", f"month {start} is outside the horizon 0 to {horizon - 1}."
        )
    if end is not None and end <= start:
        raise resolver.error(
            event_id, "timing.end", f"month {end} must be after the start month {start}."
        )


def resolve_timing(
    events: Sequence[EventConfig[Any]],
    horizon: int,
    scenario_name: str,
    milestones: MilestoneSource = _no_milestones,
) -> ResolvedEvents:
    """Resolve the timing of every event in a scenario.

    Args:
        events: The scenario's events in order.
        horizon: Number of simulated months. Events may start after it.
        scenario_name: Name of the scenario, used in errors.
        milestones: Returns each event's milestones as offsets from its start.

    Returns:
        The events with absolute start, end, and milestone months.

    Raises:
        TimingError: If an id repeats, a reference is missing, cyclic, or points to an
            open-ended end, a start is before month 0, or an end is not after its start.
    """
    resolver = _Resolver(events, scenario_name, milestones)
    resolved = []
    for event in events:
        start = resolver.start(event.id)
        end = resolver.end(event.id)
        _check_range(resolver, event.id, start, end, horizon)
        months = {"start": start}
        if end is not None:
            months["end"] = end
        months.update({name: start + offset for name, offset in resolver.offsets[event.id].items()})
        timing = ResolvedTiming(start, end, months)
        resolved.append(ResolvedEvent(event.id, event.type, event.name, timing, event.config))
    return ResolvedEvents(tuple(resolved), resolver)
