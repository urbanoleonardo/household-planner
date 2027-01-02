"""Tests for income caps on Child and the New home form."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import load_inputs
from app.inputs import events
from app.inputs.editor import replace_event
from app.inputs.validation import check
from app.layout import Shell
from app.state import AppState
from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigSet,
    EventSchema,
    load_event_household,
)
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, Timing

CONFIG: ConfigSet = load_inputs()
FIRST = CONFIG.household.scenarios[0].name
NAMES = tuple(scenario.name for scenario in CONFIG.household.scenarios)


def _visit(check_: Callable[[User, AppState], Awaitable[None]], config: ConfigSet = CONFIG) -> None:
    """Open the app in a simulated browser and run a check."""
    state = AppState(config, "Example", n_paths=5)

    async def visit() -> None:
        async with user_simulation(lambda: Shell(state)) as user:
            await user.open("/")
            await check_(user, state)

    asyncio.run(visit())


def _find(user: User, marker: str) -> Any:
    return next(iter(user.find(marker=marker).elements))


def _set(user: User, marker: str, value: Any) -> None:
    widget = _find(user, marker)
    with user:
        widget.set_value(value)


def _shared(event_id: str) -> Any:
    return next(event for event in CONFIG.household.shared_events if event.id == event_id)


def _event(state: AppState, event_id: str) -> Any:
    household = state.config.household
    events = (*household.shared_events, *household.scenarios[0].events)
    return next(event for event in events if event.id == event_id)


def _open_child(user: User) -> None:
    user.find(marker="Shared setup").click()
    user.find(marker="setup-tab:events").click()
    user.find(marker="event:child_1").click()


def _open_home(user: User) -> None:
    user.find(marker="Shared setup").click()
    user.find(marker="setup-tab:events").click()
    user.find(marker="event:home").click()


def _with_child(child: Any) -> ConfigSet:
    return replace(CONFIG, household=replace_event(CONFIG.household, None, child))


def test_childcare_lists_income_caps() -> None:
    """Check that Childcare lists each cap's person, amount, start, and end."""

    async def visit(user: User, state: AppState) -> None:
        _open_child(user)
        await user.should_see("Childcare")
        await user.should_see("Income cap 1")
        await user.should_see("Yearly income cap")
        await user.should_see("Cap starts")
        await user.should_see("Cap stops")
        await user.should_see(marker="cap-note")
        await user.should_see("whichever job that person holds")
        await user.should_see("Starts before the child is born.")
        await user.should_see("Falls in Jan 2036")
        cap = _event(state, "child_1").config.income_caps[0]
        assert cap.member == "primary"
        _set(user, "config.income_caps.0.cap_gbp", "65000")
        assert _event(state, "child_1").config.income_caps[0].cap_gbp == 65000.0
        await user.should_see("1 edit")
        user.find(marker="reset:config.income_caps.0.cap_gbp").click()
        assert state.config == CONFIG

    _visit(visit)


def test_add_and_remove_income_caps() -> None:
    """Check that a new cap starts at birth, ends at childcare end, and can stay open."""

    async def visit(user: User, state: AppState) -> None:
        _open_child(user)
        user.find(marker="add-cap").click()
        caps = _event(state, "child_1").config.income_caps
        assert len(caps) == 2
        assert caps[1].member == "partner"
        assert caps[1].cap_gbp == caps[0].cap_gbp
        assert caps[1].start == 12
        assert caps[1].end == 72
        await user.should_see("Income cap 2")
        _set(user, "mode:config.income_caps.1.end", "open")
        assert _event(state, "child_1").config.income_caps[1].end is None
        user.find(marker="remove-cap:1").click()
        assert len(_event(state, "child_1").config.income_caps) == 1
        user.find(marker="remove-cap:0").click()
        assert _event(state, "child_1").config.income_caps == ()
        await user.should_see("No income cap.")
        user.find(marker="restore-caps").click()
        assert state.config == CONFIG

    _visit(visit)


