"""Tests for adding and editing Spending change events."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import load_inputs
from app.inputs import events
from app.inputs.timeline import summary, timeline_rows
from app.inputs.validation import check
from app.layout import Shell
from app.models import links
from app.state import AppState
from app.storage import Store
from household_planner.config import ConfigSet, GrowthSetting
from household_planner.events.base import EventConfig, Timing
from household_planner.events.spending_change import SpendingChangeConfig

CONFIG: ConfigSet = load_inputs()
HOUSEHOLD = CONFIG.household
FIRST = HOUSEHOLD.scenarios[0].name


def _visit(check: Callable[[User, AppState], Awaitable[None]], config: ConfigSet = CONFIG) -> None:
    state = AppState(config, "Example", n_paths=5)

    async def visit() -> None:
        async with user_simulation(lambda: Shell(state)) as user:
            await user.open("/")
            await check(user, state)

    asyncio.run(visit())


def _find(user: User, marker: str) -> Any:
    return next(iter(user.find(marker=marker).elements))


def _set(user: User, marker: str, value: Any) -> None:
    widget = _find(user, marker)
    with user:
        widget.set_value(value)


def _event(state: AppState, event_id: str) -> Any:
    household = state.config.household
    events_ = (
        *household.shared_events,
        *(event for s in household.scenarios for event in s.events),
    )
    return next(event for event in events_ if event.id == event_id)


def _added(state: AppState) -> Any:
    return next(
        event
        for event in state.config.household.scenarios[0].events
        if event.type == "spending_change"
    )


def test_add_event_offers_spending_change_without_an_example() -> None:
    """Check that Spending change can be added when no config uses it yet."""
    assert events.unavailable(HOUSEHOLD, FIRST, "spending_change") is None
    created = events.new_event(HOUSEHOLD, FIRST, "spending_change")
    assert created.config.action == "add"
    assert created.config.amount_basis == "today"
    assert created.timing.end is None
    assert created.config.item_name == "New spending item"
    assert created.config.item == "new_spending_item"

    async def visit(user: User, state: AppState) -> None:
        user.find(marker="add-event").click()
        await user.should_see("Spending change")
        await user.should_see("Adds, changes, or stops a spending item from a later month.")
        choice = _find(user, "add:spending_change")
        assert "disabled" not in choice.props
        user.find(marker="add:spending_change").click()
        await user.should_see("What changes")
        await user.should_see("New item name")
        await user.should_see(marker="today:config.monthly_gbp")
        await user.should_see("More details")
        added = _added(state)
        assert added.config.amount_basis == "today"
        assert added.config.item == "new_spending_item"
        await user.should_not_see(marker="config.item")

    _visit(visit)


def test_form_shows_only_the_fields_that_apply() -> None:
    """Check add, change, and stop show their own fields and keep unused keys empty."""

    async def visit(user: User, state: AppState) -> None:
        user.find(marker="add-event").click()
        user.find(marker="add:spending_change").click()
        await user.should_see("New item name")
        await user.should_not_see("Spending item")
        _set(user, "config.action", "change")
        await user.should_see("Spending item")
        await user.should_not_see("New item name")
        changed = _added(state)
        assert changed.config.action == "change"
        assert changed.config.item_name is None
        assert changed.config.item in {"holiday", "laptop", "gifts"}
        assert changed.config.growth is not None
        _set(user, "config.action", "stop")
        stopped = _added(state)
        assert stopped.config.action == "stop"
        assert stopped.config.monthly_gbp is None
        assert stopped.config.growth is None
        assert stopped.config.amount_basis is None
        await user.should_not_see("Monthly amount")
        _set(user, "config.action", "add")
        restored = _added(state)
        assert restored.config.amount_basis == "today"
        assert restored.config.monthly_gbp is not None
        assert restored.config.growth == GrowthSetting("linked", 0.0)

    _visit(visit)


def test_item_list_includes_earlier_adds_and_shows_status() -> None:
    """Check later changes can choose an added item and see its amount or stop."""
    added = EventConfig(
        "car_costs",
        "spending_change",
        "Car costs",
        Timing(12, None),
        SpendingChangeConfig(
            "add", "car", "Car", 200.0, GrowthSetting("linked", 0.0), None, "today"
        ),
    )
    later = EventConfig(
        "car_later",
        "spending_change",
        "Car later",
        Timing(24, None),
        SpendingChangeConfig(
            "change", "car", None, 200.0, GrowthSetting("linked", 0.0), None, "today"
        ),
    )
    first = HOUSEHOLD.scenarios[0]
    household = replace(
        HOUSEHOLD,
        scenarios=(replace(first, events=(*first.events, added, later)), *HOUSEHOLD.scenarios[1:]),
    )
    items = events.items_before(household, FIRST, later)
    car = next(item for item in items if item.id == "car")
    assert car.name == "Car"
    assert car.monthly_gbp == 200.0
    holiday = next(item for item in items if item.id == "holiday")
    assert holiday.stopped

    config = replace(CONFIG, household=household)

    async def visit(user: User, state: AppState) -> None:
        user.find(marker="event:car_later").click()
        await user.should_see("Car is currently £200 a month.")
        _set(user, "config.item", "holiday")
        await user.should_see("Holiday has already stopped.")
        changed = _event(state, "car_later")
        assert changed.config.item == "holiday"
        assert changed.config.item_end is None

    _visit(visit, config)


def test_choosing_an_item_fills_growth_and_end() -> None:
    """Check that choosing Gifts fills its growth and end as they stand."""
    change = events.new_event(HOUSEHOLD, FIRST, "spending_change")
    change = events.apply_action(HOUSEHOLD, FIRST, change, "change")
    gifts = next(item for item in HOUSEHOLD.household.spending.items if item.id == "gifts")
    filled = events.apply_action(
        HOUSEHOLD, FIRST, replace(change, config=replace(change.config, item="gifts")), "change"
    )
    # apply_action keeps current growth unless the item changes through the form.
    chosen = events.fill_from_item(
        filled.config,
        next(item for item in events.items_before(HOUSEHOLD, FIRST, filled) if item.id == "gifts"),
    )
    assert chosen.growth == gifts.growth
    assert chosen.item_end == gifts.end


def test_timeline_summarizes_the_change() -> None:
    """Check the timeline one-line summary of add, change, and stop."""
    added = EventConfig(
        "car_costs",
        "spending_change",
        "Car costs",
        Timing(12, None),
        SpendingChangeConfig(
            "add", "car", "Car", 200.0, GrowthSetting("fixed", 0.0), None, "today"
        ),
    )
    first = HOUSEHOLD.scenarios[0]
    household = replace(
        HOUSEHOLD,
        scenarios=(replace(first, events=(*first.events, added)), *HOUSEHOLD.scenarios[1:]),
    )
    row = next(
        item.event for item in timeline_rows(household, FIRST) if item.event.id == "car_costs"
    )
    assert summary(row, {}, items={"car": "Car"}) == "Adds Car · £200 a month"
    stopped = replace(row, config=SpendingChangeConfig("stop", "gifts"))
    assert summary(stopped, {}, items={"gifts": "Gifts"}) == "Stops Gifts"


def test_problems_are_shown_on_the_field() -> None:
    """Check an unknown item and an early end are flagged on the field to fix."""
    bad = EventConfig(
        "bad_change",
        "spending_change",
        "Bad change",
        Timing(24, None),
        SpendingChangeConfig(
            "change", "missing", None, 100.0, GrowthSetting("fixed", 0.0), 36, "today"
        ),
    )
    first = HOUSEHOLD.scenarios[0]
    household = replace(
        HOUSEHOLD,
        scenarios=(replace(first, events=(*first.events, bad)), *HOUSEHOLD.scenarios[1:]),
    )
    problems = check(replace(CONFIG, household=household), [FIRST])
    messages = {
        problem.path: problem.message for problem in problems if problem.event_id == "bad_change"
    }
    assert messages.get(("config", "item")) == "Choose a spending item."
    early = replace(bad, config=replace(bad.config, item="gifts", item_end=12))
    household = replace(
        HOUSEHOLD,
        scenarios=(replace(first, events=(*first.events, early)), *HOUSEHOLD.scenarios[1:]),
    )
    problems = check(replace(CONFIG, household=household), [FIRST])
    messages = {
        problem.path: problem.message for problem in problems if problem.event_id == "bad_change"
    }
    assert messages.get(("config", "item_end")) == "Must be after the start month."


@pytest.mark.slow
def test_edits_save_and_links_include_spending_change(tmp_path: Path) -> None:
    """Check edits mark results out of date, survive a saved set, and follow CPI."""
    store = Store(tmp_path / "saved")

    async def visit(user: User, state: AppState) -> None:
        user.find("Run simulation").click()
        await user.should_see("Side by side", retries=100)
        for _ in range(500):
            if not state.running:
                break
            await asyncio.sleep(0.02)
        user.find(marker="add-event").click()
        user.find(marker="add:spending_change").click()
        _set(user, "config.item_name", "Car")
        _set(user, "config.monthly_gbp", "220")
        added = _added(state)
        assert added.config.item_name == "Car"
        assert added.config.item == "car"
        assert added.config.monthly_gbp == 220.0
        await user.should_see("edit")
        user.find(marker="reset:config.monthly_gbp").click()
        assert _added(state).config.monthly_gbp == 200.0
        _set(user, "config.monthly_gbp", "220")
        user.find(marker="close-editor").click()
        await user.should_see("Adds Car · £220 a month")
        await user.should_see("Results are out of date")
        store.save("Plan", state.config, {})
        loaded, _settings = store.load("Plan")
        saved = next(
            event
            for event in loaded.household.scenarios[0].events
            if event.type == "spending_change"
        )
        assert saved.config.monthly_gbp == 220.0
        users = links.users_of(state.config, "cpi")
        assert any("Monthly amount" in user.label for user in users)

    _visit(visit)


def test_second_add_starts_as_a_new_item() -> None:
    """Check a later Spending change starts as an add, even after a stop or change."""
    first = events.new_event(HOUSEHOLD, FIRST, "spending_change")
    stopped = events.apply_action(HOUSEHOLD, FIRST, first, "stop")
    household = events.add_event(HOUSEHOLD, FIRST, stopped)
    second = events.new_event(household, FIRST, "spending_change")
    assert second.config.action == "add"
    assert second.config.item_name == "New spending item"
    assert second.config.item != stopped.config.item
    changed = events.apply_action(HOUSEHOLD, FIRST, first, "change")
    household = events.add_event(HOUSEHOLD, FIRST, changed)
    again = events.new_event(household, FIRST, "spending_change")
    assert again.config.action == "add"
    other = HOUSEHOLD.scenarios[1].name
    copied = events.add_event(HOUSEHOLD, FIRST, stopped)
    from_other = events.new_event(copied, other, "spending_change")
    assert from_other.config.action == "add"


def test_restart_keeps_the_change_end() -> None:
    """Check a later change fills the end set when a stopped item was restarted."""
    restart = EventConfig(
        "holiday_back",
        "spending_change",
        "Holiday back",
        Timing(12, None),
        SpendingChangeConfig(
            "change", "holiday", None, 150.0, GrowthSetting("fixed", 0.0), 24, "today"
        ),
    )
    later = EventConfig(
        "holiday_later",
        "spending_change",
        "Holiday later",
        Timing(18, None),
        SpendingChangeConfig(
            "change", "holiday", None, 150.0, GrowthSetting("fixed", 0.0), None, "today"
        ),
    )
    first = HOUSEHOLD.scenarios[0]
    household = replace(
        HOUSEHOLD,
        scenarios=(
            replace(first, events=(*first.events, restart, later)),
            *HOUSEHOLD.scenarios[1:],
        ),
    )
    holiday = next(
        item for item in events.items_before(household, FIRST, later) if item.id == "holiday"
    )
    assert holiday.stopped is False
    assert holiday.end == 24
    filled = events.fill_from_item(later.config, holiday)
    assert filled.item_end == 24


def test_timeline_names_stay_on_the_current_scenario() -> None:
    """Check a change summary uses this scenario's added item name."""
    car = EventConfig(
        "car_costs",
        "spending_change",
        "Car costs",
        Timing(12, None),
        SpendingChangeConfig(
            "add", "car", "Car", 200.0, GrowthSetting("fixed", 0.0), None, "today"
        ),
    )
    change = EventConfig(
        "car_change",
        "spending_change",
        "Car change",
        Timing(24, None),
        SpendingChangeConfig(
            "change", "car", None, 200.0, GrowthSetting("fixed", 0.0), None, "today"
        ),
    )
    bike = EventConfig(
        "bike_costs",
        "spending_change",
        "Bike costs",
        Timing(12, None),
        SpendingChangeConfig(
            "add", "car", "Bike", 200.0, GrowthSetting("fixed", 0.0), None, "today"
        ),
    )
    first, second, *rest = HOUSEHOLD.scenarios
    household = replace(
        HOUSEHOLD,
        scenarios=(
            replace(first, events=(*first.events, car, change)),
            replace(second, events=(*second.events, bike)),
            *rest,
        ),
    )

    async def visit(user: User, state: AppState) -> None:
        await user.should_see("Changes Car · £200 a month")
        await user.should_not_see("Changes Bike")

    _visit(visit, replace(CONFIG, household=household))


