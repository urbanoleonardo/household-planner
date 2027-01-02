"""Tests for linking event timing to other events."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import load_inputs
from app.edits import replace_at, value_at
from app.inputs import events, shared
from app.inputs.editor import calendar_of, replace_event
from app.inputs.job import job_note
from app.inputs.timing import describe_link, is_timing, resolve_link
from app.inputs.validation import _links_to, check
from app.layout import Shell
from app.state import AppState
from app.storage import Store
from household_planner.config import ConfigSet, EventScenario, GrowthSetting
from household_planner.events.base import EventConfig, Timing, TimingReference
from household_planner.events.scenario import resolve_scenarios

EXAMPLE = load_inputs()
CHILD, _HOME = EXAMPLE.household.shared_events
HOME = replace(_HOME, timing=Timing(36, None), config=replace(_HOME.config, earlier_checks=(24,)))
JOB = EXAMPLE.household.scenarios[0].events[0]
HOUSEHOLD = replace(
    EXAMPLE.household,
    shared_events=(CHILD, HOME),
    scenarios=(EventScenario("Plan", (JOB,), (), ()),),
)
CONFIG = replace(EXAMPLE, household=HOUSEHOLD)
BIRTH = TimingReference("child_1", "start", 0)


def _visit(steps: Callable[[User, AppState], Awaitable[None]], config: ConfigSet = CONFIG) -> None:
    state = AppState(config, "Example", n_paths=5)

    async def visit() -> None:
        async with user_simulation(lambda: Shell(state)) as user:
            await user.open("/")
            await steps(user, state)

    asyncio.run(visit())


def _click(user: User, *markers: str) -> None:
    for marker in markers:
        user.find(marker=marker).click()


def _find(user: User, marker: str) -> Any:
    return next(iter(user.find(marker=marker).elements))


def _set(user: User, marker: str, value: Any) -> None:
    with user:
        _find(user, marker).set_value(value)


def _open_shared(user: User, event_id: str) -> None:
    _click(user, "Shared setup", "setup-tab:events", f"event:{event_id}")


def _event(state: AppState, event_id: str) -> Any:
    assert state.config is not None
    household = state.config.household
    events = (*household.scenarios[0].events, *household.shared_events)
    return next(event for event in events if event.id == event_id)


def _with(*events: Any) -> ConfigSet:
    household = HOUSEHOLD
    for event in events:
        scope = "Plan" if event.id == JOB.id else None
        household = replace_event(household, scope, event)
    return replace(CONFIG, household=household)


def test_links_resolve_follow_and_round_trip() -> None:
    """Check that a link made in the editor follows its event and survives saving."""

    async def steps(user: User, state: AppState) -> None:
        _click(user, "event:primary_job")
        assert "open" not in _find(user, "mode:timing.start").options
        _set(user, "mode:timing.start", "linked")
        assert _event(state, "primary_job").timing.start == BIRTH
        await user.should_see("Falls in Jan 2031")
        _set(user, "offset:timing.start", "3")
        _set(user, "direction:timing.start", 1)
        _set(user, "mode:timing.end", "linked")
        _set(user, "link-event:timing.end", "child_1")
        _set(user, "link-milestone:timing.end", "childcare_end")
        _set(user, "offset:timing.end", "0")
        job = _event(state, "primary_job")
        assert job.timing == Timing(
            replace(BIRTH, offset_months=3), TimingReference("child_1", "childcare_end", 0)
        )
        await user.should_see("Falls in Apr 2031")
        await user.should_see("Last active month: Dec 2035")
        await user.should_see("Apr 2031.")

        _click(user, "close-editor")
        _open_shared(user, "child_1")
        _set(user, "month:timing.start", "2031-03")
        assert state.config is not None
        store = Store()
        store.save("Links", state.config, {})
        loaded, _ = store.load("Links")
        assert loaded == state.config
        (scenario,) = resolve_scenarios(loaded.household)
        view = scenario.view(scenario.simulation_months)
        timing = next(e.timing for e in view.events if e.id == "primary_job")
        assert (timing.start, timing.end) == (17, 74)

    _visit(steps)


def test_switching_back_keeps_the_month_and_reset_restores_the_link() -> None:
    """Check that a cap's link can become a fixed month, open, and return."""
    key = "config.income_caps.0.end"

    def end(state: AppState) -> Any:
        return _event(state, "child_1").config.income_caps[0].end

    async def steps(user: User, state: AppState) -> None:
        _open_shared(user, "child_1")
        assert _find(user, f"link-event:{key}").value == "child_1"
        _set(user, f"mode:{key}", "fixed")
        assert end(state) == 72
        _set(user, f"mode:{key}", "open")
        assert end(state) is None
        _click(user, f"reset:{key}")
        assert state.config == CONFIG
        assert _find(user, f"link-milestone:{key}").value == "childcare_end"
        _set(user, f"offset:{key}", "x")
        await user.should_see("Enter a whole number.")
        user.find("Run simulation").click()
        await user.should_see("Fix 1 problem before running:")
        _set(user, f"offset:{key}", "2")
        await user.should_not_see("Fix 1 problem before running:")
        assert end(state).offset_months == 2

    _visit(steps)


