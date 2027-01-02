"""Tests for the decision summary at the top of the results."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

import pytest

pytest.importorskip("nicegui")

from nicegui import ui
from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app import results
from app.adapter import ScenarioResult, SkippedEvent, StressOutcome, load_inputs, run_scenarios
from app.inputs import period
from app.layout import Shell
from app.results import charts, compare, summary
from app.state import AppState
from household_planner.calendar import Calendar, CalendarMonth
from household_planner.comparison import compare_results
from household_planner.config import MAX_SIMULATION_MONTHS, ConfigSet
from household_planner.events.base import Timing


@pytest.fixture(scope="module")
def config() -> ConfigSet:
    """Return two example scenarios with the New home moved just past a short run."""
    loaded = load_inputs()
    events = tuple(
        replace(event, timing=Timing(20, None), config=replace(event.config, earlier_checks=()))
        if event.type == "new_home"
        else event
        for event in loaded.household.shared_events
    )
    household = replace(
        loaded.household,
        simulation_months=16,
        shared_events=events,
        scenarios=loaded.household.scenarios[::2],
    )
    return replace(loaded, household=household)


@pytest.fixture(scope="module")
def runs(config: ConfigSet) -> tuple[ScenarioResult, ...]:
    """Return a small run in which the New home is skipped."""
    return tuple(run_scenarios(config, n_paths=10))


def _state(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> AppState:
    """Return a state that already holds results."""
    return AppState(config, "Baseline example", results=runs, ran_with=config, n_paths=10)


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


def _texts(element: ui.element) -> list[str]:
    """Return the text of every element inside a container."""
    return [child.text for child in element.descendants() if hasattr(child, "text")]


def _buying(run: ScenarioResult, chance: float) -> ScenarioResult:
    """Return a result that reports a chance of not buying."""
    return replace(run, result=replace(run.result, could_not_buy_pct=chance))


def test_summary_leads_the_results() -> None:
    """Check that the summary sits above the wealth bars."""
    assert results.SECTIONS[:2] == [summary.render, charts.render_wealth]


def test_summary_follows_the_reference(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check the win share and gap against each chosen reference."""
    state = _state(config, runs)

    async def check(user: User, shell: Shell) -> None:
        for run, base in ((runs[1], runs[0]), (runs[0], runs[1])):
            picker = _find(user, "reference")
            with user.client:
                picker.set_value(base.name)
            gap = compare_results(run.result, base.result)["total_wealth"]
            assert _find(user, f"ahead:{run.name}").text == compare.ahead_sentence(run, base)
            assert _find(user, f"gap:{run.name}").text == compare.gap_sentence(gap)
            await user.should_not_see(marker=f"ahead:{base.name}")

    _visit(state, check)


def test_extension_length_is_capped() -> None:
    """Check that the run extends 12 months from the latest event, up to the limit."""

    def skipped(*starts: int) -> tuple[summary.Skipped, ...]:
        return tuple(summary.Skipped(SkippedEvent(str(s), "Event", s), ("A",)) for s in starts)

    assert summary.extended_months(skipped(30, 108)) == 120
    assert summary.extended_months(skipped(595)) == MAX_SIMULATION_MONTHS
    assert summary.extended_months(skipped(30, 700)) == 42


def test_skipped_events_are_merged(runs: tuple[ScenarioResult, ...]) -> None:
    """Check that a shared event is listed once and an own event names its scenario."""
    (home,) = runs[0].skipped
    assert home.start == 20
    own = replace(runs[1], skipped=(SkippedEvent("own", "Later job", 18), home))
    later, shared = summary.skipped_across((runs[0], own))
    calendar = Calendar(CalendarMonth(2030, 1))
    assert summary.skipped_line(later, calendar, 2) == f"Later job starts in Jul 2031 ({own.name})"
    assert summary.skipped_line(shared, calendar, 2) == f"{home.name} starts in Sep 2031"


