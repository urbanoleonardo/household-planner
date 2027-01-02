"""Tests for the run controls."""

import asyncio
import threading
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import replace
from typing import Any

import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app import layout
from app.adapter import ScenarioResult, StressOutcome, load_inputs, run_scenarios
from app.layout import Shell
from app.run import FULL_PATHS, NONE_INCLUDED, SIZES
from app.state import AppState
from household_planner.config import ConfigError, ConfigSet


@pytest.fixture(scope="module")
def config() -> ConfigSet:
    """Return the synthetic example inputs."""
    return load_inputs()


@pytest.fixture(scope="module")
def sample(config: ConfigSet) -> dict[str, ScenarioResult]:
    """Return small results for every example scenario."""
    return {run.name: run for run in run_scenarios(config, n_paths=5)}


class _FakeRun:
    """A stand-in for the engine that records calls and can pause or fail."""

    def __init__(self, sample: dict[str, ScenarioResult]) -> None:
        self.sample = sample
        self.calls: list[tuple[tuple[str, ...], int]] = []
        self.gate = threading.Event()
        self.gate.set()
        self.fail = False
        self.fits: object = None
        self.stress_calls: list[str] = []

    def __call__(
        self, _: ConfigSet, names: tuple[str, ...], *, n_paths: int, seed: int, fits: object = None
    ) -> Iterator[ScenarioResult]:
        self.calls.append((tuple(names), n_paths))
        self.fits = fits
        return self._runs(names)

    def _runs(self, names: tuple[str, ...]) -> Iterator[ScenarioResult]:
        for name in names:
            assert self.gate.wait(10)
            if self.fail:
                raise ConfigError("synthetic failure")
            run = self.sample[name]
            yield run if not self.fits else replace(run, fits=self.fits)  # type: ignore[arg-type]


@pytest.fixture
def fake(sample: dict[str, ScenarioResult], monkeypatch: pytest.MonkeyPatch) -> _FakeRun:
    """Replace the engine with a controllable stand-in."""
    stand_in = _FakeRun(sample)
    monkeypatch.setattr(layout, "run_scenarios", stand_in)

    def stress(_config: ConfigSet, name: str, case: str, **_kwargs: object) -> StressOutcome:
        stand_in.stress_calls.append(case)
        return StressOutcome(case, name, 1)

    monkeypatch.setattr("app.run.run_one_stress", stress)
    return stand_in


def _visit(state: AppState, check: Callable[[User, Shell], Awaitable[None]]) -> None:
    """Open the shell in a simulated browser and run a check."""
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check(user, shells[-1])

    asyncio.run(visit())


def _find(user: User, marker: str) -> Any:
    """Return the element with a marker."""
    return next(iter(user.find(marker=marker).elements))


async def _until(done: Callable[[], bool]) -> None:
    """Wait until a condition holds."""
    for _ in range(500):
        if done():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("The condition did not hold in time.")


def _choose(user: User, marker: str, n_paths: int) -> None:
    """Pick a simulation size."""
    user.find(marker=marker).trigger("change", str(n_paths))


def _tick(user: User, position: int, included: bool) -> None:
    """Tick or untick the checkbox of the scenario at a list position."""
    check = _find(user, f"include-{position}")
    with user:
        check.set_value(included)


def test_default_size_and_full_option(config: ConfigSet, fake: _FakeRun) -> None:
    """Check the default size, the full option, and the out-of-date state."""
    state = AppState(config, "Example")

    async def check(user: User, shell: Shell) -> None:
        assert list(SIZES) == [10_000, 50_000]
        assert _find(user, "run-size").props["value"] == "10000"
        user.find("Run simulation").click()
        await user.should_see("Based on 10,000 simulated futures per scenario", retries=100)
        await _until(lambda: not state.running)

        _choose(user, "run-size", FULL_PATHS)
        assert state.n_paths == FULL_PATHS
        assert _find(user, "run-size-mobile").props["value"] == "50000"
        await user.should_see("The simulation size changed since the last run.")
        assert "hp-dim" in shell.results.classes
        with user:
            shell.refresh_results()
        await user.should_see("Based on 10,000 simulated futures per scenario")

        _choose(user, "run-size-mobile", 10_000)
        assert "hp-dim" not in shell.results.classes
        _choose(user, "run-size-mobile", FULL_PATHS)
        user.find("Run again").click()
        await user.should_see("Based on 50,000 simulated futures per scenario", retries=100)
        await _until(lambda: not state.running)
        assert [paths for _, paths in fake.calls] == [10_000, 50_000]
        assert "hp-dim" not in shell.results.classes

    _visit(state, check)


