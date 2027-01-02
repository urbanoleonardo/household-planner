"""Tests for the unpaid balance, following the worked examples of its modeling note."""

from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from household_planner.comparison import (
    compare_results,
    member_results,
    per_path_results,
    unpaid_summary,
)
from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    EmergencyFundConfig,
    load_market_priors,
)
from household_planner.engine import run_simulation
from household_planner.events import REGISTRY, housing
from household_planner.events.base import EventConfig, MonthContext, Phase, RunContext, Timing
from household_planner.events.scenario import ResolvedScenario, load_scenarios
from household_planner.events.timeline import resolve_scenario
from household_planner.jurisdictions.uk import UKJurisdiction
from household_planner.ledger import ISA, Growth, HouseholdState, Ledger, Mortgage, Outflow
from household_planner.macro import Inflation, Macro
from household_planner.monthly import MonthlyRecorder
from household_planner.result import MonthlyRange, SimulationResult, UnpaidSummary
from household_planner.settlement import settle
from household_planner.trace import CASH, UNPAID, MonthTrace, Tracer, account_key
from tests.example_fixture import EARLIER_EXAMPLE

SCENARIO = load_scenarios(EARLIER_EXAMPLE)[0]
MARKET = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
EMERGENCY = EmergencyFundConfig(10_000.0, 10_000.0, 0, 100.0)
NO_RETURNS = cast(
    Macro, SimpleNamespace(isa_return=lambda: np.zeros(1), pension_return=lambda: np.zeros(1))
)


def _state(
    cash: float = 0.0,
    isa: float = 0.0,
    unpaid: float = 0.0,
    pension: float = 0.0,
    home: float = 0.0,
    n_paths: int = 1,
) -> HouseholdState:
    """Return a two-adult household with an ISA."""
    state = HouseholdState(
        n_paths, cash, {"a": pension, "b": pension}, Mortgage.absent(n_paths), home
    )
    state.declare_account(ISA, Growth.ISA, liquid=True, balance=isa)
    state.unpaid[:] = unpaid
    state.ever_unpaid[:] = unpaid > 0.0
    return state


def _ledger(income: float, spending: float) -> Ledger:
    ledger = Ledger()
    ledger.add_income("a", income)
    ledger.add_outflow(Outflow.LIVING, spending)
    return ledger


def _settle(state: HouseholdState, ledger: Ledger, tracer: Tracer | None = None) -> None:
    settle(state, ledger, 0, np.ones(state.n_paths), EMERGENCY, NO_RETURNS, 0.0, tracer)


def _wealth(state: HouseholdState) -> np.ndarray:
    return per_path_results(state, np.ones(state.n_paths), 1, 12).total_wealth


def test_shortfall_is_carried() -> None:
    state = _state(isa=100.0)
    state.declare_account("pot", Growth.NONE, liquid=True)

    _settle(state, _ledger(0.0, 500.0))

    assert state.account(ISA).balance[0] == 0.0
    assert state.cash[0] == 0.0
    assert state.unpaid[0] == 400.0
    assert state.cash_stress[0]


def test_shortfalls_accumulate_and_separate_spending_levels() -> None:
    lower, higher = _state(), _state()
    for _ in range(12):
        _settle(lower, _ledger(2_000.0, 2_500.0))
        _settle(higher, _ledger(2_000.0, 3_000.0))

    assert (lower.unpaid[0], higher.unpaid[0]) == (6_000.0, 12_000.0)
    assert _wealth(lower)[0] - _wealth(higher)[0] == 6_000.0


@pytest.mark.parametrize(
    ("unpaid", "surplus", "left", "pot", "cash"),
    [(1_000.0, 300.0, 700.0, 0.0, 0.0), (700.0, 1_000.0, 0.0, 200.0, 100.0)],
)
def test_surplus_repays_before_saving(
    unpaid: float, surplus: float, left: float, pot: float, cash: float
) -> None:
    state = _state(unpaid=unpaid)
    account = state.declare_account("pot", Growth.NONE, liquid=True)
    ledger = _ledger(surplus, 0.0)
    ledger.add_surplus_saving("pot", 200.0)

    _settle(state, ledger)

    assert state.unpaid[0] == left
    assert account.balance[0] == pot
    assert state.cash[0] == cash
    assert state.account(ISA).balance[0] == 0.0


def _with_transfer(income: float, spending: float) -> Ledger:
    ledger = _ledger(income, spending)
    ledger.add_transfer("child", 100.0)
    return ledger


def test_transfers_are_skipped_in_the_first_short_month() -> None:
    state = _state(cash=50.0)
    child = state.declare_account("child", Growth.ISA, liquid=False)

    _settle(state, _with_transfer(2_000.0, 2_000.0))

    assert (state.cash[0], state.unpaid[0], child.balance[0]) == (50.0, 0.0, 0.0)
    assert not state.ever_unpaid[0]


