"""Tests for the current home, spending items, and savings pots."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import load_inputs
from app.inputs.entries import ITEM_EMPTY, POT_EMPTY, POT_NOTE, item_summary, pot_summary
from app.inputs.household import FORMS
from app.inputs.mixes import REMORTGAGE_NOTE
from app.inputs.validation import check
from app.layout import Shell
from app.models import links
from app.state import AppState
from app.storage import Store
from household_planner.calendar import Calendar, CalendarMonth
from household_planner.config import ConfigSet, GrowthSetting

CONFIG: ConfigSet = load_inputs()
NAMES = tuple(s.name for s in CONFIG.household.scenarios)
CALENDAR = Calendar(CalendarMonth(2030, 1))


def _visit(check: Callable[[User, AppState], Awaitable[None]], config: ConfigSet = CONFIG) -> None:
    state = AppState(config, "Example", n_paths=5)
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            user.find(marker="Shared setup").click()
            state.shell = shells[-1]  # type: ignore[attr-defined]
            await check(user, state)

    asyncio.run(visit())


def _start_hint(state: AppState) -> Any:
    """Return the Starts hint of the first savings pot."""
    form = next(form for form in reversed(FORMS[state.shell]) if form.key == "household")  # type: ignore[attr-defined]
    return form._controls[("savings_pots", 0, "start")].hint


def _find(user: User, marker: str) -> Any:
    return next(iter(user.find(marker=marker).elements))


def _set(user: User, marker: str, value: Any) -> None:
    widget = _find(user, marker)
    with user:
        widget.set_value(value)


def _household(state: AppState) -> Any:
    return state.config.household.household


def test_home_shows_purchase_price_remortgage_and_paydown() -> None:
    """Check the current home labels, remortgage note, and paydown switch."""

    async def visit(user: User, state: AppState) -> None:
        await user.should_see("Home value today")
        await user.should_see("Remortgaging")
        await user.should_see(REMORTGAGE_NOTE)
        await user.should_see("Paydown")
        await user.should_see(marker="mortgage.purchase_price_gbp")
        await user.should_see(marker="mortgage.remortgage.fixed_until")
        await user.should_see(marker="mortgage.remortgage.ltv_pot_monthly_gbp")
        await user.should_see(marker="remortgage-on")
        await user.should_see(marker="paydown-on")
        _find(user, "remortgage-on").set_value(False)
        assert _household(state).mortgage.remortgage is None
        await user.should_not_see(marker="mortgage.remortgage.fixed_until")
        _find(user, "remortgage-on").set_value(True)
        assert _household(state).mortgage.remortgage is not None
        _find(user, "paydown-on").set_value(False)
        remortgage = _household(state).mortgage.remortgage
        assert remortgage is not None
        assert remortgage.ltv_pot_monthly_gbp == 0.0
        assert remortgage.target_ltv == 1.0
        await user.should_not_see(marker="mortgage.remortgage.ltv_pot_monthly_gbp")

    _visit(visit)


def test_spending_items_and_pots_can_be_added_and_removed() -> None:
    """Check collapsed summaries, add, remove, and the empty states."""
    holiday = CONFIG.household.household.spending.items[0]
    pot = CONFIG.household.household.savings_pots[0]

    async def visit(user: User, state: AppState) -> None:
        await user.should_see("Spending items")
        await user.should_see(item_summary(holiday, CALENDAR))
        await user.should_see(pot_summary(pot))
        await user.should_see(POT_NOTE)
        await user.should_see(marker="item:holiday")
        await user.should_see(marker="fixed:spending.items.0.growth.mode")
        await user.should_see(marker="pot:savings_pot")
        user.find(marker="add-item").click()
        items = _household(state).spending.items
        assert items[-1].name == "New spending item"
        assert items[-1].monthly_gbp == holiday.monthly_gbp
        await user.should_see("New")
        user.find(marker="add-pot").click()
        pots = _household(state).savings_pots
        assert pots[-1].name == "New savings pot"
        user.find(marker="remove-item:holiday").click()
        user.find(marker="confirm-remove-item:holiday").click()
        assert all(item.id != "holiday" for item in _household(state).spending.items)
        user.find(marker="remove-pot:savings_pot").click()
        user.find(marker="confirm-remove-pot:savings_pot").click()
        assert _household(state).savings_pots[0].id != "savings_pot" or not any(
            pot.id == "savings_pot" for pot in _household(state).savings_pots
        )

    _visit(visit)


def test_empty_items_and_pots_copy_the_synthetic_example() -> None:
    """Check the empty states and that a new entry copies the example."""
    household = CONFIG.household.household
    empty = replace(
        CONFIG,
        household=replace(
            CONFIG.household,
            household=replace(
                household,
                spending=replace(household.spending, items=()),
                savings_pots=(),
            ),
        ),
    )

    async def visit(user: User, state: AppState) -> None:
        await user.should_see(ITEM_EMPTY)
        await user.should_see(POT_EMPTY)
        user.find(marker="add-item").click()
        item = _household(state).spending.items[0]
        assert item.name == "New spending item"
        assert item.monthly_gbp == CONFIG.household.household.spending.items[0].monthly_gbp
        user.find(marker="add-pot").click()
        added = _household(state).savings_pots[0]
        assert added.name == "New savings pot"
        assert added.target_gbp == CONFIG.household.household.savings_pots[0].target_gbp

    _visit(visit, empty)


def test_item_and_pot_problems_name_the_entry() -> None:
    """Check that a spending item or savings pot problem names the entry and field."""
    household = CONFIG.household.household
    items = household.spending.items
    broken_item = replace(
        CONFIG,
        household=replace(
            CONFIG.household,
            household=replace(
                household,
                spending=replace(
                    household.spending,
                    items=(replace(items[0], monthly_gbp=-1.0), *items[1:]),
                ),
            ),
        ),
    )
    (problem,) = check(broken_item, NAMES, CONFIG)
    assert "Holiday" in problem.where and "Monthly amount" in problem.where
    assert problem.path == ("spending", "items", 0, "monthly_gbp")

    pots = household.savings_pots
    broken_pot = replace(
        CONFIG,
        household=replace(
            CONFIG.household,
            household=replace(household, savings_pots=(replace(pots[0], monthly_gbp=-5.0),)),
        ),
    )
    (problem,) = check(broken_pot, NAMES, CONFIG)
    assert "Savings pot" in problem.where and "Monthly amount" in problem.where
    assert problem.path == ("savings_pots", 0, "monthly_gbp")

    async def visit(user: User, state: AppState) -> None:
        user.find("Run simulation").click()
        await user.should_see("Holiday › Monthly amount")
        user.find(marker="problem:0").click()
        await user.should_see(marker="spending.items.0.monthly_gbp")

    _visit(visit, broken_item)


@pytest.mark.slow
def test_item_edits_reset_stale_and_saved_sets(tmp_path: Any) -> None:
    """Check item edits highlight, reset, mark results out of date, and save."""
    state = AppState(CONFIG, "Example", n_paths=5)

    async def visit(user: User, _: AppState) -> None:
        user.find("Run simulation").click()
        await user.should_see("Side by side", retries=100)
        for _ in range(500):
            if not state.running:
                break
            await asyncio.sleep(0.02)
        _set(user, "spending.items.0.monthly_gbp", "175")
        await user.should_see("Results are out of date.")
        assert _household(state).spending.items[0].monthly_gbp == 175.0
        user.find(marker="reset:spending.items.0.monthly_gbp").click()
        assert _household(state).spending.items[0].monthly_gbp == 252.63
        _set(user, "spending.items.0.monthly_gbp", "175")
        store = Store(tmp_path)
        store.save("Items", state.config, {})
        assert store.load("Items")[0].household.household.spending.items[0].monthly_gbp == 175.0

    async def run() -> None:
        async with user_simulation(lambda: Shell(state)) as user:
            await user.open("/")
            user.find(marker="Shared setup").click()
            await visit(user, state)

    asyncio.run(run())


def test_loaded_start_creates_the_hint_before_clear() -> None:
    """Check a pot loaded with Starts set can show From the start after Clear."""
    household = CONFIG.household.household
    pot = replace(household.savings_pots[0], start=2)
    config = replace(
        CONFIG,
        household=replace(CONFIG.household, household=replace(household, savings_pots=(pot,))),
    )

    async def visit(user: User, state: AppState) -> None:
        hint = _start_hint(state)
        assert hint.text != "From the start"
        assert not hint.visible
        user.find(marker="clear:savings_pots.0.start").click()
        assert _household(state).savings_pots[0].start is None
        hint = _start_hint(state)
        assert hint.text == "From the start"
        assert hint.visible

    _visit(visit, config)


def test_links_and_range_note_include_spending_items() -> None:
    """Check How this is modeled and the results range note for a spending item."""
    household = CONFIG.household.household
    items = household.spending.items
    grown = replace(items[0], growth=GrowthSetting("linked", 0.0))
    config = replace(
        CONFIG,
        household=replace(
            CONFIG.household,
            household=replace(
                household, spending=replace(household.spending, items=(grown, *items[1:]))
            ),
        ),
    )
    users = links.users_of(config, "cpi")
    assert any(user.label.startswith("Holiday:") for user in users)

    async def visit(user: User, state: AppState) -> None:
        user.find("Run simulation").click()
        await user.should_see("Personal variation was off", retries=100)
        await user.should_see(marker="range-note")

    _visit(visit, config)


def test_pot_growth_follows_the_entry_after_add_and_remove() -> None:
    """Check pot growth can be turned on after the list changes."""
    pot = CONFIG.household.household.savings_pots[0]
    first = replace(pot, growth=GrowthSetting("fixed", 0.05))
    second = replace(pot, id="second_pot", name="Second pot", growth=None)
    household = replace(CONFIG.household.household, savings_pots=(first, second))
    two = replace(CONFIG, household=replace(CONFIG.household, household=household))

    async def added(user: User, state: AppState) -> None:
        user.find(marker="add-pot").click()
        pots = _household(state).savings_pots
        assert pots[-1].growth is None
        _set(user, f"savings_pots.{len(pots) - 1}.growth", True)
        grown = _household(state).savings_pots[-1]
        assert grown.growth is not None
        await user.should_see(marker=f"savings_pots.{len(pots) - 1}.growth.rate")

    _visit(added)

    async def removed(user: User, state: AppState) -> None:
        user.find(marker="remove-pot:savings_pot").click()
        user.find(marker="confirm-remove-pot:savings_pot").click()
        remaining = _household(state).savings_pots
        assert [item.id for item in remaining] == ["second_pot"]
        _set(user, "savings_pots.0.growth", True)
        grown = _household(state).savings_pots[0]
        assert grown.growth is not None
        assert grown.growth.rate != 0.05

    _visit(removed, two)


def test_summaries_hints_and_remortgage_edits_stay_current() -> None:
    """Check live summaries, month hints, and remortgage edits across the switch."""
    holiday = CONFIG.household.household.spending.items[0]

    async def visit(user: User, state: AppState) -> None:
        await user.should_see("Last active month: Jun 2030.")
        await user.should_see("From the start")
        _set(user, "savings_pots.0.start", "2030-03")
        assert _household(state).savings_pots[0].start == 2
        hint = _start_hint(state)
        assert hint.text != "From the start"
        assert not hint.visible
        user.find(marker="clear:savings_pots.0.start").click()
        assert _household(state).savings_pots[0].start is None
        hint = _start_hint(state)
        assert hint.text == "From the start"
        assert hint.visible
        _set(user, "spending.items.0.monthly_gbp", "175")
        await user.should_see(item_summary(replace(holiday, monthly_gbp=175.0), CALENDAR))
        _set(user, "spending.items.0.name", "Trips")
        await user.should_see("Trips")
        _set(user, "savings_pots.0.monthly_gbp", "650")
        await user.should_see("£650 a month up to £4,000")
        user.find(marker="clear:spending.items.0.end").click()
        await user.should_see("Until the end")
        _set(user, "mortgage.remortgage.interval_months", "48")
        _find(user, "remortgage-on").set_value(False)
        assert _household(state).mortgage.remortgage is None
        _find(user, "remortgage-on").set_value(True)
        remortgage = _household(state).mortgage.remortgage
        assert remortgage is not None
        assert remortgage.interval_months == 48
        _set(user, "savings_pots.0.growth", True)
        note = "Grows from the start of the simulation. The target balance stays as entered."
        await user.should_see(note)
        assert note + " The target balance stays as entered." not in " ".join(
            element.text or "" for element in user.find(note).elements if hasattr(element, "text")
        )

    _visit(visit)
