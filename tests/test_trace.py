"""Tests for the per-future monthly ledger trace, on synthetic inputs."""

import gc
import itertools
import weakref
from dataclasses import fields, replace
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from household_planner.config import DEFAULT_CONFIG_FOLDER, ConfigError, load_market_priors
from household_planner.engine import run_simulation
from household_planner.events.housing import LTV_POT
from household_planner.events.scenario import ResolvedScenario, load_scenarios
from household_planner.ledger import ISA, Growth, HouseholdState, Ledger, Mortgage, Outflow
from household_planner.result import SimulationResult
from household_planner.settlement import settle
from household_planner.trace import (
    CASH,
    HOME_VALUE,
    MORTGAGE,
    SPILLOVER,
    MonthTrace,
    Tracer,
    account_key,
    member_key,
    pension_key,
)
from tests.example_fixture import EARLIER_EXAMPLE

SCENARIOS = load_scenarios(EARLIER_EXAMPLE)
SCENARIO = SCENARIOS[0]
MARKET = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
ISA_KEY = account_key(ISA)
POT_KEY = account_key(LTV_POT)
MAPS = [
    f.name
    for f in fields(MonthTrace)
    if f.name not in ("month", "cpi_cum", "transfers", "purchase_cash", "purchase_loan")
]


def _run(scenario: ResolvedScenario = SCENARIO, **settings: Any) -> SimulationResult:
    options = {"n_paths": 20, "months": 30, "seed": 7, "per_path": True} | settings
    return run_simulation(scenario, MARKET, **options)


def _traced(scenario: ResolvedScenario = SCENARIO, **settings: Any) -> list[MonthTrace]:
    months: list[MonthTrace] = []
    _run(scenario, trace=months.append, **settings)
    return months


def _assert_reconciles(trace: MonthTrace) -> None:
    for name, expected in trace.expected_closing().items():
        np.testing.assert_allclose(expected, trace.closing[name], rtol=0.0, atol=1e-6)


def _moved(trace: MonthTrace, source: str, target: str) -> np.ndarray:
    amounts = [t.amount for t in trace.transfers if (t.source, t.target) == (source, target)]
    return sum(amounts, np.zeros_like(trace.cpi_cum))


def _household(**changes: Any) -> ResolvedScenario:
    return replace(SCENARIO, household=replace(SCENARIO.household, **changes))


def _with_remortgage(**changes: Any) -> ResolvedScenario:
    remortgage = SCENARIO.household.mortgage.remortgage
    assert remortgage is not None
    if "offset_months" in changes:
        changes["fixed_until"] = changes.pop("offset_months")
    mortgage = replace(SCENARIO.household.mortgage, remortgage=replace(remortgage, **changes))
    return replace(SCENARIO, household=replace(SCENARIO.household, mortgage=mortgage))


class _Returns:
    """Stand-in for `Macro` with fixed monthly returns."""

    def __init__(self, isa: float, pension: float) -> None:
        self._isa, self._pension = np.array([isa]), np.array([pension])

    def isa_return(self) -> np.ndarray:
        return self._isa

    def pension_return(self) -> np.ndarray:
        return self._pension


def _state(cash: float = 1_000.0) -> HouseholdState:
    zero = np.zeros(1)
    state = HouseholdState(1, cash, {"primary": 2_000.0}, Mortgage(zero, zero, zero, zero), 0.0)
    state.declare_account(ISA, Growth.ISA, liquid=True, balance=1_000.0)
    return state


def _settle(state: HouseholdState, ledger: Ledger, returns: _Returns) -> MonthTrace:
    months: list[MonthTrace] = []
    tracer = Tracer(state, months.append)
    tracer.open(0)
    emergency = replace(SCENARIO.household.emergency_fund, initial_target_gbp=1_500.0)
    settle(state, ledger, 0, np.ones(1), emergency, returns, 0.01, tracer)
    tracer.close(ledger, np.ones(1))
    _assert_reconciles(months[0])
    return months[0]


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.name)
def test_every_month_reconciles_on_every_path(scenario: ResolvedScenario) -> None:
    """Check that flows rebuild each closing balance and each month opens where the last closed."""
    months = _traced(scenario, months=120)

    assert [trace.month for trace in months] == list(range(120))
    for before, after in itertools.pairwise(months):
        for name, values in before.closing.items():
            np.testing.assert_array_equal(after.opening[name], values)
    for trace in months:
        _assert_reconciles(trace)
        for field in MAPS:
            assert all(values.shape == (20,) for values in getattr(trace, field).values())
        assert trace.purchase_cash.shape == (20,)
        assert trace.purchase_loan.shape == (20,)


