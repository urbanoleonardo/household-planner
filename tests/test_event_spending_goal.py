"""Tests for spending items and savings pots."""

from types import SimpleNamespace

import numpy as np

from household_planner.config import (
    EmergencyFundConfig,
    GrowthSetting,
    SavingsPot,
    SpendingItem,
)
from household_planner.draws import DrawSource
from household_planner.events.base import MonthContext, Phase
from household_planner.ledger import (
    ISA,
    Growth,
    HouseholdState,
    Ledger,
    Mortgage,
    Outflow,
    channel_total,
)
from household_planner.settlement import settle
from household_planner.spending import SavingsPotRun, SpendingItemRun, goal_name

HORIZON = 24
EMERGENCY = EmergencyFundConfig(0.0, 0.0, 0, 0.0)
FLAT = GrowthSetting("fixed", 0.0)


class _NoReturns:
    """Stand-in for `Macro` with no returns."""

    def isa_return(self) -> np.ndarray:
        return np.zeros(1)

    def pension_return(self) -> np.ndarray:
        return np.zeros(1)


def _item(item_id: str, monthly: float, end: int | None = None) -> SpendingItem:
    """Return a spending item with no growth."""
    return SpendingItem(item_id, item_id, monthly, FLAT, end)


def _pot(
    pot_id: str, monthly: float, target: float, start: int | None = None, end: int | None = None
) -> SavingsPot:
    """Return a savings pot with no growth."""
    return SavingsPot(pot_id, pot_id, monthly, target, start, end)


def _simulate(
    *goals: SpendingItem | SavingsPot, income: float = 0.0
) -> tuple[HouseholdState, list[Ledger]]:
    """Run items and pots for the horizon and return the state and each month's ledger."""
    zero = np.zeros(1)
    state = HouseholdState(1, 0.0, {"primary": 0.0}, Mortgage(zero, zero, zero, zero), 0.0)
    state.declare_account(ISA, Growth.ISA, liquid=True)
    draws = DrawSource(1, 1)
    bound = []
    for goal in goals:
        if isinstance(goal, SpendingItem):
            bound.append(SpendingItemRun(goal, draws))
        else:
            account = state.declare_account(
                goal_name(goal.id), Growth.NONE, liquid=True, cap=goal.target_gbp
            )
            bound.append(SavingsPotRun(goal, account, draws))
    ledgers = []
    for month in range(HORIZON):
        draws.set_month(month)
        ledger = Ledger()
        ledger.add_income("primary", income)
        context = MonthContext(month, SimpleNamespace(ledger=ledger, inflation=None))
        for goal in bound:
            goal.step(Phase.SPENDING, context)
            goal.step(Phase.SAVING, context)
        settle(state, ledger, month, np.ones(1), EMERGENCY, _NoReturns(), 0.0)
        ledgers.append(ledger)
    return state, ledgers


def test_holiday_item_example() -> None:
    """Check that the holiday item spends 150 in months 0 to 5 and nothing after."""
    _, ledgers = _simulate(_item("holiday", 150.0, end=6))

    spent = [channel_total(ledger.outflow, Outflow.OUTFLOW_GOALS) for ledger in ledgers]
    assert spent[:6] == [150.0] * 6
    assert sum(spent) == 900.0
    assert all(amount == 0.0 for amount in spent[6:])


def test_spending_items_share_one_category() -> None:
    """Check that spending items are recorded together in the outflow goals category."""
    _, ledgers = _simulate(_item("a", 100.0), _item("b", 50.0))

    assert ledgers[0].outflow == {Outflow.OUTFLOW_GOALS: [100.0, 50.0]}


def test_savings_pot_example() -> None:
    """Check that the savings pot adds 500 a month for 8 months and stops at 4,000."""
    state, ledgers = _simulate(_pot("savings_pot", 500.0, 4_000.0), income=1_000.0)

    name = "spending_goal:savings_pot"
    added = [float(channel_total(ledger.surplus_saving, name)[0]) for ledger in ledgers]
    assert added[:8] == [500.0] * 8
    assert all(amount == 0.0 for amount in added[8:])
    np.testing.assert_array_equal(state.account(name).balance, [4_000.0])


def test_each_pot_has_its_own_liquid_account() -> None:
    """Check that two pots fill separate liquid accounts with no growth."""
    state, _ = _simulate(_pot("a", 100.0, 300.0), _pot("b", 50.0, 200.0), income=500.0)

    for name, target in (("spending_goal:a", 300.0), ("spending_goal:b", 200.0)):
        account = state.account(name)
        assert account.growth is Growth.NONE and account.liquid
        np.testing.assert_array_equal(account.balance, [target])


def test_pot_waits_for_its_start_month() -> None:
    """Check that a pot with a later start saves nothing before that month."""
    _, ledgers = _simulate(_pot("later", 100.0, 200.0, start=2), income=500.0)

    name = goal_name("later")
    added = [
        float(np.asarray(channel_total(ledger.surplus_saving, name)).reshape(-1)[0])
        for ledger in ledgers
    ]
    assert added[:2] == [0.0, 0.0]
    assert added[2:4] == [100.0, 100.0]
