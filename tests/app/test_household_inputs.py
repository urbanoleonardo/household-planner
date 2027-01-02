"""Tests for editing household and market inputs."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import load_inputs, run_scenarios
from app.edits import edited_paths, reset_at
from app.inputs.fields import UNUSED_MARKET_FIELDS
from app.inputs.household import ESTATE_NOTE, FORMS, MARKET_NOTE, market_summary, setup_summaries
from app.layout import Shell
from app.state import AppState
from household_planner.calendar import Calendar, CalendarMonth
from household_planner.config import ConfigSet


@pytest.fixture(scope="module")
def config() -> ConfigSet:
    """Return the synthetic example inputs."""
    return load_inputs()


def _visit(state: AppState, check: Callable[[User, Shell], Awaitable[None]]) -> None:
    """Open Shared setup in a simulated browser and run a check."""
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            user.find(marker="Shared setup").click()
            await check(user, shells[-1])

    asyncio.run(visit())


def _find(user: User, marker: str) -> Any:
    """Return the element with a marker."""
    return next(iter(user.find(marker=marker).elements))


def _enter(user: User, marker: str, value: str) -> None:
    """Type a value into a field."""
    widget = _find(user, marker)
    with user:
        widget.set_value(value)


def test_edited_paths_and_reset(config: ConfigSet) -> None:
    """Check that edits are found and reset one at a time."""
    market = config.market
    changed = replace(market, cpi_std=0.02, cpi_path=(0.01, *market.cpi_path[1:]))

    assert edited_paths(market, changed) == {("cpi_std",), ("cpi_path", 0)}
    assert edited_paths(market, reset_at(market, changed, ("cpi_std",))) == {("cpi_path", 0)}


def test_shared_setup_shows_sections(config: ConfigSet) -> None:
    """Check the household sections, the start month, and the market section."""
    state = AppState(config, "Example", n_paths=5)

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("Starting setup")
        await user.should_see(marker="setup-tab:setup")
        await user.should_see(marker="setup-tab:events")
        for name in (
            "Country",
            "People and current jobs",
            "Current home and mortgage",
            "Monthly spending",
            "Emergency fund and savings pots",
            "Starting balances",
            "Estate charge",
            "Simulation period",
            "Market assumptions (advanced)",
        ):
            await user.should_see(name)
        await user.should_see("United Kingdom")
        await user.should_see("Home value today")
        await user.should_not_see("Purchase price")
        hint = _find(user, "hint:mortgage.purchase_price_gbp")
        assert "Home equity starts from this value" in hint.text
        await user.should_see("Spending items")
        await user.should_see("Savings pots")
        await user.should_not_see("Shared life events")
        await user.should_see(ESTATE_NOTE)
        await user.should_see("Include in spending")
        await user.should_see("Jan 2030 to Dec 2034")
        await user.should_not_see(marker="members.0.id")
        await user.should_see("£0.80 per US$")
        await user.should_not_see("in year 1")
        await user.should_see(MARKET_NOTE)

    _visit(state, check)


def test_estate_charge_summary_follows_the_household_switch(config: ConfigSet) -> None:
    """Check that the Estate charge summary is off until the household turns it on."""
    household = config.household.household
    calendar = Calendar(CalendarMonth(2030, 1))
    on = replace(
        household,
        estate_charge=replace(household.estate_charge, enabled=True),
    )

    assert setup_summaries(household, calendar)["Estate charge"] == "Off"
    assert setup_summaries(on, calendar)["Estate charge"] == "£150 a month"


def test_unused_market_inputs_are_hidden_and_kept(config: ConfigSet) -> None:
    """Check that replaced market inputs get no control and keep their loaded values."""
    longer = replace(config, market=replace(config.market, cpi_path=(0.02,) * 7))
    state = AppState(longer, "Example", n_paths=5)
    assert market_summary(longer.market) == "£0.80 per US$"

    async def check(user: User, shell: Shell) -> None:
        form = next(form for form in reversed(FORMS[shell]) if form.key == "market")
        assert not {path[0] for path in form._controls} & UNUSED_MARKET_FIELDS
        assert not {"Cash savings", "Investments"} & set(form._group_elements)
        assert state.config == longer and not state.edited
        _enter(user, "usd_to_gbp", "0.9")
        assert state.config.market == replace(longer.market, usd_to_gbp=0.9)
        await user.should_see("£0.90 per US$")

    _visit(state, check)


def test_edits_are_tracked_and_reset(config: ConfigSet) -> None:
    """Check the edit count, Reset, and Reset all edits."""
    state = AppState(config, "Example", n_paths=5)

    async def check(user: User, shell: Shell) -> None:
        assert "disabled" in _find(user, "reset-all").props
        _enter(user, "starting_balances.cash_gbp", "9000")
        assert "disabled" not in _find(user, "reset-all").props
        _enter(user, "spillover_tax_rate", "40")
        await user.should_see("1 edit")
        assert state.edited

        user.find(marker="reset:starting_balances.cash_gbp").click()
        assert state.config.household == config.household
        assert _find(user, "starting_balances.cash_gbp").value == "10400"

        user.find(marker="reset-all").click()
        assert state.config == config
        assert _find(user, "spillover_tax_rate").value == "42.00"

    _visit(state, check)


def test_edits_mark_results_stale_and_feed_the_next_run(config: ConfigSet) -> None:
    """Check that editing after a run marks results out of date and the next run uses it."""
    state = AppState(config, "Example", n_paths=5)

    async def check(user: User, shell: Shell) -> None:
        user.find("Run simulation").click()
        await user.should_see("Side by side", retries=100)
        for _ in range(500):
            if not state.running:
                break
            await asyncio.sleep(0.02)
        assert not state.stale

        _enter(user, "starting_balances.cash_gbp", "50000")
        await user.should_see("Results are out of date.")
        assert "hp-dim" in shell.results.classes

        _enter(user, "reference", state.scenario_names[1])
        assert state.stale and "hp-dim" in shell.results.classes
        await user.should_see("Run again")

        user.find("Run again").click()
        for _ in range(100):
            if not state.stale:
                break
            await asyncio.sleep(0.1)
        assert not state.stale
        assert "hp-dim" not in shell.results.classes
        expected = tuple(run_scenarios(state.config, n_paths=5, fits=state.fits.used))
        assert state.results == expected
        assert _find(user, "reference").value == state.scenario_names[1]

    _visit(state, check)


def test_shared_events_tab_and_new_badge(config: ConfigSet) -> None:
    """Check the Shared events tab, a problem link, and the New badge."""
    state = AppState(config, "Example", n_paths=5)

    async def check(user: User, shell: Shell) -> None:
        await user.should_not_see("Shared life events")
        user.find(marker="setup-tab:events").click()
        await user.should_see("Shared life events")
        user.find(marker="add-event").click()
        user.find(marker="add:job").click()
        await user.should_see("New job")
        user.find(marker="close-editor").click()
        await user.should_see("New")
        user.find(marker="setup-tab:setup").click()
        _enter(user, "starting_balances.cash_gbp", "abc")
        user.find("Run simulation").click()
        await user.should_see("Fix 1 problem before running:")
        user.find(marker="setup-tab:events").click()
        user.find(marker="problem:0").click()
        await user.should_see("Emergency cash")
        assert _find(user, "setup-tab:setup").props.get("aria-selected") == "true"

    _visit(state, check)
