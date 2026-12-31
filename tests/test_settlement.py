"""Tests for monthly settlement."""

import numpy as np
import pytest

from household_planner.config import EmergencyFundConfig
from household_planner.ledger import ISA, Growth, HouseholdState, Ledger, Mortgage, Outflow
from household_planner.settlement import settle

EMERGENCY = EmergencyFundConfig(
    initial_target_gbp=1_000.0,
    later_target_gbp=2_000.0,
    switch_month=12,
    cash_stress_threshold_gbp=100.0,
)


class _FixedReturns:
    """Stand-in for `Macro` with fixed monthly returns."""

    def __init__(self, isa: float = 0.0, pension: float = 0.0) -> None:
        self.isa = isa
        self.pension = pension

    def isa_return(self) -> np.ndarray:
        return np.array([self.isa])

    def pension_return(self) -> np.ndarray:
        return np.array([self.pension])


def _state(cash: float = 0.0) -> HouseholdState:
    """Return a one-path household with an ISA and two members."""
    zero = np.zeros(1)
    state = HouseholdState(
        1,
        cash=cash,
        pensions={"primary": 1_000.0, "partner": 500.0},
        mortgage=Mortgage(zero, zero, zero, zero),
        home_value=0.0,
    )
    state.declare_account(ISA, Growth.ISA, liquid=True)
    return state


def _settle(
    state: HouseholdState,
    ledger: Ledger,
    month: int = 0,
    returns: _FixedReturns | None = None,
    cash_isa_rate: float = 0.0,
) -> None:
    """Settle one month with no inflation."""
    settle(state, ledger, month, np.ones(1), EMERGENCY, returns or _FixedReturns(), cash_isa_rate)


def test_cash_above_the_emergency_target_goes_to_the_isa_after_a_purchase() -> None:
    """Check that cash left above the emergency-fund target after a purchase goes to the ISA."""
    state = _state(cash=5_000.0)
    state.bought_new_home[:] = True
    ledger = Ledger()

    _settle(state, ledger)

    np.testing.assert_allclose(state.cash, [1_000.0])
    np.testing.assert_allclose(state.account(ISA).balance, [4_000.0])


def test_cash_above_the_target_stays_when_no_home_was_bought() -> None:
    """Check that cash above the target stays cash when the household has not bought."""
    state = _state(cash=5_000.0)
    ledger = Ledger()

    _settle(state, ledger)

    np.testing.assert_allclose(state.cash, [5_000.0])
    np.testing.assert_allclose(state.account(ISA).balance, [0.0])


def test_surplus_fills_emergency_fund_then_isa() -> None:
    """Check that income less outflows fills cash up to its target and the rest goes to the ISA."""
    state = _state()
    ledger = Ledger()
    ledger.add_income("primary", 2_000.0)
    ledger.add_income("partner", 500.0)
    ledger.add_spillover(100.0)
    ledger.add_outflow(Outflow.BILLS, 600.0)

    _settle(state, ledger)

    np.testing.assert_allclose(state.cash, [1_000.0])
    np.testing.assert_allclose(state.account(ISA).balance, [1_000.0])


def test_later_emergency_target_applies_after_switch() -> None:
    """Check that the later emergency fund target applies from the switch month."""
    state = _state()
    ledger = Ledger()
    ledger.add_income("primary", 3_000.0)

    _settle(state, ledger, month=12)

    np.testing.assert_allclose(state.cash, [2_000.0])


def test_surplus_saving_comes_before_emergency_fund() -> None:
    """Check that surplus savings are taken first and respect the account cap."""
    state = _state()
    reserve = state.declare_account("reserve", Growth.NONE, liquid=True, balance=900.0, cap=1_000.0)
    ledger = Ledger()
    ledger.add_income("primary", 1_000.0)
    ledger.add_surplus_saving("reserve", 200.0)

    _settle(state, ledger)

    np.testing.assert_allclose(reserve.balance, [1_000.0])
    np.testing.assert_allclose(state.cash, [800.0])