def test_linked_growth_keeps_its_driver() -> None:
    """Check switching Fixed then Linked stores CPI and shows Follows."""

    async def visit(user: User, state: AppState) -> None:
        user.find(marker="add-event").click()
        user.find(marker="add:spending_change").click()
        user.find(marker="fixed:config.growth.mode").click()
        user.find(marker="linked:config.growth.mode").click()
        growth = _added(state).config.growth
        assert growth is not None
        assert growth.mode == "linked"
        assert growth.driver == "cpi"
        await user.should_see("Follows")
        user.find(marker="editor-reset-all").click()
        user.find(marker="add-event").click()
        user.find(marker="add:spending_change").click()
        user.find(marker="fixed:config.growth.mode").click()
        user.find(marker="linked:config.growth.mode").click()
        restored = _added(state).config.growth
        assert restored is not None and restored.driver == "cpi"
        await user.should_see("Follows")

    _visit(visit)


def test_reopened_stop_can_switch_to_add() -> None:
    """Check reopening a stop and choosing Add restores editable add fields."""

    async def visit(user: User, state: AppState) -> None:
        user.find(marker="add-event").click()
        user.find(marker="add:spending_change").click()
        _set(user, "config.action", "stop")
        user.find(marker="close-editor").click()
        user.find(marker="event:spending_change_1").click()
        _set(user, "config.action", "add")
        added = _added(state)
        assert added.config.item_name == "New spending item"
        assert added.config.monthly_gbp == 200.0
        name = _find(user, "config.item_name")
        assert name.value == "New spending item"
        amount = _find(user, "config.monthly_gbp")
        assert str(amount.value) in {"200", "200.0"}

    _visit(visit)


def test_change_without_items_hides_amount_fields() -> None:
    """Check Change with no spending items shows an empty choice and no amount fields."""
    household = replace(
        HOUSEHOLD,
        household=replace(
            HOUSEHOLD.household,
            spending=replace(HOUSEHOLD.household.spending, items=()),
        ),
    )

    async def visit(user: User, state: AppState) -> None:
        user.find(marker="add-event").click()
        user.find(marker="add:spending_change").click()
        _set(user, "config.action", "change")
        changed = _added(state)
        assert changed.config.item == ""
        await user.should_see("No spending item can be chosen yet.")
        await user.should_not_see("Monthly amount")
        await user.should_not_see("new_spending_item")

    _visit(visit, replace(CONFIG, household=household))
