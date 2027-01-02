"""Shared types for life events."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, ClassVar, Protocol

from household_planner.config import ConfigError, SavingsPot, SpendingItem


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


def event_error(scenario_name: str, event_id: str, key: str, problem: str) -> ConfigError:
    """Build an error that names the scenario, the event, and the key."""
    return ConfigError(f"scenario '{scenario_name}', event '{event_id}', {key}: {problem}")


class Phase(Enum):
    """The points in each simulated month where events act, in running order."""

    HOME_VALUE = auto()
    PAY_GROWTH = auto()
    FINANCING = auto()
    PLANS = auto()
    INCOME = auto()
    SPENDING = auto()
    SAVING = auto()
    REPORT = auto()


@dataclass(frozen=True)
class Claim:
    """An exclusive resource an event holds for some of its months.

    Attributes:
        resource: Name of the resource, such as `job:primary`.
        start_offset_months: First held month, counted from the event's start.
        end_offset_months: First month no longer held, counted from the event's start, or
            `None` to hold the resource until the event ends.
    """

    resource: str
    start_offset_months: int = 0
    end_offset_months: int | None = None


@dataclass(frozen=True)
class ResolvedIncomeCap:
    """An income cap whose months have been resolved before the run.

    Attributes:
        event_id: Id of the event that holds the cap.
        key: Config key of the cap within that event.
        member: Id of the member whose income is capped.
        cap_gbp: Annual income cap.
        start: First month the cap applies.
        end: First month the cap no longer applies, or `None` if it lasts through the horizon.
    """

    event_id: str
    key: str
    member: str
    cap_gbp: float
    start: int
    end: int | None

    def is_active(self, month: int) -> bool:
        """Return whether the cap applies in `month`."""
        return self.start <= month and (self.end is None or month < self.end)

    def overlaps(self, start: int, end: int | None) -> bool:
        """Return whether the cap shares a month with the span from `start` to `end`."""
        if end is not None and end <= start:
            return False
        return (end is None or self.start < end) and (self.end is None or start < self.end)


@dataclass(frozen=True)
class JobPause:
    """A pause of one job from the start of the run, set by a stress case.

    Attributes:
        event_id: Id of the paused job.
        months: Number of paused months. The job resumes in month `months`.
    """

    event_id: str
    months: int


@dataclass(frozen=True)
class ScenarioView:
    """A scenario with its events resolved, as seen by each primitive's validation.

    Attributes:
        name: Name of the scenario.
        horizon: Number of simulated months.
        members: Ids of the household's members, in order.
        events: Resolved events in their configured order.
        income_caps: The income caps the events hold, which may fall outside their events.
        spending_items: Named spending items after the scenario's overrides.
        savings_pots: Savings pots after the scenario's overrides.
        job_pause: The job paused at the start of the run, if any.
    """

    name: str
    horizon: int
    members: tuple[str, ...]
    events: tuple[ResolvedEvent[Any], ...]
    _resolve_month: Callable[[Month, str, str], int] = field(repr=False, compare=False)
    income_caps: tuple[ResolvedIncomeCap, ...] = ()
    spending_items: tuple[SpendingItem, ...] = ()
    savings_pots: tuple[SavingsPot, ...] = ()
    job_pause: JobPause | None = None

    def resolve_month(self, value: Month, event_id: str, key: str) -> int:
        """Resolve a month stored in an event's config, such as an income cap end."""
        return self._resolve_month(value, event_id, key)

    def error(self, event_id: str, key: str, problem: str) -> ConfigError:
        """Build an error that names this scenario, the event, and the key."""
        return event_error(self.name, event_id, key, problem)


@dataclass(frozen=True)
class RunContext:
    """What every event instance of one run shares.

    Attributes:
        scenario: The resolved scenario.
        n_paths: Number of simulated paths.
        state: Run state supplied by the core loop, such as accounts and the draw source.
        shared: State that event instances of one run keep between them, by name.
    """

    scenario: ScenarioView
    n_paths: int
    state: Any = None
    shared: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)


@dataclass(frozen=True)
class MonthContext:
    """The month an event instance acts in.

    Attributes:
        month: Month counted from the start of the simulation.
        state: Monthly state supplied by the core loop, such as the ledger.
    """

    month: int
    state: Any = None


class EventInstance(Protocol):
    """One event bound to a run, holding that event's per-path state."""

    def step(self, phase: Phase, month: MonthContext) -> None:
        """Apply the event for one month across all paths."""
        ...


class Primitive[C](Protocol):
    """A reusable kind of life event."""

    type: ClassVar[str]
    config_type: ClassVar[type[Any]]
    phases: ClassVar[tuple[Phase, ...]]

    def milestones(self, event: EventConfig[C]) -> Mapping[str, int]:
        """Return named offsets from the event's start."""
        ...

    def claims(self, event: EventConfig[C]) -> tuple[Claim, ...]:
        """Return the exclusive resources the event holds."""
        ...

    def validate(self, event: ResolvedEvent[C], scenario: ScenarioView) -> None:
        """Check the event's values and its references to members and other events."""
        ...

    def bind(self, event: ResolvedEvent[C], run: RunContext) -> EventInstance:
        """Create the event's instance for a run."""
        ...
