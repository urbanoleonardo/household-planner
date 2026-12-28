"""Tests for the life-event envelope and timing resolution."""

import dataclasses
from collections.abc import Mapping
from typing import Any

import pytest

from household_planner.events.base import (
    EventConfig,
    Month,
    ResolvedTiming,
    Timing,
    TimingReference,
)
from household_planner.events.timing import ResolvedEvents, TimingError, resolve_timing

HORIZON = 120
SCENARIO = "Offer A with income cap"


@dataclasses.dataclass(frozen=True)
class _TestConfig:
    """Config of a test-only event that carries its milestones."""

    milestones: Mapping[str, int] = dataclasses.field(default_factory=dict)
    cap_end: Month | None = None


def _event(
    event_id: str,
    start: Month = 0,
    end: Month | None = None,
    milestones: Mapping[str, int] | None = None,
    cap_end: Month | None = None,
) -> EventConfig[_TestConfig]:
    """Build a test event."""
    config = _TestConfig(milestones or {}, cap_end)
    return EventConfig(event_id, "test", event_id, Timing(start, end), config)


def _ref(event: str, milestone: str, offset_months: int = 0) -> TimingReference:
    """Build a timing reference."""
    return TimingReference(event, milestone, offset_months)


def _milestones(event: EventConfig[Any]) -> Mapping[str, int]:
    """Return the milestones stored on a test event."""
    return event.config.milestones


def _resolve(*events: EventConfig[_TestConfig]) -> ResolvedEvents:
    """Resolve test events over the default horizon."""
    return resolve_timing(events, HORIZON, SCENARIO, _milestones)


def _child() -> EventConfig[_TestConfig]:
    """Build a child event starting at month 12 with childcare and savings milestones."""
    return _event(
        "child_1",
        start=12,
        milestones={"childcare_start": 12, "childcare_end": 60, "savings_start": 0},
    )


def test_event_config_has_the_envelope_fields() -> None:
    """Check that every event has the five shared keys and cannot be changed."""
    assert [f.name for f in dataclasses.fields(EventConfig)] == [
        "id",
        "type",
        "name",
        "timing",
        "config",
    ]
    event = _event("holiday")
    with pytest.raises(dataclasses.FrozenInstanceError):
        event.name = "Other"  # type: ignore[misc]


def test_holiday_goal_is_active_from_start_up_to_end() -> None:
    """Check that the holiday goal covers months 0 to 5 only."""
    (holiday,) = _resolve(_event("holiday", start=0, end=6)).events

    active = [month for month in range(HORIZON) if holiday.timing.is_active(month)]

    assert active == [0, 1, 2, 3, 4, 5]
    assert not holiday.timing.is_active(-1)


def test_open_ended_event_lasts_through_the_horizon() -> None:
    """Check that an event without an end stays active to the last month."""
    (savings,) = _resolve(_event("savings_pot", start=10)).events

    assert savings.timing.end is None
    assert not savings.timing.is_active(9)
    assert all(savings.timing.is_active(month) for month in range(10, HORIZON))


def test_child_timing_example() -> None:
    """Check the birth, childcare, fee change, and savings months of the first child."""
    resolved = _resolve(_child())
    (child,) = resolved.events

    assert child.timing.start == 12
    assert child.timing.milestones == {
        "start": 12,
        "childcare_start": 24,
        "childcare_end": 72,
        "savings_start": 12,
    }
    fee_change = _ref("child_1", "start", 36)
    assert resolved.resolve_month(fee_change, "child_1", "config.fee_change") == 48


def test_income_cap_end_example() -> None:
    """Check that the income cap ends when childcare ends."""
    job = _event("primary_job", cap_end=_ref("child_1", "childcare_end"))
    resolved = _resolve(job, _child())
    configured = job.config.cap_end
    assert configured is not None

    cap_end = resolved.resolve_month(configured, job.id, "config.income_cap.end")

    assert cap_end == 72
    cap = ResolvedTiming(resolved.events[0].timing.start, cap_end, {})
    assert cap.is_active(71)
    assert not cap.is_active(72)


def test_remortgage_milestone_example() -> None:
    """Check that the first remortgage falls 24 months after the housing event starts."""
    (home,) = _resolve(_event("home", milestones={"remortgage": 24})).events

    assert home.timing.milestones["remortgage"] == 24


def test_consecutive_jobs_example() -> None:
    """Check that a later job can start when an earlier job ends."""
    next_job = _event("next_job", start=_ref("primary_job", "end"))
    resolved = _resolve(next_job, _event("primary_job", start=0, end=48))

    assert [event.id for event in resolved.events] == ["next_job", "primary_job"]
    later, earlier = resolved.events
    assert later.timing.start == 48
    assert earlier.timing.milestones["end"] == 48
    assert not earlier.timing.is_active(48)
    assert later.timing.is_active(48)


