"""Tests for checking inputs before a run."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import load_inputs
from app.edits import replace_at
from app.inputs import events
from app.inputs.editor import replace_event
from app.inputs.validation import EVENT, HOUSEHOLD, SCENARIO, check
from app.layout import Shell
from app.state import AppState
from household_planner.calendar import CalendarMonth, SimulationPeriod
from household_planner.config import CURRENT_MONTH, ConfigSet, GrowthSetting, Override
from household_planner.events.base import Timing, TimingReference
from household_planner.events.scenario import ResolvedScenario

CONFIG: ConfigSet = load_inputs()
NAMES = tuple(s.name for s in CONFIG.household.scenarios)


def _shared(event_id: str) -> Any:
    return next(e for e in CONFIG.household.shared_events if e.id == event_id)


def _with_event(event: Any, config: ConfigSet = CONFIG) -> ConfigSet:
    return replace(config, household=replace_event(config.household, None, event))


def _household(path: tuple[str, ...], value: Any) -> ConfigSet:
    return replace_at(CONFIG, ("household", "household", *path), value)


def _visit(check_: Callable[[User, Shell], Awaitable[None]], config: ConfigSet = CONFIG) -> None:
    shells: list[Shell] = []
    state = AppState(config, "Example", n_paths=5)

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check_(user, shells[-1])

    asyncio.run(visit())


def _set(user: User, marker: str, value: Any) -> None:
    widget = next(iter(user.find(marker=marker).elements))
    with user:
        widget.set_value(value)


def test_examples_have_no_problems() -> None:
    """Check that the example inputs pass."""
    assert check(CONFIG, NAMES) == []


def test_shared_event_problem_is_listed_once() -> None:
    """Check that a problem on a shared event appears once under Shared setup."""
    child = _shared("child_1")
    broken = replace(child, config=replace(child.config, savings_monthly_gbp=-1.0))

    (problem,) = check(_with_event(broken), NAMES)

    assert problem.summary == "Shared setup › First child › Child savings: Must be at least 0."


def test_engine_errors_are_readable() -> None:
    """Check that engine errors use calendar months and field labels."""
    broken = replace(_shared("child_1"), timing=Timing(5, 3))
    (problem,) = check(_with_event(broken), NAMES)
    assert problem.message == "Apr 2030 must be after the start Jun 2030."

    (problem,) = check(_household(("spending", "shock_max_gbp"), 10.0), NAMES, CONFIG)
    assert problem.area == HOUSEHOLD
    assert problem.message == "Must be at least Smallest one-off cost."

    first = CONFIG.household.scenarios[0]
    job = first.events[0]
    clash = replace(job, id="job_2", name="Second offer")
    config = replace(
        CONFIG,
        household=replace(
            CONFIG.household,
            scenarios=(
                replace(first, events=(*first.events, clash)),
                *CONFIG.household.scenarios[1:],
            ),
        ),
    )
    (problem,) = [p for p in check(config, NAMES) if p.event_id == "job_2"]
    assert problem.path == ("timing", "start")
    assert problem.message == "Primary earner already starts a job in this month."

    first = NAMES[0]
    added = events.add_event(
        CONFIG.household, first, events.new_event(CONFIG.household, first, "child")
    )
    problems = [
        p
        for p in check(replace(CONFIG, household=added), NAMES)
        if p.event_id == "child_2" and p.path == ("timing", "start")
    ]
    assert problems
    assert problems[0].message == "Overlaps First child's parental leave for Primary earner."


def _bad_override() -> ConfigSet:
    first = CONFIG.household.scenarios[0]
    first = replace(first, overrides=(Override("country", "fr"),))
    return replace(CONFIG, household=replace(CONFIG.household, scenarios=(first,)))


def test_unknown_country_is_a_problem() -> None:
    """Check that an unknown country is reported on the household or the scenario."""
    (problem,) = check(_household(("country",), "fr"), NAMES, CONFIG)
    assert problem.area == HOUSEHOLD
    assert problem.where == "Shared setup › Country"

    (problem,) = check(_bad_override(), NAMES)
    assert problem.area == SCENARIO
    assert problem.where == f"{NAMES[0]} › Household overrides"


def test_hidden_fields_do_not_block() -> None:
    """Check that a field that does not apply is ignored."""
    first = CONFIG.household.scenarios[0]
    job = first.events[0]
    hidden = replace(job, config=replace(job.config, growth=GrowthSetting("fixed", 0.02)))
    hidden = replace(hidden, config=replace(hidden.config, salary_growth_std=-1.0))
    household = replace_event(CONFIG.household, first.name, hidden)

    assert check(replace(CONFIG, household=household), NAMES) == []


def test_run_is_blocked_and_links_open_the_field() -> None:
    """Check that Run stops on a problem and its link opens the field."""
    child = _shared("child_1")
    broken = replace(child, config=replace(child.config, savings_monthly_gbp=-1.0))

    async def visit(user: User, shell: Shell) -> None:
        await user.should_see("Fix")
        user.find("Run simulation").click()
        await user.should_see("Fix 1 problem before running:")
        assert not shell.state.running and not shell.state.results

        user.find(marker="problem:0").click()
        await user.should_see("Back to timeline")
        assert shell.state.selected is None
        _set(user, "config.savings_monthly_gbp", "100")
        await user.should_not_see("Fix 1 problem before running:")

    _visit(visit, _with_event(broken))


def test_unreadable_entry_blocks_run() -> None:
    """Check that text that cannot be read blocks Run."""

    async def visit(user: User, shell: Shell) -> None:
        user.find(marker="Shared setup").click()
        _set(user, "starting_balances.cash_gbp", "abc")
        user.find("Run simulation").click()
        await user.should_see("Shared setup › Starting balances › Emergency cash: Enter a number.")
        _set(user, "starting_balances.cash_gbp", "100")
        await user.should_not_see("Fix 1 problem before running:")

    _visit(visit)


def test_engine_error_is_shown_beside_the_field() -> None:
    """Check that an engine error appears beside its field."""

    async def visit(user: User, shell: Shell) -> None:
        user.find(marker="Shared setup").click()
        _set(user, "spending.shock_max_gbp", "10")
        await user.should_see("Must be at least Smallest one-off cost.")

    _visit(visit)


def test_broken_link_is_shown_in_the_editor() -> None:
    """Check that the editor shows a problem its event causes in a linked event."""
    home = replace(_shared("home"), timing=Timing(TimingReference("child_1", "end", 0), None))

    async def visit(user: User, shell: Shell) -> None:
        user.find(marker="Shared setup").click()
        user.find(marker="setup-tab:events").click()
        user.find(marker="event:child_1").click()
        _set(user, "mode:timing.end", "open")
        await user.should_see("Shared setup › Home › Starts")
        assert shell.runner.validation.problems[0].area == EVENT

    _visit(visit, _with_event(home))


def test_setting_an_end_clears_its_unreadable_entry() -> None:
    """Check that Until the end and Reset clear an unreadable end month."""

    async def visit(user: User, shell: Shell) -> None:
        user.find(marker="Shared setup").click()
        user.find(marker="setup-tab:events").click()
        user.find(marker="event:child_1").click()
        _set(user, "mode:timing.end", "fixed")
        _set(user, "month:timing.end", "")
        user.find("Run simulation").click()
        await user.should_see("Fix 1 problem before running:")
        _set(user, "mode:timing.end", "open")
        await user.should_not_see("Fix 1 problem before running:")
        _set(user, "mode:timing.end", "fixed")
        _set(user, "month:timing.end", "")
        user.find("Run simulation").click()
        await user.should_see("Fix 1 problem before running:")
        _set(user, "mode:timing.end", "open")
        _set(user, "mode:timing.end", "fixed")
        assert not shell.runner.validation.collect(NAMES)

    _visit(visit)


def test_reset_all_clears_unreadable_entries() -> None:
    """Check that Reset all edits clears unreadable entries, even when they are the only change."""

    async def visit(user: User, shell: Shell) -> None:
        user.find(marker="Shared setup").click()
        _set(user, "starting_balances.cash_gbp", "abc")
        reset = next(iter(user.find(marker="reset-all").elements))
        assert "disabled" not in reset.props
        user.find("Run simulation").click()
        await user.should_see("Fix 1 problem before running:")
        user.find(marker="reset-all").click()
        await user.should_not_see("Fix 1 problem before running:")
        cash = next(iter(user.find(marker="starting_balances.cash_gbp").elements))
        assert cash.value == "10400"

    _visit(visit)


def test_link_without_a_field_targets_its_note() -> None:
    """Check that a scenario-level link goes to the note at the top of the timeline."""
    config = _bad_override()

    async def visit(user: User, shell: Shell) -> None:
        user.find(marker="Shared setup").click()
        user.find("Run simulation").click()
        await user.should_see(marker="problem:0")
        user.find(marker="problem:0").click()
        validation = shell.runner.validation
        (problem,) = validation.problems
        note = validation._placed[problem.location]
        assert note.props["tabindex"] == "-1"

    _visit(visit, config)


def _period(months: int, start: str = "2030-01") -> ConfigSet:
    household = replace(CONFIG.household, start_month=start, simulation_months=months)
    return replace(CONFIG, household=household)


def test_validation_uses_the_configured_period(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that validation covers the configured length and the given current month."""
    horizons: list[int] = []
    view = ResolvedScenario.view

    def record(scenario: ResolvedScenario, horizon: int) -> Any:
        horizons.append(horizon)
        return view(scenario, horizon)

    monkeypatch.setattr(ResolvedScenario, "view", record)
    assert check(_period(12), NAMES) == []
    assert horizons and set(horizons) == {12}

    horizons.clear()
    late = replace(_shared("child_1"), timing=Timing(5, 3))
    broken = replace_at(
        _with_event(late, _period(24)),
        ("household", "household", "spending", "shock_max_gbp"),
        10.0,
    )
    assert any(p.area == EVENT for p in check(broken, NAMES, CONFIG))
    assert horizons and set(horizons) == {24}

    child = replace(_shared("child_1"), timing=Timing(5, 3))
    rolling = _with_event(child, _period(12, CURRENT_MONTH))
    (problem,) = check(rolling, NAMES, current_month=CalendarMonth(2031, 1))
    assert "2031" in problem.message


