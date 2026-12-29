"""Tests for adding and removing life events and parental leave entries."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace

import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import load_inputs
from app.edits import add_scenario
from app.inputs import events
from app.inputs.editor import resolve
from app.inputs.validation import check
from app.layout import Shell
from app.state import AppState
from household_planner.config import ConfigSet
from household_planner.events import REGISTRY
from household_planner.events.base import TimingReference

CONFIG = load_inputs()
HOUSEHOLD = CONFIG.household
FIRST = HOUSEHOLD.scenarios[0].name


def _linked() -> ConfigSet:
    """Return the example with the first scenario's job ending when childcare ends."""
    first, *rest = HOUSEHOLD.scenarios
    job = first.events[0]
    end = TimingReference("child_1", "childcare_end", 0)
    job = replace(job, timing=replace(job.timing, end=end))
    scenarios = (replace(first, events=(job,)), *rest)
    return replace(CONFIG, household=replace(HOUSEHOLD, scenarios=scenarios))


def _visit(check_: Callable[[User, Shell], Awaitable[None]], config: ConfigSet = CONFIG) -> None:
    shells: list[Shell] = []
    state = AppState(config, "Example", n_paths=5)

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check_(user, shells[-1])

    asyncio.run(visit())


def _empty() -> ConfigSet:
    """Return the example with renamed people and no events."""
    people = tuple(
        replace(m, id=f"person_{i}", current_job=None)
        for i, m in enumerate(HOUSEHOLD.household.members)
    )
    household = replace(
        HOUSEHOLD,
        household=replace(HOUSEHOLD.household, members=people),
        shared_events=(),
        scenarios=tuple(replace(s, events=(), remove_events=()) for s in HOUSEHOLD.scenarios),
    )
    return replace(CONFIG, household=household)


def test_new_events_start_from_existing_ones() -> None:
    """Check that a new event copies an existing event of its type under a new id."""
    assert set(events.event_types()) == set(REGISTRY.config_types())
    assert events.event_types()[:2] == ("job", "child")
    child = next(e for e in HOUSEHOLD.shared_events if e.type == "child")
    new = events.new_event(HOUSEHOLD, FIRST, "child")
    assert new.config.parental_leave == child.config.parental_leave
    assert new.id == "child_2" and new.name == "New child"
    assert new.config.income_caps == ()
    added = events.add_event(HOUSEHOLD, FIRST, new)
    again = events.new_event(added, FIRST, "child")
    assert again.id == "child_3" and again.name == "New child 2"
    assert events.new_event(HOUSEHOLD, FIRST, "child", frozenset({"child_2"})).id == "child_3"
    job = events.new_event(HOUSEHOLD, FIRST, "job")
    assert job.config.member == "partner" and job.timing.start == 0
    assert job.config.sign_on_bonus_gbp is None
    taken = events.add_event(HOUSEHOLD, FIRST, job)
    later = events.new_event(taken, FIRST, "job")
    assert later.config.member == "primary" and later.timing.start == 1


def test_new_job_avoids_a_linked_start_month() -> None:
    """Check that a new New job does not reuse a linked start month."""
    first = HOUSEHOLD.scenarios[0]
    offer = first.events[0]
    linked = replace(
        offer, timing=replace(offer.timing, start=TimingReference("child_1", "start", 0))
    )
    household = replace(
        HOUSEHOLD,
        scenarios=(replace(first, events=(linked,)), *HOUSEHOLD.scenarios[1:]),
    )
    partner = events.new_event(household, FIRST, "job")
    household = events.add_event(household, FIRST, partner)
    later = events.new_event(household, FIRST, "job")
    assert later.config.member == "primary"
    household = events.add_event(household, FIRST, later)
    present = (*household.shared_events, *household.scenarios[0].events)
    resolved = next(
        event
        for event in resolve(present, FIRST, household.simulation_months).events
        if event.id == later.id
    )
    assert resolved.timing.start != 12


