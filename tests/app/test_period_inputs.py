"""Tests for editing the simulation period."""

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

pytest.importorskip("nicegui")

from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import load_inputs, run_scenarios
from app.inputs import period
from app.layout import Shell
from app.state import AppState
from app.storage import Store, household_yaml
from household_planner.calendar import CalendarMonth, SimulationPeriod
from household_planner.config import CURRENT_MONTH

CONFIG = load_inputs()
NOW = CalendarMonth(2029, 5)
PERIOD = SimulationPeriod(CalendarMonth(2030, 1), 120)


def _visit(check: Callable[[User, Shell], Awaitable[None]]) -> None:
    shells: list[Shell] = []
    state = AppState(CONFIG, "Example", n_paths=5, current_month=NOW)

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            user.find(marker="Shared setup").click()
            await check(user, shells[-1])

    asyncio.run(visit())


def _find(user: User, marker: str) -> Any:
    return next(iter(user.find(marker=marker).elements))


def _set(user: User, marker: str, value: Any) -> None:
    widget = _find(user, marker)
    with user:
        widget.set_value(value)


def test_end_limits() -> None:
    """Check the accepted and rejected end months."""
    assert period.end_problem(PERIOD, CalendarMonth(2030, 1)) is None
    assert period.end_problem(PERIOD, CalendarMonth(2079, 12)) is None
    assert period.end_problem(PERIOD, CalendarMonth(2029, 12)) == "Choose Jan 2030 or later."
    assert "at most 600 months" in (period.end_problem(PERIOD, CalendarMonth(2080, 1)) or "")
    assert period.describe(PERIOD) == "Jan 2030 to Dec 2039 · 120 months"


def test_moving_the_start_moves_every_date() -> None:
    """Check that a new start keeps the length and moves the end and the other dates."""

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("120 months")
        await user.should_see("Event dates move with the start")
        before = _find(user, "rpi_reform_month_offset").value
        entry = _find(user, "start_month")
        _set(user, "start_month", "0002-01")
        _set(user, "start_month", "2031-01")
        assert _find(user, "start_month") is entry and not entry.is_deleted
        assert shell.state.period == SimulationPeriod(CalendarMonth(2031, 1), 120)
        assert _find(user, "simulation_months").value == "2040-12"
        after = _find(user, "rpi_reform_month_offset").value
        assert after == f"{int(before[:4]) + 1}{before[4:]}"
        user.find(marker="setup-tab:events").click()
        await user.should_see("Jan 2040 onwards")
        user.find(marker="setup-tab:setup").click()
        _set(user, "current-month", True)
        assert shell.state.config.household.start_month == CURRENT_MONTH
        assert shell.state.period == SimulationPeriod(NOW, 120)
        _set(user, "current-month", False)
        assert shell.state.config.household.start_month == "2029-05"

    _visit(check)


def test_invalid_end_blocks_run() -> None:
    """Check that an invalid end is flagged and stops a run."""

    async def check(user: User, shell: Shell) -> None:
        _set(user, "simulation_months", "2029-12")
        await user.should_see("Choose Jan 2030 or later.")
        assert shell.state.config == CONFIG
        with user:
            await shell.start_run()
        await user.should_see("Shared setup › Simulation period › End: Choose Jan 2030 or later.")
        assert not shell.state.results
        user.find(marker="problem:0").click()
        assert _find(user, "simulation_months").value == "2029-12"
        _set(user, "simulation_months", "2080-01")
        await user.should_see("at most 600 months")
        user.find(marker="reset:simulation_months").click()
        assert _find(user, "simulation_months").value == "2039-12"
        assert period.problems(shell) == {}

    _visit(check)


def test_period_edits_reset_and_mark_results_stale() -> None:
    """Check highlighting, resetting, and out-of-date results."""

    async def check(user: User, shell: Shell) -> None:
        state = shell.state
        state.results = tuple(run_scenarios(CONFIG, state.scenario_names[:1], n_paths=2))
        state.ran_with = CONFIG
        _set(user, "simulation_months", "2034-12")
        await user.should_see("60 months")
        await user.should_see("1 edit")
        await user.should_see("Results are out of date.")
        assert "hp-edited" in _find(user, "period:simulation_months").classes
        user.find(marker="reset:simulation_months").click()
        assert state.config == CONFIG
        _set(user, "start_month", "2031-01")
        _set(user, "simulation_months", "")
        user.find(marker="reset-all").click()
        assert state.config == CONFIG and period.problems(shell) == {}

    _visit(check)


def test_scenarios_show_the_period_and_saves_keep_it(tmp_path: Path) -> None:
    """Check the scenario summary and that saving and exporting keep the period."""

    async def check(user: User, shell: Shell) -> None:
        _set(user, "start_month", "2031-01")
        _set(user, "simulation_months", "2031-12")
        config = shell.state.config
        store = Store(tmp_path)
        store.save("Plan", config, {})
        assert store.load("Plan")[0] == config
        exported = yaml.safe_load(household_yaml(config))
        assert (exported["start_month"], exported["simulation_months"]) == ("2031-01", 12)
        with user:
            shell.select(shell.state.scenario_names[0])
        await user.should_see("Simulation period: Jan 2031 to Dec 2031 · 12 months")
        user.find("Edit Shared setup").click()
        assert shell.state.selected is None

    _visit(check)