def test_purchase_month_keeps_the_cash_mortgage_payment() -> None:
    """Check that a purchase month records only that month's cash mortgage payment."""
    months = _traced(months=120)
    purchase = months[108]

    np.testing.assert_allclose(purchase.repayments[MORTGAGE], purchase.outflows[Outflow.MORTGAGE])
    assert np.all(purchase.outflows[Outflow.MORTGAGE] >= 0.0)
    assert np.all(purchase.repayments[MORTGAGE] >= 0.0)
    _assert_reconciles(purchase)


def test_purchase_month_keeps_spillover_and_dropped_mortgage() -> None:
    """Check that a purchase records cash and the new loan outside spillover and dropped amounts."""
    months = _traced(months=120)
    purchase = months[108]

    np.testing.assert_array_equal(purchase.income[SPILLOVER], np.zeros(20))
    np.testing.assert_array_equal(purchase.dropped[MORTGAGE], np.zeros(20))
    assert np.any(purchase.purchase_cash != 0.0)
    assert np.any(purchase.purchase_loan != 0.0)
    np.testing.assert_array_equal(months[107].purchase_cash, np.zeros(20))
    np.testing.assert_array_equal(months[107].purchase_loan, np.zeros(20))
    _assert_reconciles(purchase)


def test_trace_is_optional_and_deterministic() -> None:
    """Check that tracing leaves the results unchanged and repeats under the same seed."""
    settings = {"monthly": True, "market_paths": "paths"}
    first: list[MonthTrace] = []

    assert _run(trace=first.append, **settings) == _run(**settings)
    for a, b in zip(first, _traced(**settings), strict=True):
        for field in MAPS:
            for name, values in getattr(a, field).items():
                np.testing.assert_array_equal(values, getattr(b, field)[name])
        for x, y in zip(a.transfers, b.transfers, strict=True):
            assert (x.source, x.target) == (y.source, y.target)
            np.testing.assert_array_equal(x.amount, y.amount)


def test_last_month_matches_the_final_results() -> None:
    """Check that the last closing balances agree with each future's final results."""
    months: list[MonthTrace] = []
    result = _run(trace=months.append)
    last = months[-1]
    pensions = sum(last.closing[pension_key(m.id)] for m in SCENARIO.household.members)

    kept = 1.0 - SCENARIO.household.pension_tax_rate
    np.testing.assert_allclose(pensions * kept / last.cpi_cum, result.per_path.pension)
    np.testing.assert_allclose(
        last.closing[account_key("child:child_1")] / last.cpi_cum, result.per_path.child_savings
    )
    assert months[0].opening[CASH][0] == SCENARIO.household.starting_balances.cash_gbp


def test_months_are_released_as_they_are_processed() -> None:
    """Check that the run keeps no earlier month and that traces are read-only."""
    seen: list[weakref.ref[MonthTrace]] = []

    def process(trace: MonthTrace) -> None:
        gc.collect()
        assert all(ref() is None for ref in seen)
        with pytest.raises(ValueError, match="read-only"):
            trace.closing[CASH][0] = 0.0
        seen.append(weakref.ref(trace))

    # Leave objects from earlier tests out of each collection.
    gc.collect()
    gc.freeze()
    try:
        _run(months=5, trace=process)
    finally:
        gc.unfreeze()

    assert len(seen) == 5


def test_trace_must_be_callable() -> None:
    """Check that a trace setting that cannot be called is refused."""
    with pytest.raises(ConfigError, match="trace"):
        _run(trace=True)


def test_settlement_flows_are_recorded() -> None:
    """Check income, outflows, transfers, contributions, and returns of one settled month."""
    state = _state()
    state.declare_account("pot", Growth.CASH_ISA, liquid=True, balance=500.0)
    state.declare_account("goal", Growth.NONE, liquid=True, balance=100.0)
    ledger = Ledger()
    ledger.add_income("primary", 3_000.0)
    ledger.add_spillover(100.0)
    ledger.add_outflow(Outflow.BILLS, 800.0)
    ledger.add_transfer("pot", 200.0)
    ledger.add_surplus_saving("goal", 100.0)
    ledger.add_pension("primary", 300.0)

    trace = _settle(state, ledger, _Returns(0.1, -0.05))
    pot, goal, pension = account_key("pot"), account_key("goal"), pension_key("primary")

    assert trace.income[member_key("primary")][0] == 3_000.0
    assert trace.income[SPILLOVER][0] == 100.0
    assert trace.outflows["bills"][0] == 800.0
    assert _moved(trace, CASH, pot)[0] == 200.0
    assert _moved(trace, CASH, goal)[0] == 100.0
    assert _moved(trace, CASH, ISA_KEY)[0] == 1_500.0
    assert trace.contributions[pension][0] == 300.0
    np.testing.assert_allclose(
        [trace.returns[k][0] for k in (ISA_KEY, pot, goal, pension)], [100.0, 5.0, 0.0, -100.0]
    )
    assert not any(values.any() for values in trace.dropped.values())
    assert trace.closing[CASH][0] == 1_000.0 + 3_100.0 - 800.0 - 1_800.0
    np.testing.assert_allclose(trace.closing[ISA_KEY], [1_000.0 + 100.0 + 1_500.0])


