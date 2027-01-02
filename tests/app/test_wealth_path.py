"""Tests for the total-wealth path over time."""

import asyncio
import itertools
from collections.abc import Awaitable, Callable
from dataclasses import replace

import numpy as np
import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import ScenarioResult, load_inputs, run_scenarios
from app.layout import Shell
from app.results import path
from app.state import AppState
from app.wealth_path import SAMPLE_COUNT, sample_indices
from household_planner.config import ConfigSet
from household_planner.result import MonthlyRange


@pytest.fixture(scope="module")
def config() -> ConfigSet:
    """Return the synthetic example inputs."""
    return load_inputs()


@pytest.fixture(scope="module")
def runs(config: ConfigSet) -> tuple[ScenarioResult, ...]:
    """Return a small run of two synthetic scenarios."""
    names = [scenario.name for scenario in config.household.scenarios[:2]]
    return tuple(run_scenarios(config, names, n_paths=20, months=24))


def _state(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> AppState:
    return AppState(config, "Baseline example", results=runs, n_paths=20)


def _visit(state: AppState, check: Callable[[User, Shell], Awaitable[None]]) -> None:
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check(user, shells[-1])

    asyncio.run(visit())


def test_sample_indices_span_the_run() -> None:
    """Check that sampled futures stay inside the run and include both ends."""
    assert sample_indices(5) == (0, 1, 2, 3, 4)
    chosen = sample_indices(20)
    assert chosen[0] == 0 and chosen[-1] == 19
    assert len(chosen) == SAMPLE_COUNT
    assert chosen == tuple(sorted(set(chosen)))


def test_adapter_keeps_sample_paths(runs: tuple[ScenarioResult, ...]) -> None:
    """Check that each run stores sampled futures covering every month."""
    for run in runs:
        assert len(run.wealth_paths) == SAMPLE_COUNT
        assert all(len(series) == run.period.months for series in run.wealth_paths)


def test_sample_paths_match_the_monthly_metric(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that sampled futures are the same total wealth as the monthly metric."""
    from app.wealth_path import sample_indices, total_wealth
    from household_planner.engine import run_simulation
    from household_planner.events.scenario import resolve_scenarios
    from household_planner.trace import MonthTrace

    run = runs[0]
    wealth = run.result.monthly["total_wealth"]
    assert isinstance(wealth, MonthlyRange)
    months: list[np.ndarray] = []

    def grab(trace: MonthTrace) -> None:
        months.append(np.array(total_wealth(trace), copy=True))

    scenario = resolve_scenarios(config.household)[0]
    run_simulation(
        scenario,
        config.market,
        n_paths=20,
        months=24,
        seed=2026,
        monthly=True,
        trace=grab,
    )
    full = np.stack(months)
    chosen = sample_indices(20)
    for sample, index in enumerate(chosen):
        assert run.wealth_paths[sample] == tuple(float(value) for value in full[:, index])
    assert np.allclose(np.round(np.percentile(full, 10, axis=1)), wealth.p10)
    assert np.allclose(np.round(np.percentile(full, 50, axis=1)), wealth.p50)
    assert np.allclose(np.round(np.percentile(full, 90, axis=1)), wealth.p90)


def test_a_sampled_future_falls_in_some_months(runs: tuple[ScenarioResult, ...]) -> None:
    """Check that at least one sampled future falls from one month to the next."""
    drops = [
        any(later < earlier for earlier, later in itertools.pairwise(series))
        for series in runs[0].wealth_paths
    ]
    assert any(drops)


def test_path_chart_draws_typical_range_and_samples(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check the typical lines, percentile paths, and sampled futures."""
    state = _state(config, runs)
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")

    asyncio.run(visit())
    view = path.build_view(shells[-1])
    assert view is not None
    figure = path.path_chart(view, 9.0)
    axes = figure.axes[0]
    typical = [line for line in axes.lines if line.get_linewidth() >= 1.9]
    dashed = [line for line in axes.lines if line.get_linestyle() == "--"]
    samples = [line for line in axes.lines if line.get_linewidth() < 1.0]

    assert len(typical) == len(runs)
    assert len(dashed) == 2
    assert len(samples) == SAMPLE_COUNT
    assert list(dashed[0].get_ydata()) == list(view.wealth[0].p10)
    assert list(dashed[1].get_ydata()) == list(view.wealth[0].p90)
    assert "today's money" in axes.get_ylabel()
    assert axes.get_xlabel() == "Calendar month"


@pytest.mark.parametrize("width", [3.4, 5.0, 9.0])
def test_path_chart_fits_narrow_widths(
    config: ConfigSet, runs: tuple[ScenarioResult, ...], width: float
) -> None:
    """Check that the month labels stay inside a narrow chart."""
    state = _state(config, runs)
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")

    asyncio.run(visit())
    view = path.build_view(shells[-1])
    assert view is not None
    figure = path.path_chart(view, width)
    figure.draw_without_rendering()
    labels = figure.axes[0].get_xticklabels()
    extents = [label.get_window_extent() for label in labels]

    assert labels[0].get_text() == view.month(0)
    assert labels[-1].get_text() == view.month(view.months - 1)
    assert all(left.x1 < right.x0 for left, right in itertools.pairwise(extents))


def test_path_section_is_shown_after_a_run(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that results show the wealth path, its range, and the sampled futures."""
    state = _state(config, runs)

    async def check(user: User, shell: Shell) -> None:
        await user.should_see(marker="chart:path")
        await user.should_see("Wealth over time")
        await user.should_see("pessimistic and optimistic outcomes through time")
        await user.should_see("simulated futures")
        card = next(iter(user.find(marker="chart:path").elements))
        images = [element for element in card.descendants() if element.tag == "img"]
        assert images and images[0].props["src"].startswith("data:image/png")
        view = path.build_view(shell)
        assert view is not None
        await user.should_see(path.title(view))

    _visit(state, check)


def test_missing_monthly_wealth_says_so(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check the empty state when a result has no monthly wealth."""
    bare = tuple(replace(run, result=replace(run.result, monthly=None)) for run in runs)
    state = _state(config, bare)

    async def check(user: User, _shell: Shell) -> None:
        await user.should_see(path.MISSING)

    _visit(state, check)


def test_sampled_wealth_subtracts_the_unpaid_balance(config: ConfigSet) -> None:
    """Check that sampled wealth matches per-path wealth when savings run out."""
    from dataclasses import replace

    from app.wealth_path import total_wealth
    from household_planner.engine import run_simulation
    from household_planner.events.scenario import resolve_scenarios

    scenario = resolve_scenarios(config.household)[0]
    household = scenario.household
    spending = replace(household.spending, discretionary_monthly_gbp=20_000.0)
    scenario = replace(scenario, household=replace(household, spending=spending))
    months: list[np.ndarray] = []
    result = run_simulation(
        scenario,
        config.market,
        n_paths=5,
        months=6,
        per_path=True,
        trace=lambda trace: months.append(total_wealth(trace)),
    )

    assert result.per_path is not None
    assert np.all(result.per_path.unpaid > 0)
    np.testing.assert_allclose(months[-1], result.per_path.total_wealth)
