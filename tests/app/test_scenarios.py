"""Tests for creating, renaming, duplicating, and deleting scenarios."""

import asyncio
from collections.abc import Awaitable, Callable

import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import load_inputs, run_scenarios
from app.edits import add_scenario, delete_scenario, rename_scenario, replace_at
from app.inputs import scenarios
from app.inputs.validation import check
from app.layout import Shell
from app.results.compare import REFERENCE_KEY
from app.state import AppState
from household_planner.events.base import TimingReference

CONFIG = load_inputs()
SCENARIOS = CONFIG.household.scenarios
FIRST, SECOND = SCENARIOS[0].name, SCENARIOS[1].name


def _visit(check_: Callable[[User, Shell], Awaitable[None]]) -> None:
    shells: list[Shell] = []
    state = AppState(CONFIG, "Example", n_paths=5)

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check_(user, shells[-1])

    asyncio.run(visit())


def test_scenario_edits() -> None:
    """Check adding, renaming, and deleting scenarios."""
    added, name = add_scenario(SCENARIOS)
    assert added[-1].name == name == "New scenario" and added[-1].events == ()
    copied, copy = add_scenario(added, FIRST)
    assert copied[1].name == copy == f"{FIRST} copy" and copied[1].events == SCENARIOS[0].events
    assert add_scenario(copied, FIRST)[1] == f"{FIRST} copy 2"
    assert rename_scenario(SCENARIOS, FIRST, " Plan ")[0].name == "Plan"
    with pytest.raises(ValueError, match="already named"):
        rename_scenario(SCENARIOS, FIRST, SECOND.upper())
    with pytest.raises(ValueError, match="Enter a scenario name"):
        rename_scenario(SCENARIOS, FIRST, " ")
    with pytest.raises(ValueError, match="At least one"):
        delete_scenario(SCENARIOS[:1], FIRST)


def test_new_and_duplicated_scenarios_are_edits() -> None:
    """Check that new scenarios count as edits and Reset all edits removes them."""

    async def visit(user: User, shell: Shell) -> None:
        user.find(marker="new-scenario").click()
        user.find(marker="blank-scenario").click()
        assert shell.state.selected == "New scenario" and shell.state.edited
        user.find(marker="duplicate-scenario").click()
        assert shell.state.selected == "New scenario copy"
        user.find(marker="reset-all").click()
        assert shell.state.config == CONFIG and shell.state.selected == FIRST

    _visit(visit)


def test_rename_carries_settings_and_marks_results_stale() -> None:
    """Check that a rename keeps color, exclusion, and reference."""

    async def visit(user: User, shell: Shell) -> None:
        state = shell.state
        state.results = state_results = tuple(run_scenarios(CONFIG, n_paths=5))
        state.ran_with = CONFIG
        state.display_settings[REFERENCE_KEY] = SECOND
        color = state.color(SECOND)
        shell.runner.excluded.add(SECOND)
        with user:
            scenarios.rename(shell, SECOND, "Renamed")
        assert state.color("Renamed") == color
        assert "Renamed" in shell.runner.excluded and SECOND not in shell.runner.excluded
        assert state.stale
        assert state.display_settings[REFERENCE_KEY] == SECOND
        state.results = tuple(
            replace_at(run, ("result", "name"), "Renamed") if run.name == SECOND else run
            for run in state_results
        )
        scenarios.carry_reference(shell)
        assert state.display_settings[REFERENCE_KEY] == "Renamed"

    _visit(visit)


def test_rename_rejects_a_taken_name() -> None:
    """Check that a taken name is flagged beside the field."""

    async def visit(user: User, shell: Shell) -> None:
        entry = next(iter(user.find(marker="scenario-name").elements))
        with user:
            entry.set_value(SECOND[:-1])
            assert shell.state.scenario_names[0] == SECOND[:-1]
            entry.set_value(SECOND)
        await user.should_see("Another scenario is already named")
        assert shell.state.config == CONFIG
        with user:
            entry.set_value("O")
            entry.set_value("")
        await user.should_see("Enter a scenario name.")
        assert shell.state.config == CONFIG

    _visit(visit)


def test_actions_use_the_kept_name_after_an_invalid_one() -> None:
    """Check that Duplicate and Delete act on the kept name after an invalid entry."""

    async def visit(user: User, shell: Shell) -> None:
        entry = next(iter(user.find(marker="scenario-name").elements))
        with user:
            entry.set_value(SECOND)
        user.find(marker="delete-scenario").click()
        await user.should_see(f"Delete {FIRST}?")
        assert entry.value == FIRST
        user.find("Cancel").click()
        with user:
            entry.set_value("")
        user.find(marker="duplicate-scenario").click()
        assert shell.state.selected == f"{FIRST} copy"

    _visit(visit)


def test_typed_name_is_kept_when_switching_scenarios() -> None:
    """Check that a typed name is applied when another scenario is selected."""

    async def visit(user: User, shell: Shell) -> None:
        entry = next(iter(user.find(marker="scenario-name").elements))
        with user:
            entry.set_value("Plan")
        user.find(marker=SECOND).click()
        assert shell.state.scenario_names[0] == "Plan" and shell.state.selected == SECOND

    _visit(visit)


def test_actions_after_typing_a_name_use_the_new_name() -> None:
    """Check that opening an event or copying a scenario works right after a rename."""

    async def visit(user: User, shell: Shell) -> None:
        entry = next(iter(user.find(marker="scenario-name").elements))
        with user:
            entry.set_value("Plan")
        user.find(marker="new-scenario").click()
        await user.should_see("Copy of Plan")
        user.find(marker="copy:Plan").click()
        assert shell.state.selected == "Plan copy"

        entry = next(iter(user.find(marker="scenario-name").elements))
        with user:
            entry.set_value("Other")
        user.find(marker="event:primary_job").click()
        await user.should_see("Back to timeline")
        assert shell.state.selected == "Other"

    _visit(visit)


def test_delete_asks_and_marks_results_stale() -> None:
    """Check deleting a scenario after confirmation."""

    async def visit(user: User, shell: Shell) -> None:
        state = shell.state
        state.results = tuple(run_scenarios(CONFIG, n_paths=5))
        state.ran_with = CONFIG
        user.find(marker="delete-scenario").click()
        user.find(marker="confirm-delete").click()
        assert FIRST not in state.scenario_names and state.selected == SECOND
        await user.should_see("Results are out of date.")

    _visit(visit)


def test_horizon_message_reads_well() -> None:
    """Check the wording for a start outside the simulation."""
    start = TimingReference("partner_job", "start", -1)
    broken = replace_at(CONFIG, ("household", "shared_events", 2, "timing", "start"), start)
    (problem,) = check(broken, (FIRST,), CONFIG)
    assert problem.message.endswith("is outside the simulation.")