def test_moved_new_job_keeps_a_linked_end() -> None:
    """Check that moving a new New job keeps a copied linked end."""
    first = HOUSEHOLD.scenarios[0]
    offer = first.events[0]
    end = TimingReference("child_1", "childcare_end", 0)
    linked = replace(offer, timing=replace(offer.timing, end=end))
    household = replace(
        HOUSEHOLD,
        scenarios=(replace(first, events=(linked,)), *HOUSEHOLD.scenarios[1:]),
    )
    partner = events.new_event(household, FIRST, "job")
    household = events.add_event(household, FIRST, partner)
    later = events.new_event(household, FIRST, "job")
    assert later.config.member == "primary" and later.timing.start == 1
    assert later.timing.end == end


def test_new_events_fall_back_to_the_example_with_mapped_people() -> None:
    """Check that an empty household gets example events for its own people."""
    household = _empty().household
    job = events.new_event(household, None, "job")
    assert job.config.member == "person_0"
    offer = next(e for e in HOUSEHOLD.scenarios[0].events if e.type == "job")
    linked = replace(
        offer, timing=replace(offer.timing, end=TimingReference("child_1", "start", 0))
    )
    only = replace(household, scenarios=(replace(household.scenarios[0], events=(linked,)),))
    copied = events.new_event(only, None, "job")
    assert not isinstance(copied.timing.end, TimingReference)
    household = events.add_event(household, None, job)
    assert events.new_event(household, FIRST, "job").config.member == "person_1"
    child = events.new_event(household, None, "child")
    assert [leave.member for leave in child.config.parental_leave] == ["person_0"]
    assert child.config.income_caps == ()
    for kind in ("child", "new_home"):
        household = events.add_event(household, None, events.new_event(household, None, kind))
    assert check(replace(CONFIG, household=household), [FIRST]) == []


def test_housing_is_offered_once() -> None:
    """Check that housing is unavailable once the scenario has one."""
    assert events.unavailable(HOUSEHOLD, FIRST, "new_home")
    assert events.unavailable(HOUSEHOLD, None, "new_home")
    assert events.unavailable(HOUSEHOLD, FIRST, "job") is None
    assert events.unavailable(HOUSEHOLD, FIRST, "spending_change") is None
    assert events.unavailable(_empty().household, FIRST, "new_home") is None


def test_removing_events_finds_links_and_clears_changes() -> None:
    """Check that linked events are named and a removed shared event leaves no changes."""
    assert events.dependents(_linked().household, None, "child_1")
    assert events.dependents(HOUSEHOLD, None, "home") == []
    child = next(e for e in HOUSEHOLD.shared_events if e.id == "child_1")
    cap = replace(child.config.income_caps[0], start=TimingReference("home", "start", 0))
    capped = replace(child, config=replace(child.config, income_caps=(cap,)))
    household = replace(
        HOUSEHOLD,
        shared_events=tuple(capped if e.id == "child_1" else e for e in HOUSEHOLD.shared_events),
    )
    assert events.dependents(household, None, "home") == [
        "First child: income cap for Primary earner"
    ]
    partner = next(m for m in HOUSEHOLD.household.members if m.id == "partner")
    assert partner.current_job is not None
    linked_job = replace(partner.current_job, end=TimingReference("child_1", "childcare_end", 0))
    members = tuple(
        replace(m, current_job=linked_job) if m.id == "partner" else m
        for m in HOUSEHOLD.household.members
    )
    household = replace(HOUSEHOLD, household=replace(HOUSEHOLD.household, members=members))
    assert "Partner's current job" in events.dependents(household, None, "child_1")
    child = next(e for e in HOUSEHOLD.shared_events if e.id == "child_1")
    first, second, *rest = HOUSEHOLD.scenarios
    changed = replace(
        HOUSEHOLD,
        scenarios=(
            replace(first, events=(*first.events, child)),
            replace(second, remove_events=("child_1",)),
            *rest,
        ),
    )
    removed = events.remove_event(changed, None, "child_1")
    assert all(e.id != "child_1" for e in removed.shared_events)
    assert all(e.id != "child_1" for s in removed.scenarios for e in s.events)
    assert removed.scenarios[1].remove_events == ()