def test_shortfall_drains_cash_and_records_stress() -> None:
    """Check that a shortfall reduces cash, stops at zero, and records cash stress."""
    state = _state(cash=300.0)
    ledger = Ledger()
    ledger.add_outflow(Outflow.LIVING, 500.0)

    _settle(state, ledger)

    np.testing.assert_allclose(state.cash, [0.0])
    assert state.cash_stress.all()


def test_shortfall_draws_savings_pots_then_isa() -> None:
    """Check that a cash shortfall spends savings pots in order, then the ISA."""
    state = _state(cash=100.0)
    first = state.declare_account("first", Growth.NONE, liquid=True, balance=200.0)
    second = state.declare_account("second", Growth.NONE, liquid=True, balance=50.0)
    state.account(ISA).balance[:] = 1_000.0
    remortgage = state.declare_account("ltv_pot", Growth.CASH_ISA, liquid=True, balance=1_000.0)
    child = state.declare_account("child", Growth.ISA, liquid=False, balance=500.0)
    ledger = Ledger()
    ledger.add_outflow(Outflow.LIVING, 400.0)

    _settle(state, ledger)

    np.testing.assert_allclose(state.cash, [0.0])
    np.testing.assert_allclose(first.balance, [0.0])
    np.testing.assert_allclose(second.balance, [0.0])
    np.testing.assert_allclose(state.account(ISA).balance, [950.0])
    np.testing.assert_allclose(remortgage.balance, [1_000.0])
    np.testing.assert_allclose(child.balance, [500.0])
    np.testing.assert_allclose(state.pensions["primary"], [1_000.0])
    np.testing.assert_allclose(state.pensions["partner"], [500.0])
    assert not state.cash_stress.any()


def test_cash_stress_waits_until_allowed_savings_are_gone() -> None:
    """Check that cash stress is marked only when savings pots and the ISA are also gone."""
    state = _state(cash=0.0)
    state.declare_account("pot", Growth.NONE, liquid=True, balance=0.0)
    state.account(ISA).balance[:] = 100.0
    remortgage = state.declare_account("ltv_pot", Growth.CASH_ISA, liquid=True, balance=1_000.0)
    child = state.declare_account("child", Growth.ISA, liquid=False, balance=500.0)
    ledger = Ledger()
    ledger.add_outflow(Outflow.LIVING, 500.0)

    _settle(state, ledger)

    np.testing.assert_allclose(state.cash, [0.0])
    np.testing.assert_allclose(state.account(ISA).balance, [0.0])
    np.testing.assert_allclose(remortgage.balance, [1_000.0])
    np.testing.assert_allclose(child.balance, [500.0])
    np.testing.assert_allclose(state.pensions["primary"], [1_000.0])
    assert state.cash_stress.all()


def test_cash_below_threshold_without_empty_savings_is_not_stress() -> None:
    """Check that cash below the warning level is not stress while the ISA still holds money."""
    state = _state(cash=80.0)
    state.account(ISA).balance[:] = 1_000.0
    ledger = Ledger()

    _settle(state, ledger)

    np.testing.assert_allclose(state.cash, [80.0])
    np.testing.assert_allclose(state.account(ISA).balance, [1_000.0])
    assert not state.cash_stress.any()


def test_pot_saving_needs_surplus_even_when_cash_remains() -> None:
    """Check that a month with cash and no surplus after transfers does not fill a pot."""
    state = _state(cash=8_000.0)
    pot = state.declare_account("pot", Growth.NONE, liquid=True, balance=0.0, cap=4_000.0)
    reserve = state.declare_account(
        "reserve", Growth.CASH_ISA, liquid=True, balance=0.0, transfer_after=Outflow.MORTGAGE
    )
    ledger = Ledger()
    ledger.add_income("primary", 2_000.0)
    ledger.add_outflow(Outflow.LIVING, 1_500.0)
    ledger.add_transfer("reserve", 500.0)
    ledger.add_surplus_saving("pot", 500.0)

    _settle(state, ledger)

    np.testing.assert_allclose(state.cash, [8_000.0])
    np.testing.assert_allclose(pot.balance, [0.0])
    np.testing.assert_allclose(reserve.balance, [500.0])
    np.testing.assert_allclose(state.account(ISA).balance, [0.0])
    assert not state.cash_stress.any()


