"""Tests for home equity in total wealth."""

import numpy as np

from household_planner.config import DEFAULT_CONFIG_FOLDER, EmergencyFundConfig, load_market_priors
from household_planner.engine import run_simulation
from household_planner.events.scenario import load_scenarios
from household_planner.ledger import ISA, Growth, HouseholdState, Ledger, Mortgage, Outflow
from household_planner.monthly import MonthlyRecorder
from household_planner.result import OutputBasis
from household_planner.settlement import settle
from household_planner.trace import MonthTrace
from tests.example_fixture import EARLIER_EXAMPLE

SCENARIO = load_scenarios(EARLIER_EXAMPLE)[0]
MARKET = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
N_PATHS = 8
EMERGENCY = EmergencyFundConfig(
    initial_target_gbp=1_000.0,
    later_target_gbp=2_000.0,
    switch_month=12,
    cash_stress_threshold_gbp=100.0,
)


class _NoReturns:
    """Stand-in for `Macro` with no investment return."""

    def isa_return(self) -> np.ndarray:
        return np.zeros(1)

    def pension_return(self) -> np.ndarray:
        return np.zeros(1)


def _mortgage_state(
    home_value: float, balance: float, *, owns_home: bool = True, n_paths: int = 1
) -> HouseholdState:
    """Return a household with an invented home and mortgage."""
    mortgage = Mortgage(
        balance=np.full(n_paths, balance),
        rate=np.full(n_paths, 0.045),
        remaining_months=np.full(n_paths, 300.0),
        payment=np.full(n_paths, 1_778.66),
    )
    return HouseholdState(
        n_paths,
        cash=1_000.0,
        pensions={"primary": 0.0},
        mortgage=mortgage,
        home_value=home_value,
        owns_home=owns_home,
    )


def test_equity_is_home_value_minus_the_mortgage() -> None:
    """Check that equity is market value minus the mortgage, and can be negative."""
    owned = _mortgage_state(400_000.0, 319_421.34)
    underwater = _mortgage_state(300_000.0, 320_000.0)
    rent = _mortgage_state(400_000.0, 320_000.0, owns_home=False)

    np.testing.assert_allclose(owned.home_equity(), [80_578.66])
    np.testing.assert_allclose(underwater.home_equity(), [-20_000.0])
    np.testing.assert_array_equal(rent.home_equity(), [0.0])


def test_monthly_home_equity_is_in_todays_money() -> None:
    """Check that monthly home equity is deflated, while home value stays in future pounds."""
    state = _mortgage_state(200_000.0, 80_000.0)
    recorder = MonthlyRecorder()
    recorder.record(state, np.array([2.0]), Ledger())
    metrics = recorder.metrics()

    assert metrics["home_equity"].basis is OutputBasis.TODAYS_MONEY
    assert metrics["home_equity"].p50[0] == 60_000
    assert metrics["home_value"].p50[0] == 200_000
    assert metrics["total_wealth"].p50[0] == round(
        float(state.liquid_wealth()[0] / 2.0 + state.home_equity()[0] / 2.0)
    )


def test_a_shortfall_does_not_spend_home_equity() -> None:
    """Check that settlement covers a shortfall from cash and savings, not from equity."""
    state = _mortgage_state(400_000.0, 320_000.0)
    state.cash = np.array([50.0])
    state.declare_account(ISA, Growth.ISA, liquid=True, balance=20.0)
    ledger = Ledger()
    ledger.add_outflow(Outflow.BILLS, 200.0)
    equity_before = state.home_equity().copy()
    home_before = state.home_value.copy()
    balance_before = state.mortgage.balance.copy()

    settle(state, ledger, 0, np.ones(1), EMERGENCY, _NoReturns(), 0.0)

    np.testing.assert_array_equal(state.home_equity(), equity_before)
    np.testing.assert_array_equal(state.home_value, home_before)
    np.testing.assert_array_equal(state.mortgage.balance, balance_before)
    np.testing.assert_allclose(state.cash, [0.0])
    np.testing.assert_allclose(state.account(ISA).balance, [0.0])


def test_example_month_counts_equity_in_todays_money() -> None:
    """Check the synthetic mortgage month: equity is value minus the loan, in today's money."""
    traces: list[MonthTrace] = []
    result = run_simulation(
        SCENARIO,
        MARKET,
        n_paths=N_PATHS,
        months=1,
        seed=7,
        monthly=True,
        per_path=True,
        trace=traces.append,
    )
    month = traces[0]
    equity = month.closing["home_value"] - month.closing["mortgage"]
    equity_today = equity / month.cpi_cum

    assert np.all(np.isfinite(month.closing["home_value"]))
    assert np.all(month.closing["home_value"] > 0.0)
    np.testing.assert_allclose(equity, month.closing["home_value"] - month.closing["mortgage"])
    assert result.monthly is not None
    assert result.monthly["home_equity"].p50[0] == round(float(np.median(equity_today)))
    assert result.per_path is not None
    np.testing.assert_allclose(result.per_path.home_equity, equity_today)
