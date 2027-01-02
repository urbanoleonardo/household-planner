"""Tests for stopping the mortgage payment when the loan is paid off."""

from dataclasses import replace
from typing import Any

import numpy as np

from household_planner.config import DEFAULT_CONFIG_FOLDER, RentConfig, load_market_priors
from household_planner.engine import run_simulation
from household_planner.events.scenario import ResolvedScenario, load_scenarios
from household_planner.ledger import Outflow
from household_planner.trace import MonthTrace
from tests.example_fixture import EARLIER_EXAMPLE

SCENARIO = load_scenarios(EARLIER_EXAMPLE)[0]
MARKET = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
N_PATHS = 8
RATE = 0.045
PAYMENT = 1_778.66
RENT = 1_400.0


def _loan_scenario(**changes: Any) -> ResolvedScenario:
    """Return the example scenario with a fixed-rate loan and no remortgage."""
    mortgage = SCENARIO.household.mortgage
    assert mortgage is not None
    loan = replace(mortgage, remortgage=None, initial_rate=RATE, monthly_payment_gbp=PAYMENT)
    loan = replace(loan, **changes)
    return replace(SCENARIO, household=replace(SCENARIO.household, mortgage=loan), events=())


def _traced(scenario: ResolvedScenario, months: int) -> list[MonthTrace]:
    """Run a scenario and return each month's trace."""
    traces: list[MonthTrace] = []
    run_simulation(scenario, MARKET, n_paths=N_PATHS, months=months, seed=7, trace=traces.append)
    return traces


def _payments(traces: list[MonthTrace]) -> list[np.ndarray]:
    """Return the mortgage cash charged in each traced month."""
    return [trace.outflows[Outflow.MORTGAGE] for trace in traces]


def test_zero_opening_balance_charges_nothing() -> None:
    """Check that a month that starts with a zero balance charges no mortgage payment."""
    traces = _traced(_loan_scenario(current_balance_gbp=0.0, remaining_months=12), 2)

    for month in traces:
        np.testing.assert_array_equal(month.outflows[Outflow.MORTGAGE], np.zeros(N_PATHS))
        np.testing.assert_array_equal(month.closing["mortgage"], np.zeros(N_PATHS))


def test_clearing_payment_charges_only_what_is_still_owed() -> None:
    """Check the payoff-month worked example: charge the amount still owed, then stop."""
    traces = _traced(
        _loan_scenario(current_balance_gbp=1_000.0, remaining_months=12),
        2,
    )
    owed = 1_000.0 + 1_000.0 * RATE / 12.0

    np.testing.assert_allclose(_payments(traces)[0], np.full(N_PATHS, owed))
    np.testing.assert_allclose(traces[0].closing["mortgage"], np.zeros(N_PATHS))
    np.testing.assert_array_equal(_payments(traces)[1], np.zeros(N_PATHS))
    np.testing.assert_array_equal(traces[1].closing["mortgage"], np.zeros(N_PATHS))


def test_term_end_with_zero_balance_stops_the_payment() -> None:
    """Check that the payment stops when the remaining term reaches zero and the balance is zero."""
    traces = _traced(
        _loan_scenario(current_balance_gbp=1_000.0, remaining_months=1),
        3,
    )

    np.testing.assert_allclose(traces[0].closing["mortgage"], np.zeros(N_PATHS))
    np.testing.assert_array_equal(_payments(traces)[1], np.zeros(N_PATHS))
    np.testing.assert_array_equal(_payments(traces)[2], np.zeros(N_PATHS))


def test_term_end_leaves_a_remaining_balance() -> None:
    """Check that a path still owing money at term end keeps that balance, with no balloon."""
    traces = _traced(
        _loan_scenario(
            current_balance_gbp=10_000.0,
            remaining_months=1,
            monthly_payment_gbp=20.0,
        ),
        2,
    )
    leftover = traces[0].closing["mortgage"]
    later_interest = leftover * RATE / 12.0
    later = leftover + later_interest - 20.0

    np.testing.assert_allclose(leftover, np.full(N_PATHS, 10_017.50))
    np.testing.assert_allclose(_payments(traces)[0], np.full(N_PATHS, 20.0))
    np.testing.assert_allclose(_payments(traces)[1], np.full(N_PATHS, 20.0))
    np.testing.assert_allclose(traces[1].closing["mortgage"], later)
    assert np.all(traces[1].outflows[Outflow.MORTGAGE] < leftover)


def test_ordinary_month_still_charges_the_contractual_payment() -> None:
    """Check that a loan that is not paid off still charges the contractual payment."""
    month = _traced(_loan_scenario(current_balance_gbp=320_000.0, remaining_months=300), 1)[0]
    principal = PAYMENT - 320_000.0 * RATE / 12.0

    np.testing.assert_allclose(month.outflows[Outflow.MORTGAGE], np.full(N_PATHS, PAYMENT))
    np.testing.assert_allclose(month.closing["mortgage"], np.full(N_PATHS, 320_000.0 - principal))


def test_rent_and_wealth_are_unchanged() -> None:
    """Check that the payoff stop does not change rent or how total wealth is reported."""
    household = replace(SCENARIO.household, mortgage=None, rent=RentConfig(RENT))
    rent = replace(SCENARIO, household=household, events=())
    rent_month = _traced(rent, 1)[0]
    mortgage = run_simulation(
        _loan_scenario(current_balance_gbp=1_000.0, remaining_months=12),
        MARKET,
        n_paths=N_PATHS,
        months=3,
        seed=7,
        per_path=True,
    )

    np.testing.assert_allclose(rent_month.outflows[Outflow.RENT], RENT * rent_month.cpi_cum)
    np.testing.assert_array_equal(rent_month.outflows[Outflow.MORTGAGE], np.zeros(N_PATHS))
    assert mortgage.per_path is not None
    np.testing.assert_allclose(
        mortgage.per_path.total_wealth,
        mortgage.per_path.accessible_savings
        + mortgage.per_path.pension
        + mortgage.per_path.home_equity,
    )