def test_shortfall_does_not_fill_a_savings_pot() -> None:
    """Check that a month cash cannot cover does not also add that month's pot saving."""
    state = _state(cash=100.0)
    pot = state.declare_account("pot", Growth.NONE, liquid=True, balance=50.0, cap=1_000.0)
    ledger = Ledger()
    ledger.add_outflow(Outflow.LIVING, 400.0)
    ledger.add_surplus_saving("pot", 200.0)

    _settle(state, ledger)

    np.testing.assert_allclose(state.cash, [0.0])
    np.testing.assert_allclose(pot.balance, [0.0])
    np.testing.assert_allclose(state.account(ISA).balance, [0.0])
    assert state.cash_stress.all()


def test_drawdown_happens_before_growth() -> None:
    """Check that money drawn this month does not earn this month's ISA return."""
    state = _state(cash=0.0)
    state.account(ISA).balance[:] = 1_000.0
    ledger = Ledger()
    ledger.add_outflow(Outflow.LIVING, 200.0)

    _settle(state, ledger, returns=_FixedReturns(isa=0.1))

    np.testing.assert_allclose(state.account(ISA).balance, [880.0])
    np.testing.assert_allclose(state.cash, [0.0])


def test_accounts_grow_by_their_rule_and_receive_transfers() -> None:
    """Check each growth rule and that transfers are paid from income into the account."""
    state = _state()
    pot = state.declare_account("pot", Growth.CASH_ISA, liquid=True, balance=1_000.0)
    child = state.declare_account("child", Growth.ISA, liquid=False, balance=1_000.0)
    flat = state.declare_account("flat", Growth.NONE, liquid=True, balance=1_000.0)
    ledger = Ledger()
    ledger.add_income("primary", 300.0)
    for name in ("pot", "child", "flat"):
        ledger.add_transfer(name, 100.0)

    _settle(state, ledger, returns=_FixedReturns(isa=0.1), cash_isa_rate=0.01)

    np.testing.assert_allclose(pot.balance, [1_110.0])
    np.testing.assert_allclose(child.balance, [1_200.0])
    np.testing.assert_allclose(flat.balance, [1_100.0])
    np.testing.assert_allclose(state.cash, [0.0])


def test_pensions_grow_and_receive_contributions() -> None:
    """Check that each member's pension grows and receives that member's contribution."""
    state = _state()
    ledger = Ledger()
    ledger.add_pension("partner", 50.0)

    _settle(state, ledger, returns=_FixedReturns(pension=0.1))

    np.testing.assert_allclose(state.pensions["primary"], [1_100.0])
    np.testing.assert_allclose(state.pensions["partner"], [600.0])


def test_outflows_are_added_in_fixed_order() -> None:
    """Check that outflows are added in category order whatever order they were recorded in."""
    big = np.array([1e16])
    state = _state()
    state.declare_account("pot", Growth.NONE, liquid=True, transfer_after=Outflow.MORTGAGE)
    ledger = Ledger()
    ledger.add_outflow(Outflow.SHOCK, np.array([-1.0]))
    ledger.add_outflow(Outflow.MORTGAGE, big)
    ledger.add_transfer("pot", -big)

    _settle(state, ledger)

    # The pot is added right after the mortgage, so the small shock is not rounded away.
    np.testing.assert_array_equal(state.cash, [1.0])


@pytest.mark.parametrize("kind", ["member", "account"])
def test_unknown_names_are_rejected(kind: str) -> None:
    """Check that a ledger entry for an unknown member or account raises an error."""
    ledger = Ledger()
    if kind == "member":
        ledger.add_income("guest", 10.0)
    else:
        ledger.add_transfer("missing", 10.0)

    with pytest.raises(ValueError, match=f"No {kind} named"):
        _settle(_state(), ledger)