def test_current_month_start_opens_runs_and_saves(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that a rolling start is resolved once per loaded set and saved as current."""
    from app import save_dialog
    from app.storage import Store

    config = _period(6, CURRENT_MONTH)
    config = replace(
        config, household=replace(config.household, scenarios=config.household.scenarios[:1])
    )
    state = AppState(config, "Example", n_paths=5, current_month=CalendarMonth(2031, 3))
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            shell = shells[-1]
            await user.should_see("Mar 2031 onwards")
            user.find(marker="Shared setup").click()
            assert next(iter(user.find(marker="current-month").elements)).value
            assert next(iter(user.find(marker="simulation_months").elements)).value == "2031-08"
            await user.should_see("6 months")
            with user:
                await shell.start_run()
            assert state.error is None
            assert state.results[0].period == SimulationPeriod(CalendarMonth(2031, 3), 6)
            shell.saver.store = Store(tmp_path)
            monkeypatch.setattr(save_dialog, "local_month", lambda: CalendarMonth(2031, 4))
            with user:
                shell.saver.open()
                shell.saver._save("Rolling", False)
                assert state.current_month == CalendarMonth(2031, 3)
                shell.saver.load("Rolling")
            saved = shell.saver.store.load("Rolling")[0].household
            assert (saved.start_month, saved.simulation_months) == (CURRENT_MONTH, 6)
            assert state.current_month == CalendarMonth(2031, 4)
            assert next(iter(user.find(marker="simulation_months").elements)).value == "2031-09"

    asyncio.run(visit())