def test_new_child_has_no_income_cap() -> None:
    """Check the empty income-cap state on a newly added Child."""

    async def visit(user: User, state: AppState) -> None:
        user.find(marker=FIRST).click()
        user.find(marker="add-event").click()
        user.find(marker="add:child").click()
        await user.should_see("No income cap.")
        user.find(marker="add-cap").click()
        child = state.config.household.scenarios[0].events[-1]
        assert child.config.income_caps[0].start == child.timing.start
        assert child.config.income_caps[0].end == (
            child.timing.start + child.config.childcare_end_age_months
        )

    _visit(visit)


def test_first_income_cap_defaults_to_the_support_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that a first cap starts at the country's limit when the example has no cap."""
    schema = EventSchema(EventConfig, Timing, REGISTRY.config_types())
    example = load_event_household(DEFAULT_CONFIG_FOLDER / "example_household.yaml", schema)
    monkeypatch.setattr(events, "_example", lambda: example)

    async def visit(user: User, state: AppState) -> None:
        _open_child(user)
        await user.should_see("No income cap.")
        user.find(marker="add-cap").click()
        (cap,) = _event(state, "child_1").config.income_caps
        assert cap.cap_gbp == 100_000.0

    _visit(visit, replace(CONFIG, household=example))


def test_default_cap_without_known_country_rules() -> None:
    """Check that an unknown country still gets a positive default cap."""
    assert events.default_cap("elsewhere") == events.DEFAULT_CAP > 0


def test_overlapping_caps_are_flagged() -> None:
    """Check that overlapping caps for one person are shown on the later start."""
    child = _shared("child_1")
    first = child.config.income_caps[0]
    broken = replace(
        child,
        config=replace(child.config, income_caps=(first, replace(first, cap_gbp=60000.0))),
    )
    problems = [p for p in check(_with_child(broken), NAMES) if p.event_id == "child_1"]
    match = next(p for p in problems if p.path == ("config", "income_caps", 1, "start"))
    assert match.message == "Overlaps income cap 1 for Primary earner."

    async def visit(user: User, state: AppState) -> None:
        _open_child(user)
        await user.should_see("Overlaps income cap 1 for Primary earner.")
        user.find("Run simulation").click()
        await user.should_see("First child › Income caps › Income caps 2 › Cap starts")

    _visit(visit, _with_child(broken))


def test_flat_salary_caps_name_the_job() -> None:
    """Check that a cap during a flat-salary current job names that job."""
    child = _shared("child_1")
    cap = replace(child.config.income_caps[0], member="partner")
    broken = replace(child, config=replace(child.config, income_caps=(cap,)))
    problems = [p for p in check(_with_child(broken), NAMES) if p.event_id == "child_1"]
    match = next(p for p in problems if p.path == ("config", "income_caps", 0, "member"))
    assert match.message == (
        "Partner's current job uses flat salary in these months, so an income cap cannot apply."
    )

    async def visit(user: User, state: AppState) -> None:
        _open_child(user)
        await user.should_see("Partner's current job uses flat salary")

    _visit(visit, _with_child(broken))


def test_shared_cap_is_checked_against_scenario_jobs() -> None:
    """Check that a shared cap is flagged against a scenario's flat-salary job."""
    first = CONFIG.household.scenarios[0]
    job = first.events[0]
    flat = replace(
        job,
        config=replace(job.config, pay_rules="flat_salary", rsu_total_usd=0.0),
    )
    household = replace(
        CONFIG.household,
        scenarios=(replace(first, events=(flat,)), *CONFIG.household.scenarios[1:]),
    )
    config = replace(CONFIG, household=household)
    problems = [p for p in check(config, NAMES) if p.event_id == "child_1"]
    match = next(p for p in problems if p.path == ("config", "income_caps", 0, "member"))
    assert "Offer A uses flat salary" in match.message
    assert match.scope is None


