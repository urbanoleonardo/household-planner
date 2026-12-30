"""Tests for adding unpaid mortgage interest to the balance."""

from dataclasses import replace
from typing import Any

import numpy as np

from household_planner.config import DEFAULT_CONFIG_FOLDER, RentConfig, load_market_priors
from household_planner.engine import run_simulation
from household_planner.events.scenario import ResolvedScenario, load_scenarios
from household_planner.ledger import Outflow
from household_planner.trace import MonthTrace

SCENARIO = load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")[0]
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


def test_ordinary_month_still_reduces_the_balance() -> None:
    """Check the ordinary-month worked example: principal still reduces the balance."""
    month = _traced(_loan_scenario(current_balance_gbp=320_000.0, remaining_months=300), 1)[0]
    principal = PAYMENT - 320_000.0 * RATE / 12.0

    np.testing.assert_allclose(month.outflows[Outflow.MORTGAGE], np.full(N_PATHS, PAYMENT))
    np.testing.assert_allclose(month.closing["mortgage"], np.full(N_PATHS, 320_000.0 - principal))


def test_shortfall_month_adds_unpaid_interest() -> None:
    """Check the shortfall-month worked example: unpaid interest raises the balance."""
    traces = _traced(
        _loan_scenario(
            current_balance_gbp=10_000.0,
            remaining_months=12,
            monthly_payment_gbp=20.0,
        ),
        2,
    )
    first = traces[0].closing["mortgage"]
    second_interest = first * RATE / 12.0

    np.testing.assert_allclose(traces[0].outflows[Outflow.MORTGAGE], np.full(N_PATHS, 20.0))
    np.testing.assert_allclose(first, np.full(N_PATHS, 10_017.50))
    np.testing.assert_allclose(traces[1].outflows[Outflow.MORTGAGE], np.full(N_PATHS, 20.0))
    np.testing.assert_allclose(traces[1].closing["mortgage"], first + second_interest - 20.0)


def test_zero_payment_adds_the_full_interest() -> None:
    """Check the zero-payment worked example: the full interest is added to the loan."""
    month = _traced(
        _loan_scenario(
            current_balance_gbp=10_000.0,
            remaining_months=12,
            monthly_payment_gbp=0.0,
        ),
        1,
    )[0]

    np.testing.assert_allclose(month.outflows[Outflow.MORTGAGE], np.zeros(N_PATHS))
    np.testing.assert_allclose(month.closing["mortgage"], np.full(N_PATHS, 10_037.50))


def test_payment_equal_to_interest_leaves_the_balance() -> None:
    """Check that a payment equal to the interest leaves the balance unchanged."""
    interest = 10_000.0 * RATE / 12.0
    month = _traced(
        _loan_scenario(
            current_balance_gbp=10_000.0,
            remaining_months=12,
            monthly_payment_gbp=interest,
        ),
        1,
    )[0]

    np.testing.assert_allclose(month.outflows[Outflow.MORTGAGE], np.full(N_PATHS, interest))
    np.testing.assert_allclose(month.closing["mortgage"], np.full(N_PATHS, 10_000.0))


def test_shortfall_does_not_change_equity_reporting_or_savings_draw() -> None:
    """Check that equity stays value minus the loan, and unpaid interest does not draw savings."""
    month = _traced(
        _loan_scenario(
            current_balance_gbp=10_000.0,
            remaining_months=12,
            monthly_payment_gbp=20.0,
        ),
        1,
    )[0]
    equity = month.closing["home_value"] - month.closing["mortgage"]

    np.testing.assert_allclose(month.closing["mortgage"], np.full(N_PATHS, 10_017.50))
    np.testing.assert_allclose(month.closing["home_value"], np.full(N_PATHS, 400_000.0))
    np.testing.assert_allclose(equity, np.full(N_PATHS, 389_982.50))
    np.testing.assert_allclose(month.outflows[Outflow.MORTGAGE], np.full(N_PATHS, 20.0))


def test_rent_is_unchanged() -> None:
    """Check that a rent start still has no mortgage and still pays the entered rent."""
    household = replace(SCENARIO.household, mortgage=None, rent=RentConfig(RENT))
    rent = replace(SCENARIO, household=household, events=())
    month = _traced(rent, 1)[0]

    np.testing.assert_array_equal(month.outflows[Outflow.RENT], np.full(N_PATHS, RENT))
    np.testing.assert_array_equal(month.outflows[Outflow.MORTGAGE], np.zeros(N_PATHS))
    np.testing.assert_array_equal(month.closing["mortgage"], np.zeros(N_PATHS))


def test_total_wealth_still_includes_home_equity() -> None:
    """Check that total wealth is still accessible savings plus pensions plus home equity."""
    result = run_simulation(
        _loan_scenario(
            current_balance_gbp=10_000.0,
            remaining_months=12,
            monthly_payment_gbp=20.0,
        ),
        MARKET,
        n_paths=N_PATHS,
        months=3,
        seed=7,
        per_path=True,
    )

    assert result.per_path is not None
    np.testing.assert_allclose(
        result.per_path.total_wealth,
        result.per_path.accessible_savings + result.per_path.pension + result.per_path.home_equity,
    )
