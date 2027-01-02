"""Tests for the monthly wealth and risk metrics."""

import dataclasses
import tracemalloc

import numpy as np
import pytest

from household_planner import engine
from household_planner.config import DEFAULT_CONFIG_FOLDER, load_market_priors
from household_planner.engine import run_simulation
from household_planner.events.scenario import ResolvedScenario, load_scenarios
from household_planner.ledger import HouseholdState, Ledger, Mortgage
from household_planner.monthly import (
    FLOW_METRICS,
    HOME_METRICS,
    LOW_CASH,
    WEALTH_METRICS,
    MonthlyRecorder,
)
from household_planner.result import (
    MonthlyRange,
    MonthlyShare,
    OutputBasis,
    SimulationResult,
    member_pension_metric,
)
from tests.example_fixture import EARLIER_EXAMPLE

SCENARIO = load_scenarios(EARLIER_EXAMPLE)[0]
MARKET = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")


def _stressed() -> ResolvedScenario:
    """Return the example scenario with living costs high enough to exhaust savings."""
    household = SCENARIO.household
    spending = dataclasses.replace(
        household.spending, living_monthly_gbp=3_500.0, living_floor_monthly_gbp=3_000.0
    )
    return dataclasses.replace(
        SCENARIO, household=dataclasses.replace(household, spending=spending)
    )


def _run(months: int, scenario: ResolvedScenario = SCENARIO, n_paths: int = 20) -> SimulationResult:
    return run_simulation(scenario, MARKET, n_paths=n_paths, months=months, seed=7, monthly=True)


def test_monthly_metrics_are_optional() -> None:
    """Check that monthly metrics appear only on request and leave the summaries unchanged."""
    plain = run_simulation(SCENARIO, MARKET, n_paths=20, months=24, seed=7)
    detailed = _run(24)

    assert plain.monthly is None
    assert detailed.monthly is not None
    assert dataclasses.replace(detailed, monthly=None) == plain


@pytest.mark.parametrize("months", [1, 7, 120, 600])
def test_every_month_has_each_metric(months: int) -> None:
    """Check that each metric covers every month, states its basis, and ends on the summary."""
    result = _run(months, _stressed())
    metrics = result.monthly

    member_metrics = {member_pension_metric(member) for member in SCENARIO.members}
    assert set(metrics) == {
        *WEALTH_METRICS,
        *FLOW_METRICS,
        *HOME_METRICS,
        LOW_CASH,
        *member_metrics,
    }
    for name in (*WEALTH_METRICS, *member_metrics):
        metric = metrics[name]
        assert isinstance(metric, MonthlyRange)
        assert (metric.group, metric.basis) == ("wealth", OutputBasis.TODAYS_MONEY)
        assert len(metric.p10) == len(metric.p50) == len(metric.p90) == months
        assert all(lo <= mid <= hi for lo, mid, hi in zip(metric.p10, metric.p50, metric.p90))

    share = metrics[LOW_CASH]
    assert isinstance(share, MonthlyShare)
    assert (share.group, share.basis) == ("risks", OutputBasis.SHARE_OF_FUTURES)
    assert len(share.values) == months
    assert list(share.values) == sorted(share.values)

    total = metrics["total_wealth"]
    assert (total.p10[-1], total.p50[-1], total.p90[-1]) == (
        result.end_wealth_p10,
        result.end_wealth_p50,
        result.end_wealth_p90,
    )
    assert metrics["accessible_savings"].p50[-1] == result.end_liquid
    assert metrics["pension"].p50[-1] == result.end_pension
    assert metrics["home_equity"].p50[-1] == result.end_home_equity
    for member in result.members:
        assert metrics[member_pension_metric(member.member)].p50[-1] == member.end_pension
    assert metrics["child_savings"].p50[-1] == result.end_child_savings
    assert share.values[-1] == result.low_cash_pct


def test_low_cash_share_rises_over_time() -> None:
    """Check that the share counts the futures that have run low by each month."""
    result = _run(60, _stressed(), n_paths=200)

    values = result.monthly[LOW_CASH].values
    assert 0 < values[-1] <= 100
    assert values[-1] == result.low_cash_pct


def test_emergency_cash_is_deflated_cash(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that emergency cash is the cash balance after settlement in today's money."""
    expected: list[int] = []
    settle = engine.settle

    def recording(
        state: HouseholdState, ledger: Ledger, month: int, cpi_cum: np.ndarray, *args: object
    ) -> None:
        settle(state, ledger, month, cpi_cum, *args)
        expected.append(round(float(np.percentile(state.cash / cpi_cum, 50))))

    monkeypatch.setattr(engine, "settle", recording)
    result = _run(12)

    assert list(result.monthly["emergency_cash"].p50) == expected


def test_monthly_metrics_are_deterministic() -> None:
    """Check that the same inputs and seed give identical monthly metrics."""
    assert _run(12) == _run(12)


def test_recorder_keeps_only_summaries() -> None:
    """Check that the recorder's memory does not depend on the number of futures."""
    n_paths = 20_000
    mortgage = Mortgage.from_config(SCENARIO.household.mortgage, n_paths)
    state = HouseholdState(n_paths, 1_000.0, {"primary": 500.0}, mortgage, 100_000.0)
    cpi = np.ones(n_paths)
    recorder = MonthlyRecorder()

    tracemalloc.start()
    for _ in range(24):
        recorder.record(state, cpi, Ledger())
    kept, _ = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert kept < cpi.nbytes
