"""Tests for the primitive registry and the event timeline."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import ClassVar

import pytest

from household_planner.config import DEFAULT_CONFIG_FOLDER, ConfigError
from household_planner.events import REGISTRY, PrimitiveRegistry
from household_planner.events.base import (
    Claim,
    EventConfig,
    Month,
    MonthContext,
    Phase,
    ResolvedEvent,
    RunContext,
    ScenarioView,
    Timing,
    TimingReference,
)
from household_planner.events.scenario import current_jobs, load_scenarios
from household_planner.events.timeline import Timeline, resolve_scenario

HORIZON = 120
SCENARIO = "Offer A with income cap"
MEMBERS = ("primary", "partner")


@dataclass(frozen=True)
class _PlainConfig:
    """Config of a test-only event."""

    claims: tuple[Claim, ...] = ()
    milestones: Mapping[str, int] = field(default_factory=dict)
    valid: bool = True


@dataclass(frozen=True)
class _MemberConfig(_PlainConfig):
    """Config of a test-only event that belongs to a member."""

    member: str = "primary"


class _Recorder:
    """Instance that records each call in the month's state."""

    def __init__(self, event_id: str) -> None:
        self.event_id = event_id

    def step(self, phase: Phase, month: MonthContext) -> None:
        month.state.append((self.event_id, phase, month.month))


class _PlainPrimitive:
    """Test-only primitive."""

    type: ClassVar[str] = "plain"
    config_type: ClassVar[type] = _PlainConfig
    phases: ClassVar[tuple[Phase, ...]] = (Phase.INCOME, Phase.SPENDING)

    def milestones(self, event: EventConfig[_PlainConfig]) -> Mapping[str, int]:
        return event.config.milestones

    def claims(self, event: EventConfig[_PlainConfig]) -> tuple[Claim, ...]:
        return event.config.claims

    def validate(self, event: ResolvedEvent[_PlainConfig], scenario: ScenarioView) -> None:
        if not event.config.valid:
            raise scenario.error(event.id, "config.valid", "must be true.")

    def bind(self, event: ResolvedEvent[_PlainConfig], run: RunContext) -> _Recorder:
        run.state.append(event.id)
        return _Recorder(event.id)


class _MemberPrimitive(_PlainPrimitive):
    """Test-only primitive for events that belong to a member."""

    type: ClassVar[str] = "member"
    config_type: ClassVar[type] = _MemberConfig
    phases: ClassVar[tuple[Phase, ...]] = (Phase.INCOME,)


def _registry() -> PrimitiveRegistry:
    """Return a registry with the test-only primitives."""
    return PrimitiveRegistry([_PlainPrimitive(), _MemberPrimitive()])


def _plain(
    event_id: str, start: Month = 0, end: Month | None = None, **config: object
) -> EventConfig[_PlainConfig]:
    """Build a plain test event."""
    return EventConfig(event_id, "plain", event_id, Timing(start, end), _PlainConfig(**config))


def _member(
    event_id: str, member: str, start: Month = 0, end: Month | None = None
) -> EventConfig[_MemberConfig]:
    """Build a test event that holds its member's job slot."""
    config = _MemberConfig(claims=(Claim(f"job:{member}"),), member=member)
    return EventConfig(event_id, "member", event_id, Timing(start, end), config)


def _resolve(*events: EventConfig) -> ScenarioView:
    """Resolve test events into a scenario."""
    return resolve_scenario(events, HORIZON, SCENARIO, MEMBERS, _registry())


def _timeline(*events: EventConfig) -> tuple[Timeline, list[str]]:
    """Build a timeline and return it with the order in which events were bound."""
    bound: list[str] = []
    run = RunContext(_resolve(*events), n_paths=4, state=bound)
    return Timeline(run, _registry()), bound


def _calls(timeline: Timeline, phase: Phase, month: int) -> list[str]:
    """Return the ids of the events called in one phase of one month."""
    calls: list[tuple[str, Phase, int]] = []
    timeline.step(phase, MonthContext(month, calls))
    assert all(called == phase and at == month for _, called, at in calls)
    return [event_id for event_id, _, _ in calls]


def test_registry_maps_type_names_to_primitives_and_configs() -> None:
    """Check that the registry returns primitives and their config dataclasses."""
    plain = _PlainPrimitive()
    registry = PrimitiveRegistry([plain])
    registry.register(_MemberPrimitive())

    assert registry.get("plain") is plain
    assert "member" in registry
    assert registry.config_types() == {"plain": _PlainConfig, "member": _MemberConfig}
    assert "plain" not in REGISTRY


def test_registry_rejects_repeated_and_unknown_types() -> None:
    """Check that a type is registered once and unknown types are reported."""
    registry = _registry()

    with pytest.raises(ValueError, match="'plain' is already registered"):
        registry.register(_PlainPrimitive())
    with pytest.raises(KeyError, match="Unknown event type 'missing'"):
        registry.get("missing")


def test_phases_follow_the_design_order() -> None:
    """Check the order of the event phases."""
    assert [phase.name for phase in Phase] == [
        "HOME_VALUE",
        "PAY_GROWTH",
        "FINANCING",
        "PLANS",
        "INCOME",
        "SPENDING",
        "SAVING",
        "REPORT",
    ]