def test_references_apply_offsets_and_chains() -> None:
    """Check that offsets and chains of references resolve to absolute months."""
    resolved = _resolve(
        _event("c", start=_ref("b", "start", -2), end=_ref("c", "start", 10)),
        _event("b", start=_ref("a", "midpoint", 3)),
        _event("a", start=5, milestones={"midpoint": 4}),
    )

    c, b, _ = resolved.events
    assert b.timing.start == 12
    assert (c.timing.start, c.timing.end) == (10, 20)
    assert resolved.resolve_month(7, "c", "config.cap_end") == 7


def test_end_may_fall_after_the_horizon() -> None:
    """Check that an end beyond the horizon is accepted."""
    (event,) = _resolve(_event("late", start=HORIZON - 1, end=HORIZON + 12)).events

    assert event.timing.end == HORIZON + 12


def test_events_without_a_milestone_source_resolve() -> None:
    """Check that `start` and `end` are available without a milestone source."""
    (event,) = resolve_timing([_event("plain", end=3)], HORIZON, SCENARIO).events

    assert event.timing.milestones == {"start": 0, "end": 3}


@pytest.mark.parametrize(
    "events",
    [
        [_event("a", start=_ref("a", "start"))],
        [_event("a", start=_ref("a", "end"), end=_ref("a", "start", 5))],
        [_event("a", start=_ref("b", "start")), _event("b", start=_ref("a", "start"))],
        [
            _event("a", end=_ref("b", "midpoint")),
            _event("b", start=_ref("a", "end"), milestones={"midpoint": 1}),
        ],
    ],
)
def test_cycles_are_rejected(events: list[EventConfig[_TestConfig]]) -> None:
    """Check that circular timing references are rejected."""
    with pytest.raises(TimingError, match="timing cycle"):
        _resolve(*events)


@pytest.mark.parametrize(
    ("reference", "message"),
    [
        (_ref("missing", "start"), "unknown event 'missing'"),
        (_ref("child_1", "missing"), "unknown milestone 'missing' of 'child_1'"),
        (_ref("child_1", "end"), "open-ended end of 'child_1'"),
    ],
)
def test_invalid_references_are_rejected(reference: TimingReference, message: str) -> None:
    """Check that missing and open-ended references are rejected with their location."""
    with pytest.raises(TimingError, match=message) as error:
        _resolve(_child(), _event("job", start=reference))
    assert str(error.value).startswith(f"scenario '{SCENARIO}', event 'job', timing.start: ")

    with pytest.raises(TimingError, match=message) as error:
        _resolve(_child(), _event("job", end=reference))
    assert "timing.end" in str(error.value)

    resolved = _resolve(_child())
    with pytest.raises(TimingError, match=message) as error:
        resolved.resolve_month(reference, "job", "config.income_cap.end")
    assert "event 'job', config.income_cap.end" in str(error.value)


@pytest.mark.parametrize("start", [-1, _ref("child_1", "start", -13)])
def test_starts_before_month_zero_are_rejected(start: Month) -> None:
    """Check that a start must not fall before the simulation."""
    with pytest.raises(TimingError, match="timing.start: month .* outside the horizon"):
        _resolve(_child(), _event("job", start=start))


@pytest.mark.parametrize(
    ("start", "expected"),
    [(HORIZON, HORIZON), (HORIZON + 60, HORIZON + 60), (_ref("child_1", "childcare_end", 48), 120)],
)
def test_starts_after_the_horizon_are_accepted(start: Month, expected: int) -> None:
    """Check that an event may start at or after the horizon."""
    _, job = _resolve(_child(), _event("job", start=start)).events

    assert job.timing.start == expected


def test_links_to_events_after_the_horizon_resolve() -> None:
    """Check that references to milestones of a later event still resolve."""
    late = _event("late", start=HORIZON + 12, end=HORIZON + 24, milestones={"mid": 6})
    linked = _event("linked", start=0, end=_ref("late", "mid", -20))

    resolved = _resolve(linked, late)

    assert resolved.events[0].timing.end == HORIZON - 2
    assert resolved.events[1].timing.milestones["mid"] == HORIZON + 18
    assert resolved.resolve_month(_ref("late", "end"), "linked", "config.cap_end") == 144


@pytest.mark.parametrize("end", [10, 4, _ref("job", "start")])
def test_ends_not_after_their_start_are_rejected(end: Month) -> None:
    """Check that an end must be after its start."""
    with pytest.raises(TimingError, match="timing.end: month .* must be after"):
        _resolve(_event("job", start=10, end=end))


def test_duplicate_ids_and_reserved_milestones_are_rejected() -> None:
    """Check that ambiguous event ids and milestone names are rejected."""
    with pytest.raises(TimingError, match="repeats an earlier event id"):
        _resolve(_event("a"), _event("a"))
    with pytest.raises(TimingError, match="redefines the 'start' milestone"):
        _resolve(_event("a", milestones={"start": 0}))