def test_circular_links_are_refused() -> None:
    """Check that a link closing a cycle is refused and the stored value stays."""
    home = replace(HOME, timing=Timing(replace(BIRTH, offset_months=24), None))
    job = replace(JOB, timing=Timing(6, None))
    local = replace(CHILD, timing=Timing(6, None))
    scenario = EventScenario("Plan", (job, local), (), ())
    config = replace(
        CONFIG, household=replace(HOUSEHOLD, shared_events=(CHILD, home), scenarios=(scenario,))
    )

    async def refuse(user: User, state: AppState) -> None:
        _click(user, "event:child_1")
        _set(user, "mode:timing.start", "linked")
        before = _event(state, "child_1")
        assert before.timing.start.event == "primary_job"
        _set(user, "link-event:timing.start", "home")
        await user.should_see("That would make a circular link: Home already depends")
        assert _event(state, "child_1") == before
        assert _find(user, "link-event:timing.start").value == "primary_job"

    _visit(refuse, config)


def test_loaded_cycles_and_missing_links_can_be_fixed() -> None:
    """Check that broken links from a file read plainly and can be replaced."""
    loop = replace(CHILD, timing=Timing(TimingReference("home", "start", 0), None))
    home = replace(HOME, timing=Timing(BIRTH, None))
    problems = check(_with(loop, home), ["Plan"])
    assert any("Circular link between" in p.message for p in problems)

    gone = _with(replace(JOB, timing=Timing(TimingReference("old", "start", 0), None)))

    async def steps(user: User, state: AppState) -> None:
        _click(user, "event:primary_job")
        assert _find(user, "link-event:timing.start").options["old"] == "Deleted event"
        await user.should_see("The linked event no longer exists.")
        _set(user, "link-event:timing.start", "child_1")
        assert _event(state, "primary_job").timing.start == BIRTH
        await user.should_see("Falls in Jan 2031")

    _visit(steps, gone)


def test_a_lone_event_says_what_it_needs() -> None:
    """Check the message when there is nothing to link to."""
    config = replace(CONFIG, household=replace(HOUSEHOLD, shared_events=(HOME,)))

    async def steps(user: User, state: AppState) -> None:
        _open_shared(user, "home")
        _set(user, "mode:timing.start", "linked")
        await user.should_see("Add another event first")
        _set(user, "mode:config.earlier_checks.0", "linked")
        assert _event(state, "home").config.earlier_checks == (
            TimingReference("home", "start", -12),
        )

    _visit(steps, config)


def test_helpers_and_summaries() -> None:
    """Check field detection, wording, the job note, and the differences summary."""
    assert is_timing(HOME, ("config", "earlier_checks", 0))
    assert not is_timing(HOME, ("config", "earlier_checks"))
    assert not is_timing(HOME, ("config", "price_gbp"))
    broken = replace(JOB, timing=Timing(5, 3))
    assert resolve_link((CHILD, broken), BIRTH, 120) == 12
    names = {"child_1": "First child"}
    assert describe_link(replace(BIRTH, offset_months=-1), names) == (
        "1 month before First child, starts"
    )
    calendar = calendar_of(HOUSEHOLD)
    local = replace(HOME, timing=Timing(BIRTH, None))
    assert shared.changed_fields(HOME, local, calendar, names=names) == [
        "Starts: linked to First child, starts (shared Jan 2033)"
    ]
    later = replace(JOB, id="later", name="Later", timing=Timing(20, None))
    job = replace_at(JOB, ("timing", "start"), BIRTH)
    household = replace(HOUSEHOLD, scenarios=(EventScenario("Plan", (job, later), (), ()),))
    note = job_note(household, "Plan", "primary", event=job, calendar=calendar)
    assert "Jan 2031" in note and "Later replaces it in Sep 2031" in note


def test_an_unreadable_offset_survives_leaving_the_editor() -> None:
    """Check that a bad offset is kept until it is fixed or replaced."""
    key = "config.income_caps.0.end"

    async def steps(user: User, state: AppState) -> None:
        _open_shared(user, "child_1")
        _set(user, f"offset:{key}", "")
        _click(user, "close-editor", "event:child_1")
        assert _find(user, f"offset:{key}").value == ""
        await user.should_see("Enter a whole number.")
        _set(user, f"mode:{key}", "fixed")
        await user.should_not_see("Enter a whole number.")

    _visit(steps)