def test_timeline_calls_active_events_registered_for_the_phase() -> None:
    """Check that only active events registered for a phase are called."""
    timeline, _ = _timeline(_plain("holiday", 2, 4), _member("job", "primary"))

    assert _calls(timeline, Phase.INCOME, 1) == ["job"]
    assert _calls(timeline, Phase.INCOME, 2) == ["job", "holiday"]
    assert _calls(timeline, Phase.SPENDING, 3) == ["holiday"]
    assert _calls(timeline, Phase.SPENDING, 4) == []
    assert _calls(timeline, Phase.REPORT, 3) == []
    assert _calls(timeline, Phase.INCOME, HORIZON - 1) == ["job"]


def test_timeline_orders_by_start_then_member_then_position() -> None:
    """Check the order of events within a phase."""
    timeline, bound = _timeline(
        _plain("late", 5),
        _member("partner_job", "partner"),
        _plain("alpha"),
        _member("primary_job", "primary"),
        _plain("beta"),
    )

    expected = ["alpha", "primary_job", "beta", "partner_job", "late"]
    assert bound == expected
    assert _calls(timeline, Phase.INCOME, 5) == expected


def test_primary_job_runs_before_partner_job() -> None:
    """Check that the primary job runs first even when listed later."""
    timeline, _ = _timeline(_member("partner_job", "partner"), _member("primary_job", "primary"))

    assert _calls(timeline, Phase.INCOME, 0) == ["primary_job", "partner_job"]


def test_scenario_resolves_timing_with_primitive_milestones() -> None:
    """Check that resolution uses each primitive's milestones."""
    child = _plain("child_1", 12, milestones={"childcare_end": 60})
    scenario = _resolve(child, _plain("later", TimingReference("child_1", "childcare_end", 0)))

    assert [event.id for event in scenario.events] == ["child_1", "later"]
    assert scenario.events[1].timing.start == 72
    reference = TimingReference("child_1", "childcare_end", 0)
    assert scenario.resolve_month(reference, "later", "config.income_cap.end") == 72


def test_duplicate_ids_are_rejected() -> None:
    """Check that event ids are unique within a scenario."""
    with pytest.raises(ConfigError, match="event 'job', id: repeats an earlier event id"):
        _resolve(_plain("job"), _member("job", "primary"))


def test_overlapping_claims_are_rejected() -> None:
    """Check that two jobs for one member cannot overlap."""
    with pytest.raises(ConfigError, match="overlaps event 'first' on resource 'job:primary'"):
        _resolve(_member("first", "primary", 0, 48), _member("second", "primary", 36, 60))


def test_open_ended_claim_overlaps_a_later_claim() -> None:
    """Check that a claim without an end lasts through the horizon."""
    with pytest.raises(ConfigError, match="overlaps event 'first'"):
        _resolve(_member("first", "primary"), _member("second", "primary", 100))


def test_consecutive_and_distinct_claims_are_allowed() -> None:
    """Check that consecutive jobs and jobs of different members are accepted."""
    scenario = _resolve(
        _member("first", "primary", 0, 48),
        _member("second", "primary", 48),
        _member("partner_job", "partner"),
    )

    assert len(scenario.events) == 3


def test_claims_can_cover_part_of_an_event() -> None:
    """Check that claims limited by offsets overlap only within those offsets."""
    leave = (Claim("leave:primary", 0, 6),)
    _resolve(_plain("a", 12, claims=leave), _plain("b", 18, claims=leave))
    _resolve(_plain("a", 12, claims=leave), _plain("b", 12, claims=(Claim("leave:primary", 0, 0),)))

    with pytest.raises(ConfigError, match="overlaps event 'a' on resource 'leave:primary'"):
        _resolve(_plain("a", 12, claims=leave), _plain("b", 17, claims=leave))


def test_invalid_events_are_rejected() -> None:
    """Check that unknown types, wrong configs, unknown members, and invalid values fail."""
    unknown = EventConfig("x", "missing", "x", Timing(0, None), _PlainConfig())
    wrong = EventConfig("x", "member", "x", Timing(0, None), _PlainConfig())

    with pytest.raises(ConfigError, match="type: unknown event type 'missing'"):
        _resolve(unknown)
    with pytest.raises(ConfigError, match="config: must be a _MemberConfig"):
        _resolve(wrong)
    with pytest.raises(ConfigError, match="config.member: unknown member 'other'"):
        _resolve(_member("x", "other"))
    with pytest.raises(ConfigError, match=f"scenario '{SCENARIO}', event 'x', config.valid"):
        _resolve(_plain("x", valid=False))


def test_replaced_jobs_end_at_their_successor() -> None:
    """Check that the timeline stops a job when the member's next job starts."""
    scenario = load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")[0]
    (current,) = current_jobs(scenario.household)
    later = EventConfig("later", "job", "Later", Timing(10, None), current.config)
    view = resolve_scenario(
        (current, later), HORIZON, SCENARIO, MEMBERS, REGISTRY, frozenset({current.id})
    )

    assert [event.timing.end for event in view.events] == [10, None]
