"""Tests for the monthly flow and home metrics."""

import dataclasses

import numpy as np
import pytest

from household_planner import engine
from household_planner.config import DEFAULT_CONFIG_FOLDER, load_market_priors
from household_planner.engine import run_simulation
from household_planner.events.scenario import ResolvedScenario, load_scenarios
from household_planner.ledger import HouseholdState, Ledger, Mortgage, Outflow
from household_planner.monthly import (
    EACH_MONTH,
    FLOW_METRICS,
    HOME,
    HOME_METRICS,
    LOAN_TO_VALUE,
    MonthlyRecorder,
)
from household_planner.result import MonthlyRange, OutputBasis, SimulationResult
from tests.example_fixture import EARLIER_EXAMPLE

SCENARIOS = load_scenarios(EARLIER_EXAMPLE)
SCENARIO = SCENARIOS[0]
MARKET = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")


def _run(months: int, scenario: ResolvedScenario = SCENARIO, n_paths: int = 20) -> SimulationResult:
    return run_simulation(scenario, MARKET, n_paths=n_paths, months=months, seed=7, monthly=True)


def _state() -> HouseholdState:
    mortgage = Mortgage.from_config(SCENARIO.household.mortgage, 1)
    mortgage.balance = np.array([80_000.0])
    return HouseholdState(1, 1_000.0, {"primary": 0.0, "partner": 0.0}, mortgage, 200_000.0)


def _record(ledger: Ledger, cpi: float = 1.0) -> dict[str, float]:
    recorder = MonthlyRecorder()
    recorder.record(_state(), np.array([cpi]), ledger)
    metrics = recorder.metrics()
    return {name: metrics[name].p50[0] for name in (*FLOW_METRICS, *HOME_METRICS)}


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.name)
def test_every_scenario_has_flow_and_home_metrics(scenario: ResolvedScenario) -> None:
    """Check that each scenario reports the flow and home metrics for every month."""
    metrics = _run(7, scenario).monthly

    for names, group, basis in (
        (FLOW_METRICS, EACH_MONTH, OutputBasis.TODAYS_MONEY),
        (HOME_METRICS, HOME, OutputBasis.NOMINAL),
    ):
        for name in names:
            metric = metrics[name]
            assert isinstance(metric, MonthlyRange)
            expected = OutputBasis.PERCENTAGE if name == LOAN_TO_VALUE else basis
            assert (metric.group, metric.basis) == (group, expected)
            assert len(metric.p10) == len(metric.p50) == len(metric.p90) == 7
            assert all(lo <= mid <= hi for lo, mid, hi in zip(metric.p10, metric.p50, metric.p90))


def test_home_metrics_without_a_housing_event() -> None:
    """Check that a scenario with no housing event still reports its mortgage and home."""
    household = dataclasses.replace(
        SCENARIO.household,
        mortgage=dataclasses.replace(SCENARIO.household.mortgage, remortgage=None),
    )
    events = tuple(event for event in SCENARIO.events if event.type != "new_home")
    metrics = _run(3, dataclasses.replace(SCENARIO, household=household, events=events)).monthly
    mortgage = SCENARIO.household.mortgage

    assert all(value > 0 for value in metrics["home_value"].p50)
    assert metrics["mortgage_payment"].p50 == (round(mortgage.monthly_payment_gbp),) * 3
    assert metrics["mortgage_balance"].p50[0] <= mortgage.current_balance_gbp


def test_flows_come_from_the_ledger() -> None:
    """Check that flows add the ledger's entries, skip savings transfers, and are deflated."""
    ledger = Ledger()
    ledger.add_income("primary", 6_000.0)
    ledger.add_income("partner", np.array([3_000.0]))
    ledger.add_spillover(1_000.0)
    ledger.add_pension("primary", 800.0)
    ledger.add_pension("partner", 400.0)
    ledger.add_outflow(Outflow.MORTGAGE, 2_000.0)
    ledger.add_outflow(Outflow.BILLS, 1_000.0)
    ledger.add_outflow(Outflow.OUTFLOW_GOALS, 500.0)
    ledger.add_outflow(Outflow.CHILD, 500.0)
    ledger.add_transfer("isa", 700.0)
    ledger.add_surplus_saving("goal", 300.0)

    values = _record(ledger, cpi=2.0)

    assert values["take_home_income"] == 5_000
    assert values["spending"] == 2_000
    assert values["left_over"] == 3_000
    assert values["pension_contributions"] == 600


def test_home_values_stay_in_future_pounds() -> None:
    """Check that home metrics are not deflated and loan-to-value is a percentage."""
    ledger = Ledger()
    ledger.add_outflow(Outflow.MORTGAGE, 1_500.0)

    values = _record(ledger, cpi=2.0)

    assert values["mortgage_balance"] == 80_000
    assert values["mortgage_payment"] == 1_500
    assert values["home_value"] == 200_000
    assert values[LOAN_TO_VALUE] == 40.0
    metrics = MonthlyRecorder()
    metrics.record(_state(), np.array([2.0]), ledger)
    assert metrics.metrics()["home_equity"].p50[0] == 60_000


def test_empty_ledger_has_no_flows() -> None:
    """Check that a month without ledger entries reports zero flows."""
    values = _record(Ledger())

    assert all(values[name] == 0 for name in FLOW_METRICS)


def test_single_future_left_over_is_income_minus_spending(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check on one future that left over is income minus spending and excludes transfers."""
    expected: list[float] = []
    transfers = 0.0
    settle = engine.settle

    def recording(
        state: HouseholdState, ledger: Ledger, month: int, cpi_cum: np.ndarray, *args: object
    ) -> None:
        nonlocal transfers
        outflows = sum(float(np.sum(a)) for entries in ledger.outflow.values() for a in entries)
        transfers += sum(float(np.sum(a)) for entries in ledger.transfer.values() for a in entries)
        expected.append(round(outflows / float(cpi_cum[0])))
        settle(state, ledger, month, cpi_cum, *args)

    monkeypatch.setattr(engine, "settle", recording)
    metrics = _run(24, n_paths=1).monthly

    assert transfers > 0
    assert list(metrics["spending"].p50) == expected
    for income, spending, left in zip(
        metrics["take_home_income"].p50, metrics["spending"].p50, metrics["left_over"].p50
    ):
        assert abs(income - spending - left) <= 1


def test_remortgage_payment_matches_the_summary(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that the mortgage payment in the first remortgage month equals `remortgage_payment_p50`."""
    months: list[int] = []
    settle = engine.settle

    def recording(state: HouseholdState, ledger: Ledger, month: int, *args: object) -> None:
        if "remortgage_payment_p50" in ledger.reports:
            months.append(month)
        settle(state, ledger, month, *args)

    monkeypatch.setattr(engine, "settle", recording)
    result = _run(120, n_paths=100)

    assert len(months) == 1
    assert result.monthly["mortgage_payment"].p50[months[0]] == result.remortgage_payment_p50
