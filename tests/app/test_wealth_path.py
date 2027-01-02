"""Tests for the total-wealth path over time."""

import itertools
from dataclasses import replace

import numpy as np
import pytest

pytest.importorskip("nicegui")


from app.adapter import ScenarioResult, load_inputs, run_scenarios
from app.results import monthly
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
        months.append(np.array(total_wealth(trace, scenario.household.pension_tax_rate), copy=True))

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


def test_over_time_chart_adds_samples_on_request(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that sampled futures are off by default and drawn inside the axis when chosen."""
    state = _state(config, runs)
    metric = monthly.metrics_of(runs)[0]
    name = runs[0].name
    assert monthly.build_view(state, metric, name).samples == ()
    view = monthly.build_view(state, metric, name, monthly.WITH_SAMPLES)
    axes = monthly.monthly_chart(view, 9.0).axes[0]
    samples = [line for line in axes.lines if line.get_linewidth() < 1.0]

    assert len(samples) == SAMPLE_COUNT
    assert len(axes.lines) == SAMPLE_COUNT + len(runs)
    low, high = axes.get_ylim()
    assert all(low <= value <= high for series in view.samples for value in series)


def test_sampled_wealth_subtracts_the_unpaid_balance(config: ConfigSet) -> None:
    """Check that sampled wealth matches per-path wealth when savings run out."""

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
        trace=lambda trace: months.append(total_wealth(trace, scenario.household.pension_tax_rate)),
    )

    assert result.per_path is not None
    assert np.all(result.per_path.unpaid > 0)
    np.testing.assert_allclose(months[-1], result.per_path.total_wealth)