def test_normal_run_skips_stress_cases(config: ConfigSet, fake: _FakeRun) -> None:
    """Check that a run leaves stress cases for later and that a new run clears them."""
    state = AppState(config, "Example", n_paths=5)

    async def check(user: User, shell: Shell) -> None:
        user.find("Run simulation").click()
        await user.should_see(marker="stress-run", retries=100)
        await _until(lambda: not state.running)
        assert fake.stress_calls == [] and state.stress == ()

        user.find(marker="stress-run").click()
        await _until(lambda: bool(state.stress) and not state.running)
        assert fake.stress_calls
        ran = list(fake.stress_calls)

        with user:
            await shell.start_run()
        assert fake.stress_calls == ran and state.stress == ()
        await user.should_see(marker="stress-run")

    _visit(state, check)


def test_checkboxes_choose_the_scenarios(config: ConfigSet) -> None:
    """Check that only ticked scenarios run on the real engine."""
    state = AppState(config, "Example", n_paths=5)
    names = state.scenario_names

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("In run")
        check_box = _find(user, "include-1")
        assert check_box.value is True
        assert check_box.props["aria-label"] == f"Include {names[0]} in the next run"

        _tick(user, 1, False)
        count = len(names) - 1
        noun = "scenario" if count == 1 else "scenarios"
        await user.should_see(f"Run the simulation to compare {count} {noun}.")
        user.find(marker=names[1]).click()
        assert _find(user, "include-1").value is False

        user.find("Run simulation").click()
        await user.should_see("Side by side", retries=100)
        await _until(lambda: not state.running)
        expected = tuple(run_scenarios(config, names[1:], n_paths=5, fits=state.fits.used))
        assert state.results == expected

        _tick(user, 1, True)
        await user.should_see("The included scenarios changed since the last run.")

    _visit(state, check)


def test_no_included_scenario_blocks_run(config: ConfigSet, fake: _FakeRun) -> None:
    """Check that Run is disabled and explained when no scenario is ticked."""
    state = AppState(config, "Example", n_paths=5)

    async def check(user: User, shell: Shell) -> None:
        for position in range(1, len(state.scenario_names) + 1):
            _tick(user, position, False)
        await user.should_see(NONE_INCLUDED)
        buttons = user.find("Run simulation").elements
        assert buttons and all("disabled" in element.props for element in buttons)
        with user:
            await shell.start_run()
        assert fake.calls == []

        _tick(user, 1, True)
        assert not any("disabled" in element.props for element in buttons)

    _visit(state, check)


def test_progress_and_cancel_keep_previous_results(config: ConfigSet, fake: _FakeRun) -> None:
    """Check the progress banner and that Cancel keeps the earlier results."""
    state = AppState(config, "Example", n_paths=5)
    names = state.scenario_names

    async def check(user: User, shell: Shell) -> None:
        user.find("Run simulation").click()
        await user.should_see("Side by side", retries=100)
        await _until(lambda: not state.running)
        earlier = state.results

        _tick(user, 1, False)
        fake.gate.clear()
        user.find("Run again").click()
        await user.should_see(f"Running {names[1]} (1 of {len(names) - 1})")
        await user.should_see("Overall progress: 0.00%")
        await user.should_see("Side by side")

        user.find("Cancel").click()
        await _until(lambda: not state.running)
        assert state.results is earlier
        await user.should_see("Run again")

        user.find("Run again").click()
        await user.should_see("Cancel")
        fake.gate.set()
        await _until(lambda: not state.running)
        assert [run.name for run in state.results] == list(names[1:])
        assert state.error is None

    _visit(state, check)


def test_cancelled_run_ignores_a_late_error(
    config: ConfigSet, fake: _FakeRun, caplog: pytest.LogCaptureFixture
) -> None:
    """Check that an error after Cancel is logged and not shown."""
    state = AppState(config, "Example", n_paths=5)

    async def check(user: User, shell: Shell) -> None:
        fake.gate.clear()
        fake.fail = True
        user.find("Run simulation").click()
        await user.should_see("Cancel")
        user.find("Cancel").click()
        await user.should_see("No results yet")
        fake.gate.set()
        await _until(lambda: "A cancelled run ended with an error." in caplog.text)
        assert state.error is None and state.results == ()

    _visit(state, check)


@pytest.mark.slow
def test_failed_run_offers_try_again(config: ConfigSet, fake: _FakeRun) -> None:
    """Check that a failed run keeps inputs and results and can be retried."""
    state = AppState(config, "Example", n_paths=5)

    async def check(user: User, shell: Shell) -> None:
        fake.fail = True
        user.find("Run simulation").click()
        await user.should_see("Your inputs are kept.")

        fake.fail = False
        user.find("Try again").click()
        await user.should_see("Side by side", retries=100)
        await _until(lambda: not state.running)
        earlier = state.results

        _tick(user, 1, False)
        fake.fail = True
        user.find("Run again").click()
        await user.should_see("The run failed: synthetic failure")
        await user.should_see("Your inputs and previous results are kept.")
        assert state.results is earlier and state.config is config
        assert shell.runner.excluded == {state.scenario_names[0]}

        fake.fail = False
        user.find("Try again").click()
        await _until(lambda: state.results is not earlier)
        assert state.error is None

    _visit(state, check)
