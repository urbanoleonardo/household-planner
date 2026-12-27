"""Tests for the `spending_goal` primitive."""

from types import SimpleNamespace

import numpy as np
import pytest

from household_planner.config import ConfigError, EmergencyFundConfig
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, MonthContext, Phase, RunContext, Timing
from household_planner.events.spending_goal import SpendingGoalConfig
from household_planner.events.timeline import Timeline, resolve_scenario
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

HORIZON = 24
EMERGENCY = EmergencyFundConfig(0.0, 0.0, 0, 0.0)


class _NoReturns:
    """Stand-in for `Macro` with no returns."""

    def isa_return(self) -> np.ndarray:
        return np.zeros(1)

    def pension_return(self) -> np.ndarray:
        return np.zeros(1)


def _goal(
    event_id: str, kind: str, monthly: float, target: float = 0.0, end: int | None = None
) -> EventConfig:
    """Return a spending goal event."""
    config = SpendingGoalConfig(kind, monthly, target)
    return EventConfig(event_id, "spending_goal", event_id, Timing(0, end), config)


def _simulate(*events: EventConfig, income: float = 0.0) -> tuple[HouseholdState, list[Ledger]]:
    """Run spending goals for the horizon and return the state and each month's ledger."""
    zero = np.zeros(1)
    state = HouseholdState(1, 0.0, {"primary": 0.0}, Mortgage(zero, zero, zero, zero), 0.0)
    state.declare_account(ISA, Growth.ISA, liquid=True)
    view = resolve_scenario(events, HORIZON, "Example", state.members, REGISTRY)
    timeline = Timeline(RunContext(view, 1, SimpleNamespace(household=state)), REGISTRY)
    ledgers = []
    for month in range(HORIZON):
        ledger = Ledger()
        ledger.add_income("primary", income)
        context = MonthContext(month, SimpleNamespace(ledger=ledger))
        timeline.step(Phase.SPENDING, context)
        timeline.step(Phase.SAVING, context)
        settle(state, ledger, month, np.ones(1), EMERGENCY, _NoReturns(), 0.0)
        ledgers.append(ledger)
    return state, ledgers


def test_holiday_outflow_example() -> None:
    """Check that the holiday goal spends 150 in months 0 to 5 and nothing after."""
    _, ledgers = _simulate(_goal("holiday", "outflow", 150.0, end=6))

    spent = [channel_total(ledger.outflow, Outflow.OUTFLOW_GOALS) for ledger in ledgers]
    assert spent[:6] == [150.0] * 6
    assert sum(spent) == 900.0
    assert all(amount == 0.0 for amount in spent[6:])


def test_outflow_goals_share_one_category() -> None:
    """Check that outflow goals are recorded together in the outflow goals category."""
    _, ledgers = _simulate(_goal("a", "outflow", 100.0), _goal("b", "outflow", 50.0))

    assert ledgers[0].outflow == {Outflow.OUTFLOW_GOALS: [100.0, 50.0]}


def test_savings_pot_reserve_example() -> None:
    """Check that the savings pot adds 500 a month for 8 months and stops at 4,000."""
    state, ledgers = _simulate(_goal("savings_pot", "reserve", 500.0, 4_000.0), income=1_000.0)

    name = "spending_goal:savings_pot"
    added = [float(channel_total(ledger.surplus_saving, name)[0]) for ledger in ledgers]
    assert added[:8] == [500.0] * 8
    assert all(amount == 0.0 for amount in added[8:])
    np.testing.assert_array_equal(state.account(name).balance, [4_000.0])


def test_each_reserve_has_its_own_liquid_account() -> None:
    """Check that two reserves fill separate liquid accounts with no growth."""
    state, _ = _simulate(
        _goal("a", "reserve", 100.0, 300.0), _goal("b", "reserve", 50.0, 200.0), income=500.0
    )

    for name, target in (("spending_goal:a", 300.0), ("spending_goal:b", 200.0)):
        account = state.account(name)
        assert account.growth is Growth.NONE and account.liquid
        np.testing.assert_array_equal(account.balance, [target])


@pytest.mark.parametrize(
    ("event", "message"),
    [
        (_goal("a", "gift", 10.0), "config.kind"),
        (_goal("a", "outflow", 10.0, 100.0), "config.target_gbp"),
    ],
)
def test_invalid_goals_are_rejected(event: EventConfig, message: str) -> None:
    """Check that an unknown kind or an outflow target is rejected."""
    with pytest.raises(ConfigError, match=message):
        resolve_scenario((event,), HORIZON, "Example", ("primary",), REGISTRY)