def test_extending_includes_skipped_events(
    config: ConfigSet, runs: tuple[ScenarioResult, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that one action lengthens the period, reruns, and shows the purchase chance."""
    monkeypatch.setattr(
        "app.run.run_one_stress",
        lambda _config, name, case, **_kwargs: StressOutcome(case, name, 1),
    )
    state = _state(config, runs)

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("1 event starts after this run ends in Apr 2031 and has no effect")
        await user.should_not_see(marker=f"summary-buy:{runs[0].name}")
        user.find("Extend to Aug 2032 and run again").click()
        for _ in range(1500):
            if state.results[0].period.months == 32 and not state.running:
                break
            await asyncio.sleep(0.02)
        assert state.period.months == 32
        assert all(run.period.months == 32 and not run.skipped for run in state.results)
        assert "Simulation period: Jan 2030 to Aug 2032 · 32 months" in _texts(shell.inputs)
        await user.should_not_see(marker="skipped")
        for run in state.results:
            assert run.result.could_not_buy_pct is not None
            assert _find(user, f"summary-buy:{run.name}").text == summary.buy_sentence(run)

    _visit(state, check)


def test_extend_is_disabled_while_running(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that the action waits for an active run."""
    state = _state(config, runs)

    async def check(user: User, shell: Shell) -> None:
        state.running = True
        with user.client:
            shell.refresh_results()
        assert _find(user, "extend-run").props.get("disabled")
        state.running = False

    _visit(state, check)


def test_run_at_the_limit_offers_no_extension(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that a run already at the longest length explains why it cannot grow."""
    longest = replace(runs[0].period, months=MAX_SIMULATION_MONTHS)
    late = (SkippedEvent("late", "Late event", MAX_SIMULATION_MONTHS + 5),)
    result = replace(runs[0].result, monthly=None)
    state = _state(config, (replace(runs[0], result=result, period=longest, skipped=late),))

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("so it stays out")
        await user.should_not_see(marker="extend-run")

    _visit(state, check)


def test_single_scenario_still_renders(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check the summary for one scenario, with and without a purchase."""
    state = _state(config, (_buying(runs[0], 12.5),))

    async def check(user: User, shell: Shell) -> None:
        await user.should_see(summary.SINGLE_NOTE)
        await user.should_see("Could not buy the new home in 12.50% of futures")
        state.results = (replace(runs[0], skipped=()),)
        with user.client:
            shell.refresh_results()
        assert summary.SINGLE_NOTE in _texts(_find(user, "summary"))
        await user.should_not_see(marker=f"summary:{runs[0].name}")

    _visit(state, check)


def test_unpaired_results_still_render(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check that results without shared futures explain the missing comparison."""
    unpaired = replace(runs[1], result=replace(runs[1].result, per_path=None))
    state = _state(config, (runs[0], unpaired))

    async def check(user: User, shell: Shell) -> None:
        assert _find(user, f"ahead:{unpaired.name}").text == compare.UNPAIRED_NOTE
        await user.should_not_see(marker=f"gap:{unpaired.name}")
        await user.should_not_see(compare.GAP_NOTE)

    _visit(state, check)


def test_extend_follows_run_settings(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check that the action tracks the included scenarios and a longer entered period."""
    state = _state(config, runs)

    async def check(user: User, shell: Shell) -> None:
        with user.client:
            for run in runs:
                shell.runner.include(run.name, False)
            assert _find(user, "extend-run").props.get("disabled")
            shell.refresh_results()
            shell.runner.include(runs[0].name, True)
            assert not _find(user, "extend-run").props.get("disabled")
            period.set_length(shell, 36)
        assert _find(user, "extend-run").text == "Extend to Dec 2032 and run again"

    _visit(state, check)


def test_events_past_the_limit_stay_out(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that only reachable events offer an extension."""
    far = SkippedEvent("far", "Far event", MAX_SIMULATION_MONTHS)
    state = _state(config, (replace(runs[0], skipped=(far,)),))

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("so it stays out")
        await user.should_not_see(marker="extend-run")
        state.results = (replace(runs[0], skipped=(*runs[0].skipped, far)),)
        with user.client:
            shell.refresh_results()
        assert _find(user, "extend-run").text == "Extend to Aug 2032 and run again"

    _visit(state, check)


def test_identical_scenarios_are_level(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check that a full tie says so and shows no gap."""
    twin = replace(runs[0], result=replace(runs[0].result, name=runs[1].name))

    async def check(user: User, shell: Shell) -> None:
        assert _find(user, f"ahead:{twin.name}").text == "Level in every future"
        await user.should_not_see(marker=f"gap:{twin.name}")

    _visit(_state(config, (runs[0], twin)), check)