def test_new_home_reports_the_budget() -> None:
    """Check New home fields, the budget note, remortgaging link, and earlier checks."""

    async def visit(user: User, state: AppState) -> None:
        _open_home(user)
        await user.should_see("This event buys a new home in its start month.")
        await user.should_see("Highest monthly payment for the next home")
        await user.should_see("New mortgage term")
        await user.should_see("Moving fees")
        await user.should_see("Extra savings kept aside")
        await user.should_see("same remortgaging rules as the current home")
        await user.should_see("Budget checks")
        _set(user, "config.max_monthly_mortgage_gbp", "2400")
        _set(user, "config.move_fees_gbp", "7000")
        home = _event(state, "home").config
        assert (home.max_monthly_mortgage_gbp, home.move_fees_gbp) == (2400.0, 7000.0)
        user.find(marker="see-home").click()
        await user.should_see("Current home and mortgage")
        _open_home(user)
        user.find(marker="remove-check:1").click()
        assert _event(state, "home").config.earlier_checks == (72,)
        user.find(marker="remove-check:0").click()
        assert _event(state, "home").config.earlier_checks == ()
        await user.should_see("No earlier checks.")
        user.find(marker="add-check").click()
        checks = _event(state, "home").config.earlier_checks
        assert len(checks) == 1 and checks[0] < 108
        user.find(marker="editor-reset-all").click()
        assert state.config == CONFIG

    _visit(visit)


def test_earlier_checks_must_fall_before_the_move() -> None:
    """Check that a budget check on the move month is shown on that field."""
    home = _shared("home")
    broken = replace(home, config=replace(home.config, earlier_checks=(108, 84)))
    config = replace(CONFIG, household=replace_event(CONFIG.household, None, broken))
    problems = [p for p in check(config, NAMES) if p.event_id == "home"]
    match = next(p for p in problems if p.path == ("config", "earlier_checks", 0))
    assert match.message == "Must be before the move."

    async def visit(user: User, state: AppState) -> None:
        _open_home(user)
        await user.should_see("Must be before the move.")

    _visit(visit, config)


def test_cap_edit_marks_results_out_of_date() -> None:
    """Check that editing a cap after a run marks the results out of date."""

    async def visit(user: User, state: AppState) -> None:
        user.find("Run simulation").click()
        await user.should_see("Side by side", retries=100)
        for _ in range(500):
            if not state.running:
                break
            await asyncio.sleep(0.02)
        _open_child(user)
        _set(user, "config.income_caps.0.cap_gbp", "65000")
        await user.should_see("out of date")

    _visit(visit)


def test_reset_keeps_the_remaining_cap_after_removing_the_first() -> None:
    """Check that Reset on a shifted cap restores that cap, not the removed one."""

    async def visit(user: User, state: AppState) -> None:
        _open_child(user)
        user.find(marker="add-cap").click()
        user.find(marker="remove-cap:0").click()
        remaining = _event(state, "child_1").config.income_caps
        assert len(remaining) == 1 and remaining[0].member == "partner"
        _set(user, "config.income_caps.0.member", "primary")
        user.find(marker="reset:config.income_caps.0.member").click()
        kept = _event(state, "child_1").config.income_caps[0]
        assert kept.member == "partner"
        assert kept.start == 12

    _visit(visit)


def test_add_earlier_check_when_the_move_is_in_the_first_year() -> None:
    """Check that Add earlier check uses a month before a move in months 1 to 11."""

    async def visit(user: User, state: AppState) -> None:
        _open_home(user)
        _set(user, "month:timing.start", "2030-06")
        user.find(marker="remove-check:1").click()
        user.find(marker="remove-check:0").click()
        assert _event(state, "home").config.earlier_checks == ()
        user.find(marker="add-check").click()
        checks = _event(state, "home").config.earlier_checks
        assert checks == (4,)
        assert _event(state, "home").timing.start == 5

    _visit(visit)


def test_income_cap_end_can_stay_open() -> None:
    """Check that Until the end keeps a cap through the simulation."""

    async def visit(user: User, state: AppState) -> None:
        _open_child(user)
        user.find(marker="add-cap").click()
        _set(user, "mode:config.income_caps.1.end", "open")
        cap = _event(state, "child_1").config.income_caps[1]
        assert cap.end is None
        await user.should_see("Until the end")

    _visit(visit)
