"""Tests for household state and the monthly ledger."""

import dataclasses

import numpy as np
import pytest

from household_planner.ledger import (
    ISA,
    Growth,
    HouseholdState,
    Ledger,
    Mortgage,
    Outflow,
    channel_total,
)


def _state() -> HouseholdState:
    """Return a two-path household with invented balances."""
    mortgage = Mortgage(
        balance=np.full(2, 100_000.0),
        rate=np.full(2, 0.04),
        remaining_months=np.full(2, 240.0),
        payment=np.full(2, 600.0),
    )
    return HouseholdState(
        2,
        cash=1_000.0,
        pensions={"primary": 5_000.0, "partner": 3_000.0},
        mortgage=mortgage,
        home_value=200_000.0,
    )


def test_ledger_has_design_channels() -> None:
    """Check that the ledger has every channel in the life-event design."""
    names = {f.name for f in dataclasses.fields(Ledger)}

    assert names == {
        "net_income",
        "pension_contribution",
        "pension_spillover",
        "outflow",
        "transfer",
        "surplus_saving",
        "facts",
        "reports",
    }


def test_ledger_adds_entries_in_a_channel() -> None:
    """Check that several entries under one key are added together."""
    ledger = Ledger()
    ledger.add_outflow(Outflow.OUTFLOW_GOALS, 100.0)
    ledger.add_outflow(Outflow.OUTFLOW_GOALS, 50.0)

    assert channel_total(ledger.outflow, Outflow.OUTFLOW_GOALS) == 150.0
    assert channel_total(ledger.outflow, Outflow.CHILD) == 0.0


def test_ledger_rejects_unknown_outflow_category() -> None:
    """Check that outflows must use a fixed category."""
    with pytest.raises(ValueError):
        Ledger().add_outflow("holiday", 10.0)


def test_accounts_declare_growth_and_liquidity() -> None:
    """Check that accounts keep their growth rule and only liquid ones count as liquid."""
    state = _state()
    state.declare_account(ISA, Growth.ISA, liquid=True, balance=2_000.0)
    state.declare_account("pot", Growth.CASH_ISA, liquid=True, balance=500.0, before=ISA)
    state.declare_account("child", Growth.ISA, liquid=False, balance=700.0)
    state.declare_account("reserve", Growth.NONE, liquid=True)

    assert list(state.accounts) == ["pot", ISA, "child", "reserve"]
    assert state.account("reserve").growth is Growth.NONE
    np.testing.assert_array_equal(state.liquid_wealth(), [3_500.0, 3_500.0])
    np.testing.assert_array_equal(state.home_equity(), [100_000.0, 100_000.0])


def test_declaring_an_account_twice_fails() -> None:
    """Check that account names are unique."""
    state = _state()
    state.declare_account(ISA, Growth.ISA, liquid=True)

    with pytest.raises(ValueError, match="already declared"):
        state.declare_account(ISA, Growth.ISA, liquid=True)


def test_pensions_are_held_per_member() -> None:
    """Check that each member has a pension and the total adds them."""
    state = _state()

    assert state.members == ("primary", "partner")
    np.testing.assert_array_equal(state.pensions["partner"], [3_000.0, 3_000.0])
    np.testing.assert_array_equal(state.total_pension(), [8_000.0, 8_000.0])


def test_pay_down_mortgage_uses_pot_then_isa_and_sweeps() -> None:
    """Check that the paydown takes from the pot first and moves the rest of it to the ISA."""
    state = _state()
    pot = state.declare_account("pot", Growth.CASH_ISA, liquid=True, balance=4_000.0)
    isa = state.declare_account(ISA, Growth.ISA, liquid=True, balance=10_000.0)

    state.pay_down_mortgage(np.array([1_000.0, 6_000.0]), "pot")

    np.testing.assert_array_equal(state.mortgage.balance, [99_000.0, 94_000.0])
    np.testing.assert_array_equal(pot.balance, [0.0, 0.0])
    np.testing.assert_array_equal(isa.balance, [13_000.0, 8_000.0])
