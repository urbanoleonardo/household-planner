"""Tests for changing and leaving out shared events in one scenario."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import load_inputs, run_scenarios
from app.edits import replace_at
from app.inputs import events, shared
from app.inputs.editor import calendar_of
from app.inputs.validation import check
from app.layout import Shell
from app.state import AppState
from app.storage import Store
from household_planner.config import ConfigSet, EventHousehold, EventScenario, GrowthSetting
from household_planner.events.base import EventConfig, Timing, TimingReference
from household_planner.events.scenario import resolve_scenarios
from household_planner.events.spending_change import SpendingChangeConfig

EXAMPLE = load_inputs()
CHILD, _HOME = EXAMPLE.household.shared_events
HOME = replace(_HOME, timing=Timing(36, None), config=replace(_HOME.config, earlier_checks=()))
JOB = EXAMPLE.household.scenarios[0].events[0]
BUY = EventScenario("Buy", (JOB,), (), ())
HOUSEHOLD = replace(EXAMPLE.household, shared_events=(CHILD, HOME), scenarios=(BUY,))
CONFIG = replace(EXAMPLE, household=HOUSEHOLD)
CALENDAR = calendar_of(HOUSEHOLD)
LINK = TimingReference("child_1", "start", 0)
CAR = EventConfig(
    "car",
    "spending_change",
    "Car costs",
    Timing(LINK, None),
    SpendingChangeConfig("add", "car", "Car costs", 150.0, GrowthSetting("linked", 0.0)),
)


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


def _set(user: User, marker: str, value: str) -> None:
    with user:
        _find(user, marker).set_value(value)


def _with(household: EventHousehold, scenario: EventScenario) -> EventHousehold:
    return shared.with_scenario(household, scenario)


def test_buy_versus_stay_is_built_in_the_app() -> None:
    """Check that a stay scenario is made by duplicating and leaving out the new home."""

    async def steps(user: User, state: AppState) -> None:
        _click(user, "duplicate-scenario", "event:home", "leave-out")
        await user.should_see("Left out Home")
        assert state.config is not None
        buy, stay = resolve_scenarios(state.config.household)
        assert "home" in {e.id for e in buy.events}
        assert "home" not in {e.id for e in stay.events}
        assert check(state.config, state.scenario_names) == []
        assert len(tuple(run_scenarios(state.config, n_paths=5, fits=state.fits.used))) == 2
        _click(user, "restore:home")
        await user.should_not_see("Left out of this scenario")
        assert state.config.household.scenarios[1].remove_events == ()

    _visit(steps)


def test_change_and_revert_a_shared_event() -> None:
    """Check that a copy changes one scenario only and can return to the shared version."""

    async def steps(user: User, state: AppState) -> None:
        _click(user, "event:home", "change-here")
        await user.should_see("Edits apply to Buy only.")
        _click(user, "use-shared")
        assert state.config == CONFIG
        _click(user, "change-here")
        _set(user, "config.price_gbp", "400000")
        _click(user, "close-editor")
        await user.should_see("Changed here")
        await user.should_see("Price: £400,000 (shared £335,551)")
        assert state.config is not None and state.config.household.shared_events[1] == HOME
        _click(user, "differs:home", "leave-out")
        await user.should_see("This discards the changes made for this scenario.")
        user.find("Cancel").click()
        _click(user, "use-shared", "confirm-revert")
        assert state.config == CONFIG
        await user.should_see(marker="change-here")

    _visit(steps)


def test_edit_for_all_opens_the_shared_event() -> None:
    """Check that Edit for all opens the shared editor, which names exceptions."""
    stay = shared.leave_out(replace(BUY, name="Stay"), "home")
    config = replace(CONFIG, household=replace(HOUSEHOLD, scenarios=(BUY, stay)))

    async def steps(user: User, state: AppState) -> None:
        _click(user, "event:home", "edit-all")
        assert state.selected is None
        await user.should_see("Left out of Stay. Edits here don't apply there.")
        _set(user, "config.price_gbp", "300000")
        assert state.config is not None
        assert state.config.household.shared_events[1].config.price_gbp == 300000.0

    _visit(steps, config)


def test_changes_round_trip_through_saved_yaml() -> None:
    """Check that changed and left-out events survive saving and loading."""
    local = replace_at(CHILD, ("config", "income_caps"), ())
    scenario = shared.leave_out(shared.change_here(BUY, local), "home")
    config = replace(CONFIG, household=_with(HOUSEHOLD, scenario))
    store = Store()
    store.save("Changes", config, {})
    loaded, _ = store.load("Changes")
    assert loaded == config


def test_leaving_out_a_needed_event_explains_the_conflict() -> None:
    """Check that a dependent event blocks leaving out and can be opened."""
    config = replace(CONFIG, household=replace(HOUSEHOLD, shared_events=(CHILD, CAR, HOME)))

    async def steps(user: User, state: AppState) -> None:
        _click(user, "event:child_1", "leave-out")
        await user.should_see("Car costs depends on First child in this scenario.")
        await user.should_see(
            "Choose Change for this scenario in Car costs and change its timing or leave it out first."
        )
        assert state.config == config
        _click(user, "open-dependent", "leave-out", "event:child_1", "leave-out")
        assert "disabled" in _find(user, "restore:car").props
        await user.should_see("Restore First child first.")
        _click(user, "restore:child_1", "restore:car")
        assert state.config == config

    _visit(steps, config)


def test_conflicts_name_a_way_out() -> None:
    """Check the advice for own events, income caps, spending items, and current jobs."""
    assert shared.conflict(HOUSEHOLD, BUY, CHILD) is None
    own = replace(BUY, events=(replace(JOB, timing=Timing(LINK, None)),))
    found = shared.conflict(_with(HOUSEHOLD, own), own, CHILD)
    assert found is not None and found.advice == "Change its timing in Offer A or delete it first."

    capped = replace_at(
        CHILD, ("config", "income_caps", 0, "end"), TimingReference("home", "start", 0)
    )
    household = replace(HOUSEHOLD, shared_events=(capped, HOME))
    found = shared.conflict(household, BUY, HOME)
    assert found is not None and "income cap for Primary earner" in found.message
    assert "Change for this scenario" in found.advice
    mine = shared.change_here(BUY, capped)
    found = shared.conflict(_with(household, mine), mine, HOME)
    assert (
        found is not None
        and found.advice == "Change that cap's timing in First child or remove the cap first."
    )

    stop = replace(CAR, id="stop", name="Sell car", timing=Timing(40, None))
    stop = replace(stop, config=SpendingChangeConfig("stop", "car"))
    household = replace(HOUSEHOLD, shared_events=(CHILD, CAR, stop))
    found = shared.conflict(household, BUY, CAR)
    assert found is not None and found.opener == stop
    gone = replace(BUY, remove_events=("car", "stop"))
    assert shared.restore_blocker(_with(household, gone), gone, stop) == "Restore Car costs first."

    household = replace_at(HOUSEHOLD, ("household", "members", 1, "current_job", "end"), LINK)
    found = shared.conflict(household, BUY, CHILD)
    assert found is not None and "Partner's current job" in found.message
    assert "can't be left out here" in found.advice and found.opener is None


def test_restore_waits_for_a_second_home_to_go() -> None:
    """Check that a left-out home cannot be restored beside another."""
    household = _with(HOUSEHOLD, shared.leave_out(BUY, "home"))
    other = events.new_event(household, "Buy", "new_home")
    household = events.add_event(household, "Buy", other)
    reason = shared.restore_blocker(household, household.scenarios[0], HOME)
    assert reason is not None and reason.startswith(f"Delete {other.name} first.")


def test_changed_fields_are_distinct() -> None:
    """Check that nested settings name their entry and values read plainly."""
    leave = CHILD.config.parental_leave[0]
    both = replace_at(
        CHILD, ("config", "parental_leave"), (leave, replace(leave, member="partner"))
    )
    local = replace_at(both, ("config", "parental_leave", 0, "months"), 3)
    local = replace_at(local, ("config", "parental_leave", 1, "months"), 9)
    local = replace_at(local, ("timing", "end"), 24)
    lines = shared.changed_fields(both, local, CALENDAR)
    assert lines[0] == "Ends: Jan 2032 (shared until the end)"
    assert lines[1].startswith("Leave 1 › ") and lines[2].startswith("Leave 2 › ")
    moved = replace_at(CHILD, ("config", "parental_leave", 0, "member"), "partner")
    names = {"primary": "Primary earner", "partner": "Partner"}
    (line,) = shared.changed_fields(CHILD, moved, CALENDAR, names)
    assert line.endswith("Partner (shared Primary earner)")
    uncapped = replace_at(CHILD, ("config", "income_caps"), ())
    assert shared.changed_fields(CHILD, uncapped, CALENDAR) == ["Income caps: 0 (shared 1)"]


def test_blank_scenario_says_nothing_differs() -> None:
    """Check the empty summary and an empty timeline that keeps Restore."""
    blank = EventScenario("Buy", (), (), ())

    async def steps(user: User, state: AppState) -> None:
        await user.should_see("Nothing yet.")
        _click(user, "event:child_1", "leave-out", "event:home", "leave-out")
        await user.should_see("No life events yet.")
        _click(user, "restore:home")
        await user.should_see(marker="event:home")

    _visit(steps, replace(CONFIG, household=_with(HOUSEHOLD, blank)))


def test_engine_clashes_read_plainly() -> None:
    """Check that clashes found by the engine name the events and say what to do."""
    twin = replace(CHILD, id="child_2", name="New child")
    twin = replace_at(twin, ("config", "income_caps"), ())
    scenario = replace(shared.leave_out(BUY, "child_1"), events=(JOB, twin))
    reason = shared.restore_blocker(_with(HOUSEHOLD, scenario), scenario, CHILD)
    assert reason == (
        "Move or delete New child first. "
        "Its parental leave for Primary earner would overlap First child."
    )

    main = replace(JOB, id="main", name="Main job")
    household = replace(HOUSEHOLD, shared_events=(main,))
    scenario = shared.leave_out(BUY, "main")
    reason = shared.restore_blocker(_with(household, scenario), scenario, main)
    assert reason == (
        "Move or delete Offer A first. "
        "It starts a job for Primary earner in the same month as Main job."
    )

    flat = replace_at(JOB, ("config", "pay_rules"), "flat_salary")
    flat = replace_at(flat, ("config", "rsu_total_usd"), 0.0)
    flat = replace(flat, id="flat", name="Flat job")
    cover = replace(JOB, id="cover", name="Cover", timing=Timing(6, None))
    capped = replace_at(CHILD, ("config", "income_caps", 0, "start"), 12)
    scenario = replace(BUY, events=(flat,))
    household = replace(HOUSEHOLD, shared_events=(capped, cover), scenarios=(scenario,))
    found = shared.conflict(household, scenario, cover)
    assert found is not None and found.opener == capped
    assert (
        found.message
        == "The income cap for Primary earner can't apply while a job uses flat salary."
    )
    assert found.advice == "Change or leave out First child first."


def test_summary_names_spending_items() -> None:
    """Check that the hidden id of an added item is left out and other items show names."""
    renamed = replace_at(CAR, ("config", "item"), "gym_fees")
    renamed = replace_at(renamed, ("config", "item_name"), "Gym fees")
    assert shared.changed_fields(CAR, renamed, CALENDAR) == [
        "New item name: Gym fees (shared Car costs)"
    ]
    stop = replace(CAR, id="stop", config=SpendingChangeConfig("stop", "holiday"))
    moved = replace_at(stop, ("config", "item"), "car")
    household = replace(HOUSEHOLD, shared_events=(CHILD, CAR, stop))
    names = shared.item_names(household, "Buy")
    assert shared.changed_fields(stop, moved, CALENDAR, items=names) == [
        "Spending item: Car costs (shared Holiday)"
    ]


def test_revert_is_refused_when_it_would_break_the_scenario() -> None:
    """Check that Use shared version explains a clash and keeps the copy."""
    car = replace(CAR, timing=Timing(6, None))
    early = replace(car, timing=Timing(2, None))
    stop = EventConfig(
        "stop", "spending_change", "Sell car", Timing(4, None), SpendingChangeConfig("stop", "car")
    )
    scenario = replace(BUY, events=(JOB, early, stop))
    household = replace(HOUSEHOLD, shared_events=(CHILD, car), scenarios=(scenario,))
    config = replace(CONFIG, household=household)
    assert check(config, ["Buy"]) == []

    async def steps(user: User, state: AppState) -> None:
        _click(user, "event:car", "use-shared")
        await user.should_see("Sell car would start before Car costs is added.")
        await user.should_see("Move or delete Sell car first.")
        assert state.config == config
        _click(user, "open-dependent")
        await user.should_see(marker="remove-event")

    _visit(steps, config)
