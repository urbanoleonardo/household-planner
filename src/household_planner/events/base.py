"""Shared types for life events."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class TimingReference:
    """A month relative to a milestone of an event.

    Attributes:
        event: Id of the referenced event.
        milestone: `start`, `end`, or a milestone defined by that event's primitive.
        offset_months: Months added to the milestone. May be negative.
    """

    event: str
    milestone: str
    offset_months: int


Month = int | TimingReference
"""A month counted from the start of the simulation, or a reference to one."""


@dataclass(frozen=True)
class Timing:
    """When an event is active, as configured.

    The event is active from `start` up to, but not including, `end`. An `end` of `None` keeps
    the event active through the end of the horizon.
    """

    start: Month
    end: Month | None


@dataclass(frozen=True)
class EventConfig[C]:
    """The envelope shared by every life event.

    Attributes:
        id: Identifier, unique within a scenario.
        type: Name of the primitive.
        name: Label for display.
        timing: When the event is active.
        config: The primitive's own config dataclass, of type `C`.
    """

    id: str
    type: str
    name: str
    timing: Timing
    config: C


@dataclass(frozen=True)
class ResolvedTiming:
    """When an event is active, in months from the start of the simulation.

    Attributes:
        start: First active month.
        end: First inactive month, or `None` if the event lasts through the horizon.
        milestones: Absolute month of each milestone, including `start` and, when set, `end`.
    """

    start: int
    end: int | None
    milestones: Mapping[str, int]

    def is_active(self, month: int) -> bool:
        """Return whether the event is active in `month`."""
        return self.start <= month and (self.end is None or month < self.end)


@dataclass(frozen=True)
class ResolvedEvent[C]:
    """An event whose timing has been resolved before the run."""

    id: str
    type: str
    name: str
    timing: ResolvedTiming
    config: C