def test_floors_and_caps_are_recorded() -> None:
    """Check that amounts absorbed by floors and removed by caps are recorded."""
    state = _state(cash=100.0)
    state.declare_account("goal", Growth.NONE, liquid=True, balance=900.0, cap=1_000.0)
    ledger = Ledger()
    ledger.add_outflow(Outflow.LIVING, 400.0)
    ledger.add_transfer("goal", 250.0)

    trace = _settle(state, ledger, _Returns(-1.5, -1.2))

    np.testing.assert_allclose(trace.dropped[CASH], [0.0])
    np.testing.assert_allclose(_moved(trace, account_key("goal"), CASH), [550.0])
    np.testing.assert_allclose(trace.dropped[account_key("goal")], [0.0])
    np.testing.assert_allclose(trace.dropped[ISA_KEY], [500.0])
    np.testing.assert_allclose(trace.dropped[pension_key("primary")], [400.0])


def test_fitted_pension_returns_are_recorded() -> None:
    """Check that a member's own pension return is the one recorded."""
    returns = _Returns(0.0, 0.5)
    returns.investments = SimpleNamespace(pension_return=lambda member: np.array([0.02]))
    ledger = Ledger()
    ledger.add_pension("primary", 100.0)

    trace = _settle(_state(), ledger, returns)

    np.testing.assert_allclose(trace.returns[pension_key("primary")], [40.0])


def test_mortgage_paydown_is_recorded() -> None:
    """Check the lump sum paid from the pot and the ISA and the sweep of the pot."""
    scenario = _with_remortgage(ltv_mode="lump_always", target_ltv=0.5, offset_months=3)
    months = _traced(scenario, months=5)
    remortgage = months[3]

    assert np.all(_moved(remortgage, POT_KEY, MORTGAGE) > 0)
    assert np.all(_moved(remortgage, ISA_KEY, MORTGAGE) > 0)
    np.testing.assert_array_equal(remortgage.closing[POT_KEY], 0.0)
    assert np.any(remortgage.returns[HOME_VALUE] != 0)
    for trace in months:
        _assert_reconciles(trace)

    swept = _traced(_with_remortgage(target_ltv=1.0, offset_months=3), months=4)[3]
    np.testing.assert_allclose(_moved(swept, POT_KEY, ISA_KEY), swept.opening[POT_KEY])
    _assert_reconciles(swept)


@pytest.mark.parametrize("payment", [0.0, 1e6])
def test_mortgage_floors_are_recorded(payment: float) -> None:
    """Check that unpaid interest is recorded and a payoff month charges only what is owed."""
    mortgage = replace(SCENARIO.household.mortgage, monthly_payment_gbp=payment)
    trace = _traced(_household(mortgage=mortgage), months=1)[0]
    interest = mortgage.current_balance_gbp * mortgage.initial_rate / 12.0
    owed = mortgage.current_balance_gbp + interest
    charged = min(payment, owed)

    np.testing.assert_allclose(trace.returns[MORTGAGE], interest)
    np.testing.assert_allclose(trace.repayments[MORTGAGE], charged)
    np.testing.assert_allclose(trace.dropped[MORTGAGE], 0.0)
    if payment == 0.0:
        np.testing.assert_allclose(trace.closing[MORTGAGE], mortgage.current_balance_gbp + interest)
    _assert_reconciles(trace)


def test_stressed_run_reconciles() -> None:
    """Check reconciliation when cash runs out and investments are wiped out."""
    crash = np.full((30, 20), -1.1)
    months = _traced(supplied_paths={"isa_return": crash, "pension_return": crash})

    assert any(np.any(trace.dropped[ISA_KEY] > 0) for trace in months)
    for trace in months:
        _assert_reconciles(trace)