def test_transfers_are_skipped_while_in_debt_and_resume() -> None:
    state = _state(unpaid=700.0)
    child = state.declare_account("child", Growth.ISA, liquid=False)

    _settle(state, _with_transfer(3_000.0, 2_000.0))
    assert (state.unpaid[0], state.cash[0], child.balance[0]) == (0.0, 300.0, 0.0)

    _settle(state, _with_transfer(3_000.0, 2_000.0))
    assert (state.cash[0], child.balance[0]) == (1_200.0, 100.0)


def test_transfers_are_decided_on_each_path() -> None:
    state = _state(n_paths=2)
    state.cash[:] = [100.0, 99.0]
    child = state.declare_account("child", Growth.ISA, liquid=False)

    _settle(state, _with_transfer(2_000.0, 2_000.0))

    np.testing.assert_array_equal(child.balance, [100.0, 0.0])
    np.testing.assert_array_equal(state.cash, [0.0, 99.0])


def test_household_never_short_is_unchanged() -> None:
    state = _state(cash=500.0, isa=1_000.0)
    child = state.declare_account("child", Growth.ISA, liquid=False)

    _settle(state, _with_transfer(1_000.0, 1_600.0))

    assert (state.cash[0], state.account(ISA).balance[0], child.balance[0]) == (0.0, 800.0, 100.0)
    assert unpaid_summary(state, np.ones(1)) == UnpaidSummary(0, 0, 0, 0.0, 0.0)


@pytest.mark.parametrize(
    ("pots", "isa", "spending"),
    [
        ((134.90,), 1_000.0, 467.31),
        ((396.76, 809.59, 372.88), 0.0, 1_256.72),
    ],
    ids=["pot-then-isa", "several-pots"],
)
def test_covered_draw_leaves_no_rounding_balance(
    pots: tuple[float, ...], isa: float, spending: float
) -> None:
    state = _state(isa=isa)
    for index, balance in enumerate(pots):
        state.declare_account(f"pot{index}", Growth.NONE, liquid=True, balance=balance)
    child = state.declare_account("child", Growth.ISA, liquid=False)
    months: list[MonthTrace] = []
    tracer = Tracer(state, months.append)
    tracer.open(0)
    ledger = _ledger(0.0, spending)

    _settle(state, ledger, tracer)
    tracer.close(ledger, np.ones(1))

    assert state.account("pot0").balance[0] == 0.0
    assert state.unpaid[0] == 0.0
    assert not state.ever_unpaid[0]
    _assert_reconciles(months[0])
    _settle(state, _with_transfer(3_000.0, 2_000.0))
    assert child.balance[0] == 100.0


def test_rounding_residue_does_not_skip_transfers() -> None:
    state = _state(cash=100.0 - 1e-12)
    child = state.declare_account("child", Growth.ISA, liquid=False)

    _settle(state, _with_transfer(2_000.0, 2_000.0))

    assert child.balance[0] == 100.0
    assert state.unpaid[0] == 0.0
    assert not state.ever_unpaid[0]


def _buy(
    state: HouseholdState, monkeypatch: pytest.MonkeyPatch, tracer: Tracer | None = None
) -> float:
    """Try a purchase needing £70,000.00 with a £15,000.00 reserve. Return usable savings."""
    seen: list[float] = []

    def loan(price: np.ndarray, *_: Any) -> tuple[np.ndarray, np.ndarray]:
        return np.full_like(price, 290_000.0), np.full_like(price, 0.04)

    def solve(max_loan: float, usable: float, *_: Any) -> float:
        seen.append(usable)
        return max_loan + usable

    monkeypatch.setattr(housing, "purchase_loan", loan)
    monkeypatch.setattr(housing, "solve_max_house", solve)
    # A £60,000.00 deposit, £2,500.00 of fees, and £7,500.00 of tax.
    config = housing.NewHomeConfig(
        price_gbp=350_000.0,
        contingency_gbp=15_000.0,
        max_monthly_mortgage_gbp=2_000.0,
        mortgage_term_months=300,
        move_fees_gbp=2_500.0,
        earlier_checks=(),
        selling_cost_rate=0.0,
    )
    event = EventConfig("home", "new_home", "Home", Timing(0, None), config)
    view = resolve_scenario((event,), 12, "Example", ("a", "b"), REGISTRY)
    run = SimpleNamespace(
        household=state,
        macro=SimpleNamespace(supplied_paths=None),
        jurisdiction=UKJurisdiction(),
        emergency=EmergencyFundConfig(0.0, 0.0, 0, 0.0),
    )
    instance = housing.NewHomeInstance(view.events[0], RunContext(view, state.n_paths, run))
    zero = np.zeros(state.n_paths)
    month = SimpleNamespace(ledger=Ledger(), inflation=Inflation(zero, zero, zero + 1.0))
    if tracer is not None:
        tracer.before_plans()
    instance.step(Phase.PLANS, MonthContext(0, month))
    if tracer is not None:
        tracer.purchase()
    return seen[0]


def test_purchase_deducts_and_repays_the_balance(monkeypatch: pytest.MonkeyPatch) -> None:
    state = _state(home=100_000.0, n_paths=2)
    state.unpaid[:] = [10_000.0, 20_000.0]

    _buy(state, monkeypatch)

    np.testing.assert_array_equal(state.bought_new_home, [True, False])
    np.testing.assert_allclose(state.cash, [20_000.0, 0.0])
    np.testing.assert_array_equal(state.unpaid, [0.0, 20_000.0])


