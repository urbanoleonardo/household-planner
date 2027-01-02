"""Tests for the life-event editor."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import load_inputs, run_scenarios
from app.inputs.editor import describe, replace_event
from app.layout import Shell
from app.state import AppState
from household_planner.config import ConfigError, ConfigSet
from household_planner.events.base import Timing

CONFIG: ConfigSet = load_inputs()
FIRST = CONFIG.household.scenarios[0].name


def _visit(check: Callable[[User, AppState], Awaitable[None]], config: ConfigSet = CONFIG) -> None:
    """Open the app in a simulated browser and run a check."""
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
    events = (*household.shared_events, *household.scenarios[0].events)
    return next(event for event in events if event.id == event_id)


@pytest.mark.slow
def test_own_event_is_edited_reset_and_run() -> None:
    """Check editing a scenario's own event, resetting it, and running with it."""

    async def check(user: User, state: AppState) -> None:
        user.find(marker="event:primary_job").click()
        await user.should_see("Name and timing")
        for group in (
            "Job",
            "Annual bonus",
            "More details",
            "Share awards (RSUs)",
        ):
            await user.should_see(group)
        _set(user, "config.base_salary_gbp", "100000")
        _set(user, "name", "Better offer")
        event = _event(state, "primary_job")
        assert (event.name, event.config.base_salary_gbp) == ("Better offer", 100000.0)
        await user.should_see("1 edit")

        user.find(marker="reset:name").click()
        assert _event(state, "primary_job").name == "Offer A"

        user.find("Run simulation").click()
        await user.should_see("Side by side", retries=100)
        expected = tuple(run_scenarios(state.config, n_paths=5, fits=state.fits.used))
        assert state.results == expected

        user.find(marker="editor-reset-all").click()
        assert state.config == CONFIG

    _visit(check)


def test_end_month_and_until_the_end() -> None:
    """Check fixed ends, the last active month, and Until the end."""

    async def check(user: User, state: AppState) -> None:
        user.find(marker="Shared setup").click()
        user.find(marker="setup-tab:events").click()
        user.find(marker="event:child_1").click()
        _set(user, "mode:timing.end", "fixed")
        _set(user, "month:timing.end", "2032-10")
        assert _event(state, "child_1").timing.end == 33
        await user.should_see("Last active month: Sep 2032")

        user.find(marker="reset:timing.end").click()
        assert _event(state, "child_1").timing.end is None
        _set(user, "mode:timing.end", "open")
        assert _event(state, "child_1").timing.end is None

        user.find(marker="close-editor").click()
        await user.should_see("Shared life events")

    _visit(check)


def test_milestones_and_linked_timing() -> None:
    """Check that milestones are listed and linked timing is shown and kept."""

    async def check(user: User, state: AppState) -> None:
        user.find(marker="Shared setup").click()
        user.find(marker="setup-tab:events").click()
        user.find(marker="event:child_1").click()
        await user.should_see("Falls in Jan 2036")
        await user.should_see("Last active month: Dec 2035")
        await user.should_see("Yearly income cap")
        await user.should_see("Starts before the child is born.")
        _set(user, "config.income_caps.0.cap_gbp", "60000")
        (cap,) = _event(state, "child_1").config.income_caps
        assert cap.end == CONFIG.household.shared_events[0].config.income_caps[0].end
        await user.should_see("Childcare ends: Jan 2036")

    _visit(check)


def test_shared_event_is_read_only_in_a_scenario() -> None:
    """Check that a shared event opened from a scenario cannot be edited."""

    async def check(user: User, state: AppState) -> None:
        user.find(marker="event:child_1").click()
        await user.should_see("Its settings are read-only here.")
        assert not _find(user, "config.childcare_early_monthly_gbp").enabled
        await user.should_not_see(marker="editor-reset-all")

    _visit(check)


def test_hidden_settings_take_the_values_the_engine_requires() -> None:
    """Check that switching modes clears settings that no longer apply."""

    async def check(user: User, state: AppState) -> None:
        user.find(marker="event:primary_job").click()
        _set(user, "config.pay_rules", "flat_salary")
        job = _event(state, "primary_job").config
        assert job.rsu_total_usd == 0.0
        user.find(marker="reset:config.pay_rules").click()
        assert state.config == CONFIG

        user.find(marker="Shared setup").click()
        user.find(marker="setup-tab:events").click()
        user.find(marker="event:home").click()
        await user.should_see("Mortgage")
        await user.should_see("Moving costs")
        await user.should_see("Budget checks")
        _set(user, "config.mortgage_term_months", "240")
        assert _event(state, "home").config.mortgage_term_months == 240
        user.find(marker="reset:config.mortgage_term_months").click()
        assert state.config == CONFIG

    _visit(check)


def test_invalid_timing_stays_reachable() -> None:
    """Check that an event with invalid timing can still be opened and fixed."""
    child = next(e for e in CONFIG.household.shared_events if e.id == "child_1")
    broken = replace(child, timing=Timing(5, 3))
    config = replace(CONFIG, household=replace_event(CONFIG.household, None, broken))

    async def check(user: User, state: AppState) -> None:
        await user.should_see("First child, Ends: month 3 must be after the start month 5.")
        user.find(marker="Shared setup").click()
        user.find(marker="setup-tab:events").click()
        user.find(marker="event:child_1").click()
        await user.should_see("Fix the timing to see the milestones.")
        _set(user, "month:timing.end", "2031-01")
        await user.should_see("Starts: Jun 2030")

    _visit(check, config)


def test_describe_keeps_other_errors() -> None:
    """Check that errors without an event keep their message."""
    assert describe(ConfigError("Something failed."), ()) == "Something failed."


def test_event_after_the_end_can_be_edited() -> None:
    """Check that an event starting after the simulation can be opened and edited."""
    config = replace(CONFIG, household=replace(CONFIG.household, simulation_months=6))

    async def check(user: User, state: AppState) -> None:
        user.find(marker="Shared setup").click()
        user.find(marker="setup-tab:events").click()
        user.find(marker="event:child_1").click()
        await user.should_see("This event starts after the simulation ends in Jun 2030")
        _set(user, "month:timing.start", "2030-03")
        assert _event(state, "child_1").timing.start == 2
        await user.should_not_see("This event starts after the simulation ends")

    _visit(check, config)


def test_optional_job_fields_fill_and_clear_dependents() -> None:
    """Check that the event editor fills and clears job settings that follow an optional field."""

    async def check(user: User, state: AppState) -> None:
        user.find(marker="event:primary_job").click()
        await user.should_see("Share of salary")
        user.find(marker="clear:config.bonus_target_pct").click()
        cleared = _event(state, "primary_job").config
        assert cleared.bonus_target_pct is None
        assert cleared.bonus_std is None
        assert cleared.bonus_max_pct is None
        assert cleared.bonus_month_of_year is None

        _set(user, "config.bonus_target_pct", "5")
        await user.should_see(marker="config.bonus_max_pct")
        await user.should_not_see(marker="clear:config.bonus_max_pct")
        filled = _event(state, "primary_job").config
        assert filled.bonus_target_pct == 0.05
        assert filled.bonus_std == 0.0
        assert filled.bonus_max_pct == 0.05
        assert filled.bonus_month_of_year == 0
        user.find("Run simulation").click()
        await user.should_see("Side by side", retries=100)
        assert state.results

    _visit(check)