def test_add_event_opens_the_editor() -> None:
    """Check that Add event lists the types, disables housing, and opens the new event."""

    async def visit(user: User, shell: Shell) -> None:
        user.find(marker="add-event").click()
        await user.should_see("Add a life event")
        await user.should_see("New job")
        await user.should_see("Replaces one person's job from its start month.")
        await user.should_see("Child")
        await user.should_see("Birth, parental leave, childcare, income caps, and child savings.")
        await user.should_see("New home")
        await user.should_see("Spending change")
        housing = next(iter(user.find(marker="add:new_home").elements))
        assert "disabled" in housing.props
        await user.should_see("This timeline already has a New home.")
        user.find(marker="add:job").click()
        await user.should_see("Replaces Partner's current job from Jan 2030.")
        user.find(marker="close-editor").click()
        user.find(marker="add-event").click()
        user.find(marker="add:child").click()
        await user.should_see("New child")
        user.find(marker="close-editor")
        assert shell.state.config.household.scenarios[0].events[-1].id == "child_2"
        assert shell.state.edited
        user.find(marker="editor-reset-all").click()
        assert shell.state.config == CONFIG

    _visit(visit)


def test_empty_timeline_offers_add_event() -> None:
    """Check that an empty timeline can be filled from the app."""

    async def visit(user: User, shell: Shell) -> None:
        await user.should_see("Add one to describe a change.")
        user.find(marker="add-event").click()
        user.find(marker="add:job").click()
        await user.should_see("New job")

    _visit(visit, _empty())


def test_delete_warns_about_links() -> None:
    """Check that deleting a linked event warns and that shared events stay read-only."""

    async def visit(user: User, shell: Shell) -> None:
        user.find(marker="event:child_1").click()
        await user.should_not_see("Delete event")
        with user:
            shell.select(None)
        user.find(marker="setup-tab:events").click()
        user.find(marker="event:child_1").click()
        user.find(marker="remove-event").click()
        await user.should_see("linked to this event")
        user.find(marker="confirm-remove-event").click()
        assert all(e.id != "child_1" for e in shell.state.config.household.shared_events)
        assert check(shell.state.config, [FIRST])

    _visit(visit, _linked())


def test_parental_leave_entries() -> None:
    """Check adding and removing parental leave entries."""

    def leaves(shell: Shell) -> tuple:
        child = next(e for e in shell.state.config.household.shared_events if e.id == "child_1")
        return child.config.parental_leave

    async def visit(user: User, shell: Shell) -> None:
        with user:
            shell.select(None)
        user.find(marker="setup-tab:events").click()
        user.find(marker="event:child_1").click()
        user.find(marker="add-leave").click()
        assert [leave.member for leave in leaves(shell)] == ["primary", "partner"]
        await user.should_see("Everyone already has leave.")
        user.find(marker="remove-leave:0").click()
        assert [leave.member for leave in leaves(shell)] == ["partner"]
        user.find(marker="remove-leave:0").click()
        assert leaves(shell) == ()
        user.find(marker="add-leave").click()
        assert leaves(shell)[0].member == "primary"
        user.find(marker="remove-leave:0").click()
        user.find(marker="restore-leave").click()
        assert shell.state.config == CONFIG

    _visit(visit)


def test_blank_scenario_takes_events() -> None:
    """Check that a blank scenario can gain its own event."""
    scenarios, name = add_scenario(HOUSEHOLD.scenarios)
    household = replace(HOUSEHOLD, scenarios=scenarios)
    added = events.add_event(household, name, events.new_event(household, name, "job"))
    assert len(added.scenarios[-1].events) == 1