def test_purchase_covers_a_sale_shortfall_and_the_balance(monkeypatch: pytest.MonkeyPatch) -> None:
    state = _state(isa=100_000.0, unpaid=10_000.0, home=100_000.0)
    state.mortgage.balance[:] = 105_000.0

    _buy(state, monkeypatch)

    assert state.bought_new_home[0]
    assert state.account(ISA).balance[0] == pytest.approx(15_000.0)
    assert state.unpaid[0] == 0.0


def test_budget_deducts_the_balance(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _buy(_state(home=100_000.0, unpaid=10_000.0), monkeypatch) == 75_000.0


def test_total_wealth_subtracts_the_balance() -> None:
    state = _state(unpaid=5_000.0, pension=10_000.0, home=50_000.0)
    recorder = MonthlyRecorder()
    recorder.record(state, np.ones(1), Ledger())
    monthly = recorder.metrics()
    members = member_results(state, np.ones(1), {"a": 0.0, "b": 0.0}, 0.0, 0.0)

    assert _wealth(state)[0] == 65_000.0
    total, unpaid = monthly["total_wealth"], monthly["unpaid"]
    assert isinstance(total, MonthlyRange) and isinstance(unpaid, MonthlyRange)
    assert (total.p50, unpaid.p50) == ((65_000,), (5_000,))
    assert [(m.end_wealth, m.unpaid_share) for m in members] == [(32_500, 2_500)] * 2


def test_balance_is_reported_in_todays_money() -> None:
    state = _state(unpaid=6_000.0)
    cpi = np.array([1.03])

    assert per_path_results(state, cpi, 1, 12).unpaid[0] == pytest.approx(5_825.24, abs=0.005)
    assert unpaid_summary(state, cpi) == UnpaidSummary(5_825, 5_825, 5_825, 100.0, 100.0)


def test_shares_count_past_and_remaining_balances() -> None:
    state = _state(n_paths=4)
    state.ever_unpaid[:2] = True
    state.unpaid[0] = 100.0

    summary = unpaid_summary(state, np.ones(4))

    assert (summary.ever_pct, summary.end_pct, summary.end_p50) == (50.0, 25.0, 0)


def _assert_reconciles(trace: MonthTrace) -> None:
    for name, expected in trace.expected_closing().items():
        np.testing.assert_allclose(expected, trace.closing[name], rtol=0.0, atol=1e-6)


def test_trace_records_the_balance(monkeypatch: pytest.MonkeyPatch) -> None:
    state = _state(home=100_000.0)
    state.declare_account("child", Growth.ISA, liquid=False)
    months: list[MonthTrace] = []
    tracer = Tracer(state, months.append)
    for month, (income, spending) in enumerate([(0.0, 10_000.0), (500.0, 0.0), (0.0, 0.0)]):
        tracer.open(month)
        if month == 2:
            _buy(state, monkeypatch, tracer)
        ledger = _with_transfer(income, spending)
        _settle(state, ledger, tracer)
        tracer.close(ledger, np.ones(1))

    assert [t.closing[UNPAID][0] for t in months] == [10_000.0, 9_500.0, 0.0]
    for trace in months:
        _assert_reconciles(trace)
        assert trace.dropped[CASH][0] == 0.0
    skipped = [t.amount[0] for t in months[0].transfers if t.target == account_key("child")]
    assert skipped == [0.0]


def _spending(amount: float) -> ResolvedScenario:
    household = SCENARIO.household
    spending = replace(household.spending, discretionary_monthly_gbp=amount)
    return replace(SCENARIO, household=replace(household, spending=spending))


def _run(scenario: ResolvedScenario, **settings: Any) -> SimulationResult:
    return run_simulation(
        scenario, MARKET, n_paths=10, months=12, seed=7, per_path=True, **settings
    )


def test_engine_results_agree_on_the_balance() -> None:
    months: list[MonthTrace] = []
    high = _run(_spending(20_000.0), monthly=True, trace=months.append)
    higher = _run(_spending(25_000.0))
    paths, monthly = high.per_path, high.monthly
    assert paths is not None and monthly is not None and high.unpaid is not None

    for trace in months:
        _assert_reconciles(trace)
    assert high.unpaid.ever_pct == high.unpaid.end_pct == 100.0
    assert high.unpaid.end_p50 == round(float(np.median(paths.unpaid)))
    np.testing.assert_allclose(
        paths.total_wealth,
        paths.accessible_savings + paths.pension + paths.home_equity - paths.unpaid,
    )
    total, unpaid = monthly["total_wealth"], monthly["unpaid"]
    assert isinstance(total, MonthlyRange) and isinstance(unpaid, MonthlyRange)
    assert total.p50[-1] == high.end_wealth_p50
    assert unpaid.p50[-1] == high.unpaid.end_p50
    assert compare_results(higher, high)["total_wealth"].p50 < 0
