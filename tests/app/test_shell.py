"""Tests for the app shell and the baseline run."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app import layout, main
from app.adapter import load_inputs, run_scenarios
from app.layout import Shell
from app.outputs import Basis, Group, Output, group_heading
from app.results.table import EMPTY, format_value, row_label
from app.state import AppState
from app.style import CB_SOFT
from household_planner.config import ConfigError, ConfigSet


@pytest.fixture(scope="module")
def config() -> ConfigSet:
    """Return the synthetic example inputs."""
    return load_inputs()


def _state(config: ConfigSet) -> AppState:
    """Return a state with a small run size."""
    return AppState(config, "Baseline example", n_paths=10)


def _visit(state: AppState, check: Callable[[User, Shell], Awaitable[None]]) -> None:
    """Open the shell in a simulated browser and run a check."""
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check(user, shells[-1])

    asyncio.run(visit())


def test_state_selects_first_scenario_with_stable_colors(config: ConfigSet) -> None:
    """Check the default selection, colors, and display settings."""
    state = _state(config)
    names = state.scenario_names

    assert state.selected == names[0]
    assert [state.color(name) for name in names] == list(CB_SOFT[: len(names)])
    state.color("Another")
    assert state.color(names[0]) == CB_SOFT[0]
    assert state.display_settings == {}


def test_shell_starts_empty_and_runs(config: ConfigSet) -> None:
    """Check the empty state, the selection, and a run that fills the table."""
    state = _state(config)
    names = state.scenario_names

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("Shared setup")
        await user.should_see("No results yet")
        assert shell.save_export and shell.run_controls

        user.find(marker=names[1]).click()
        assert state.selected == names[1]

        user.find("Run simulation").click()
        await user.should_see("Side by side", retries=100)
        outputs = {o.group: o for o in state.results[0].outputs}
        for group in Group:
            await user.should_see(group_heading(outputs[group])[0])
        assert [run.name for run in state.results] == list(names)
        for _ in range(500):
            if not state.running:
                break
            await asyncio.sleep(0.02)
        assert not state.running and state.error is None

    _visit(state, check)


def test_failed_run_shows_error_and_keeps_results(
    config: ConfigSet, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that a failed run reports its error and keeps earlier results."""
    state = _state(config)
    earlier = tuple(run_scenarios(config, n_paths=5))
    state.results = earlier

    def fail(*_: Any, **__: Any) -> Any:
        raise ConfigError("synthetic failure")

    monkeypatch.setattr(layout, "run_scenarios", fail)

    async def check(user: User, shell: Shell) -> None:
        user.find("Run simulation").click()
        await user.should_see("The run failed: synthetic failure")
        await user.should_see("Side by side")
        assert state.results is earlier

    _visit(state, check)


def test_invalid_folder_shows_error(tmp_path: Path) -> None:
    """Check that an invalid config folder is shown in the app."""
    state = main.load_state(tmp_path / "missing")

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("config folder not found")
        await user.should_see("Fix the config folder and restart the app.")

    _visit(state, check)


def test_malformed_yaml_is_a_load_error(tmp_path: Path) -> None:
    """Check that unreadable YAML becomes a load error."""
    (tmp_path / "household.yaml").write_text("a: [", encoding="utf-8")

    assert main.load_state(tmp_path).load_error


def test_main_listens_on_localhost(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that the command starts the app on localhost."""
    calls: dict[str, Any] = {}
    monkeypatch.setattr(main.ui, "run", lambda page, **kwargs: calls.update(kwargs))

    main.main(["--no-browser"])

    assert calls["host"] == "127.0.0.1"
    assert calls["show"] is False


def test_values_are_formatted() -> None:
    """Check money, percentage, and empty values."""
    money = Output("end_wealth_p50", "Median wealth", Basis.TODAYS_MONEY, 1234567)

    assert format_value(money) == "£1,234,567"
    assert format_value(replace(money, value=-50)) == "-£50"
    assert format_value(replace(money, value=None)) == EMPTY
    assert format_value(replace(money, basis=Basis.PERCENTAGE, value=97.9)) == "97.90%"


def test_row_label_handles_differing_check_months() -> None:
    """Check that rows share a label and fall back when check months differ."""
    budget = Output("home_budget_1", "Next-home budget at month 72", Basis.NOMINAL, 100, 72)
    empty = replace(budget, label="Next-home budget (check 1)", value=None, check_month=None)
    other = replace(budget, label="Next-home budget at month 80", check_month=80)

    assert row_label([empty, budget], 1) == "Next-home budget at month 72"
    assert row_label([budget, other], 1) == "Next-home budget (check 1)"
