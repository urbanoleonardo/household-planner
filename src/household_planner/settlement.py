"""Monthly settlement of the ledger into household balances."""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from household_planner.config import EmergencyFundConfig
from household_planner.ledger import (
    ISA,
    Amount,
    Growth,
    HouseholdState,
    Ledger,
    Outflow,
    channel_total,
    entries_total,
)
from household_planner.macro import Macro

if TYPE_CHECKING:
    from household_planner.trace import Tracer


def _check_ledger(state: HouseholdState, ledger: Ledger) -> None:
    """Raise if the ISA is missing or the ledger names an unknown member or account."""
    state.account(ISA)
    for member in (*ledger.net_income, *ledger.pension_contribution):
        if member not in state.pensions:
            raise ValueError(f"No member named '{member}'.")
    for name in (*ledger.transfer, *ledger.surplus_saving):
        state.account(name)


def _income(state: HouseholdState, ledger: Ledger) -> Amount:
    """Add members' net income in member order, then pension spillover."""
    parts = [channel_total(ledger.net_income, member) for member in state.members]
    parts.append(entries_total(ledger.pension_spillover))
    return entries_total(parts)


def _outflows(state: HouseholdState, ledger: Ledger) -> Amount:
    """Add outflows and transfers in their fixed order."""
    parts: list[Amount] = []
    for category in Outflow:
        if category is Outflow.OUTFLOW_GOALS:
            continue
        amount = channel_total(ledger.outflow, category)
        if category is Outflow.DISCRETIONARY:
            amount = amount + channel_total(ledger.outflow, Outflow.OUTFLOW_GOALS)
        parts.append(amount)
        parts.extend(
            entries_total(ledger.transfer[name])
            for name, account in state.accounts.items()
            if account.transfer_after is category and name in ledger.transfer
        )
    return entries_total(parts)


def _contribution(ledger: Ledger, name: str) -> Amount:
    """Return everything paid into an account this month."""
    return entries_total([*ledger.transfer.get(name, []), *ledger.surplus_saving.get(name, [])])


def settle(
    state: HouseholdState,
    ledger: Ledger,
    month: int,
    cpi_cum: np.ndarray,
    emergency: EmergencyFundConfig,
    macro: Macro,
    cash_isa_rate: float | np.ndarray,
    trace: Tracer | None = None,
) -> None:
    """Apply one month's ledger to the household's balances.

    Surplus first fills surplus savings, then the emergency fund, then the ISA. Each account
    and pension then grows and receives its contributions.

    Args:
        state: Household balances, updated in place.
        ledger: Flows recorded this month.
        month: Month counted from the start of the simulation.
        cpi_cum: Cumulative CPI index.
        emergency: Emergency fund targets and the cash stress threshold.
        macro: Source of this month's ISA and pension returns.
        cash_isa_rate: Monthly cash ISA rate, one value or one per path.
        trace: Optional recorder of the month's growth, surplus, floors, and caps.

    Raises:
        ValueError: If the ledger names an unknown member or account.
    """
    _check_ledger(state, ledger)
    surplus = _income(state, ledger) - _outflows(state, ledger)
    saved = entries_total([entries_total(v) for v in ledger.surplus_saving.values()])

    target = (
        emergency.initial_target_gbp
        if month < emergency.switch_month
        else (emergency.later_target_gbp)
    )
    emergency_cap = target * cpi_cum
    cash = state.cash
    to_cash = np.minimum(np.maximum(surplus - saved, 0.0), np.maximum(0.0, emergency_cap - cash))
    to_isa = np.maximum(surplus - saved - to_cash, 0.0)
    unfloored = cash + to_cash + np.minimum(surplus - saved, 0.0)
    state.cash = np.maximum(0.0, unfloored)
    if trace is not None:
        trace.cash(to_isa, unfloored)

    r_isa = macro.isa_return()
    r_pen = macro.pension_return()

    for name, account in state.accounts.items():
        added = _contribution(ledger, name)
        if name == ISA:
            added = (
                to_isa + added
                if name in ledger.transfer or name in ledger.surplus_saving
                else (to_isa)
            )
        if account.growth is Growth.NONE:
            balance = account.balance + added
        elif account.growth is Growth.CASH_ISA:
            balance = account.balance * (1.0 + cash_isa_rate) + added
        else:
            balance = np.maximum(0.0, account.balance * (1.0 + r_isa) + added)
        if account.cap is not None:
            balance = np.minimum(account.cap, balance)
        if trace is not None:
            trace.account(name, account, account.balance, added, r_isa, cash_isa_rate)
        account.balance = balance

    investments = getattr(macro, "investments", None)
    for member, pension in state.pensions.items():
        added = channel_total(ledger.pension_contribution, member)
        growth = r_pen if investments is None else investments.pension_return(member)
        state.pensions[member] = np.maximum(0.0, pension * (1.0 + growth) + added)
        if trace is not None:
            trace.pension(member, pension, growth, added)

    state.cash_stress |= state.cash < emergency.cash_stress_threshold_gbp
