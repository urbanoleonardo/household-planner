"""Tests for the app shell and the baseline run."""

import asyncio
import threading
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("nicegui")

from nicegui import ui
from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app import layout, main
from app.adapter import ScenarioResult, StressOutcome, load_inputs, run_scenarios
from app.inputs import scenarios
from app.layout import Shell
from app.outputs import Basis, Group, Output, group_heading
from app.results.table import EMPTY, format_value, row_label
from app.state import AppState
from app.storage import Store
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
            if group is not Group.UNPAID:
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


def _revisit(state: AppState, check: Callable[[User, list[Shell]], Awaitable[None]]) -> None:
    """Open the shell in a simulated browser that can reload it."""
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check(user, shells)

    asyncio.run(visit())


async def _until(done: Callable[[], bool]) -> None:
    """Wait until a condition holds."""
    for _ in range(500):
        if done():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("The condition did not hold in time.")


def _unsaved(shell: Shell) -> bool:
    """Return whether leaving the page warns about unsaved edits."""
    return shell.root.props["data-unsaved"] == "true"


@pytest.fixture
def no_stress(monkeypatch: pytest.MonkeyPatch) -> None:
    """Skip the stress cases after a run."""
    monkeypatch.setattr(
        "app.run.run_one_stress",
        lambda _config, name, case, **_kwargs: StressOutcome(case, name, 1),
    )


@pytest.mark.usefixtures("no_stress")
@pytest.mark.slow
def test_reload_keeps_edits_and_results(config: ConfigSet) -> None:
    """Check that a duplicated scenario, its results, and run settings survive a reload."""
    state = _state(config)
    first, second = state.scenario_names[:2]
    copy = f"{first} copy"

    async def check(user: User, shells: list[Shell]) -> None:
        assert "beforeunload" in user.client.head_html
        assert not _unsaved(shells[-1])
        user.find(marker="duplicate-scenario").click()
        assert _unsaved(shells[-1])
        with user:
            shells[-1].runner.include(second, False)
        user.find("Run simulation").click()
        await _until(lambda: bool(state.results) and not state.running)
        results = state.results

        await user.open("/")
        shell = shells[-1]
        assert len(shells) == 2
        await user.should_see(marker=copy)
        await user.should_see("Side by side")
        assert state.selected == copy and state.results is results
        assert copy in [run.name for run in results]
        assert shell.runner.excluded == {second} and shell.runner.ran_paths == 10
        assert shell.root.props["data-pane"] == "results"
        assert _unsaved(shell)

        user.find(marker="reset-all").click()
        assert not _unsaved(shell)

    _revisit(state, check)


def test_reload_keeps_discard_prompt_and_baseline(config: ConfigSet) -> None:
    """Check that saving and loading behave the same after a reload."""
    state = _state(config)
    Store().save("Other plan", config, {})

    async def check(user: User, shells: list[Shell]) -> None:
        user.find(marker="duplicate-scenario").click()
        await user.open("/")
        user.find("Save & export").click()
        user.find(marker="load-0").click()
        await user.should_see("Your unsaved changes will be lost.")
        user.find("Cancel").click()

        user.find(marker="save-set").click()
        assert state.set_name == "My plan" and not _unsaved(shells[-1])

        await user.open("/")
        shell = shells[-1]
        assert not _unsaved(shell)
        assert shell.saver.baseline == config and shell.saver.baseline_name == "Baseline example"
        user.find("Save & export").click()
        index = [entry.name for entry in Store().sets()].index("My plan")
        user.find(marker=f"delete-{index}").click()
        user.find(marker="confirm").click()
        assert _unsaved(shell)

        await user.open("/")
        assert _unsaved(shells[-1])
        user.find("Save & export").click()
        user.find(marker="load-baseline").click()
        await user.should_see("Your unsaved changes will be lost.")
        user.find(marker="confirm").click()
        assert state.config == config and not _unsaved(shells[-1])

    _revisit(state, check)


def test_reload_keeps_renamed_scenario_origin(config: ConfigSet) -> None:
    """Check that Reset all edits undoes a rename made before a reload."""
    state = _state(config)
    first = state.scenario_names[0]

    async def check(user: User, shells: list[Shell]) -> None:
        with user:
            scenarios.rename(shells[-1], first, "Renamed")
        await user.open("/")
        user.find(marker="reset-all").click()
        assert state.selected == first and state.config == config

    _revisit(state, check)


@pytest.mark.usefixtures("no_stress")
@pytest.mark.parametrize("cancel", [False, True])
def test_reload_during_a_run(
    config: ConfigSet, monkeypatch: pytest.MonkeyPatch, cancel: bool
) -> None:
    """Check that a run goes on, and can be cancelled, after a reload."""
    state = _state(config)
    gate = threading.Event()

    def slow(*args: Any, **kwargs: Any) -> Iterator[ScenarioResult]:
        assert gate.wait(10)
        yield from run_scenarios(*args, **kwargs)

    monkeypatch.setattr(layout, "run_scenarios", slow)

    async def check(user: User, shells: list[Shell]) -> None:
        user.find("Run simulation").click()
        await _until(lambda: state.running)
        await user.open("/")
        await user.open("/")
        shell = shells[-1]
        await user.should_see("Overall progress")
        shells[0].root.client.delete()
        if cancel:
            user.find("Cancel").click()
        gate.set()
        await _until(lambda: not state.running)
        assert state.error is None
        await user.should_not_see("Overall progress")
        if cancel:
            assert not state.results
        else:
            await user.should_see("Side by side")
            assert shell.runner.ran_paths == 10

    _revisit(state, check)


def test_main_shares_one_state_across_pages(
    config: ConfigSet, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that every page the server opens shows the same state."""
    pages: list[Callable[[], None]] = []
    shown: list[AppState] = []
    monkeypatch.setattr(main.ui, "run", lambda page, **_: pages.append(page))
    monkeypatch.setattr(main, "load_state", lambda _: _state(config))
    monkeypatch.setattr(main, "Shell", shown.append)

    main.main(["--no-browser"])
    pages[0]()
    pages[0]()

    assert shown[0] is shown[1]


@pytest.mark.usefixtures("no_stress")
@pytest.mark.parametrize("starter", [0, 1])
@pytest.mark.slow
def test_second_live_page_replaces_the_first(
    config: ConfigSet, monkeypatch: pytest.MonkeyPatch, starter: int
) -> None:
    """Check that an older open page steps aside and a run shows on the newer one."""
    state = _state(config)
    gate = threading.Event()

    def slow(*args: Any, **kwargs: Any) -> Iterator[ScenarioResult]:
        assert gate.wait(10)
        yield from run_scenarios(*args, **kwargs)

    monkeypatch.setattr(layout, "run_scenarios", slow)

    async def check(user: User, shells: list[Shell]) -> None:
        user.find(marker="duplicate-scenario").click()
        await user.open("/")
        older, newer = shells
        assert not older.root.is_deleted and not _unsaved(older)
        labels = [e.text for e in older.root.descendants() if isinstance(e, ui.label)]
        assert "Household Planner is open in another tab" in labels and "Use here" in labels
        assert older.inputs.is_deleted

        task = asyncio.ensure_future(shells[starter].start_run())
        await _until(lambda: state.running)
        total = len(state.scenario_names)
        await user.should_see(f"(1 of {total})")
        with user:
            older.refresh()
        await user.should_see(f"(1 of {total})")
        gate.set()
        await task
        assert state.error is None and len(state.results) == total
        await user.should_see("Side by side")
        await user.should_not_see("Overall progress")
        assert newer.runner.ran_paths == 10

    _revisit(state, check)