@pytest.mark.parametrize(
    ("milestone", "option", "message"),
    [
        ("start", "First child (missing)", "First child is no longer here. Choose another event"),
        ("end", "First child", "First child now runs until the end. Choose another milestone"),
    ],
)
def test_broken_links_say_what_to_do(milestone: str, option: str, message: str) -> None:
    """Check that a deleted target or an opened end is explained on the field and on Run."""
    job = replace(JOB, timing=Timing(TimingReference("child_1", milestone, 0), None))
    config = _with(job, replace(CHILD, timing=Timing(12, 24)))

    async def steps(user: User, state: AppState) -> None:
        _open_shared(user, "child_1")
        if milestone == "start":
            _click(user, "remove-event", "confirm-remove-event")
        else:
            _set(user, "mode:timing.end", "open")
            _click(user, "close-editor")
        _click(user, "Plan")
        await user.should_not_see("refers to")
        _click(user, "event:primary_job")
        assert _find(user, "link-event:timing.start").options["child_1"] == option
        await user.should_see(message)
        await user.should_not_see("Refers to")
        user.find("Run simulation").click()
        await user.should_see(marker="problem:0")
        assert message in _find(user, "problem:0").text

    _visit(steps, config)


from household_planner.events.spending_change import SpendingChangeConfig

CAR = EventConfig(
    "car",
    "spending_change",
    "Car costs",
    Timing(6, None),
    SpendingChangeConfig("add", "car", "Car costs", 150.0, GrowthSetting("linked", 0.0)),
)


@pytest.mark.parametrize(
    ("event", "path"),
    [
        (HOME, ("timing", "start")),
        (HOME, ("timing", "end")),
        (HOME, ("config", "earlier_checks", 0)),
        (CHILD, ("config", "income_caps", 0, "start")),
        (CHILD, ("config", "income_caps", 0, "end")),
        (CAR, ("config", "item_end")),
    ],
)
def test_every_linkable_field_reopens_with_its_control(event: Any, path: tuple[Any, ...]) -> None:
    """Check that each linked field keeps its control and shows a broken link beside it."""
    key = ".".join(map(str, path))
    anchor = replace(CAR, id="anchor", name="Anchor")
    anchor = replace(anchor, config=replace(CAR.config, item="anchor", item_name="Anchor"))
    link = TimingReference("anchor", "start", 40)
    household = replace(HOUSEHOLD, shared_events=(anchor, event))
    config = replace(CONFIG, household=household)

    async def steps(user: User, state: AppState) -> None:
        _open_shared(user, event.id)
        _set(user, f"mode:{key}", "linked")
        _set(user, f"link-event:{key}", "anchor")
        _click(user, "close-editor", f"event:{event.id}")
        assert _find(user, f"link-event:{key}").value == "anchor"
        await user.should_not_see("Offset (months)")
        _click(user, "close-editor", "event:anchor", "remove-event", "confirm-remove-event")
        _click(user, f"event:{event.id}")
        field = _find(user, f"mode:{key}")
        while "hp-field" not in field.classes:
            field = field.parent_slot.parent
        shown = [getattr(e, "text", "") for e in field.descendants()]
        assert any("Anchor is no longer here. Choose another event" in t for t in shown)
        _set(user, f"mode:{key}", "fixed")
        assert isinstance(value_at(_event(state, event.id), path), int)

    _visit(steps, config)
    linked = replace_at(event, path, link)
    assert _links_to(linked, "anchor")
    broken = replace(HOUSEHOLD, shared_events=(linked,))
    (problem,) = check(replace(CONFIG, household=broken), ["Plan"])
    assert problem.path == path


def test_linked_budget_checks_elsewhere() -> None:
    """Check labels, duplicates, and copies of linked budget checks."""
    linked = replace_at(HOME, ("config", "earlier_checks"), (BIRTH,))
    assert shared.changed_fields(
        HOME, linked, calendar_of(HOUSEHOLD), names={"child_1": "First child"}
    ) == ["Earlier budget check, 1: linked to First child, starts (shared Jan 2032)"]
    twice = replace_at(HOME, ("config", "earlier_checks"), (BIRTH, 12))
    (problem,) = check(_with(twice), ["Plan"])
    assert problem.path == ("config", "earlier_checks", 0)
    assert problem.where.endswith("Earlier budget check, 1")
    source = EventScenario("Source", (CHILD, linked), (), ())
    household = replace(HOUSEHOLD, shared_events=(), scenarios=(*HOUSEHOLD.scenarios, source))
    assert events.new_event(household, "Plan", "new_home").config.earlier_checks == (12,)
