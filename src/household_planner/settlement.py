"""Monthly settlement of the ledger into household balances."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import numpy as np

from household_planner.config import EmergencyFundConfig
from household_planner.ledger import (
    ISA,
    Account,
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

ROUNDING_GBP = 1e-6
"""Shortfalls up to this many pounds are treated as floating-point rounding."""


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


def _paths(state: HouseholdState, amount: Amount) -> np.ndarray:
    """Return `amount` as one value per path."""
    return np.array(np.broadcast_to(amount, state.cash.shape), dtype=float)


def _fund_surplus_saving(
    state: HouseholdState, ledger: Ledger, surplus: Amount
) -> dict[str, np.ndarray]:
    """Fund each savings pot from whatever surplus remains, in ledger order."""
    remaining = np.maximum(_paths(state, surplus), 0.0)
    funded: dict[str, np.ndarray] = {}
    for name, entries in ledger.surplus_saving.items():
        requested = _paths(state, entries_total(entries))
        take = np.minimum(requested, remaining)
        funded[name] = take
        remaining = remaining - take
    return funded


def _contribution(ledger: Ledger, name: str, funded: dict[str, np.ndarray]) -> Amount:
    """Return the transfer and the funded surplus saving paid into an account this month."""
    parts: list[Amount] = list(ledger.transfer.get(name, []))
    if name in funded:
        parts.append(funded[name])
    return entries_total(parts)


def _is_savings_pot(name: str, account: Account) -> bool:
    """Return whether `account` is a savings pot that a cash shortfall may spend."""
    return account.liquid and name != ISA and account.growth is Growth.NONE


def _draw(account: Account, need: np.ndarray) -> np.ndarray:
    """Take up to `need` from `account` and return the amount drawn on each path."""
    taken = np.minimum(need, np.maximum(account.balance, 0.0))
    account.balance = account.balance - taken
    return taken


def _draw_shortfall(
    state: HouseholdState, need: np.ndarray, trace: Tracer | None
) -> tuple[np.ndarray, np.ndarray]:
    """Spend savings pots, then the ISA, toward a cash shortfall.

    The remortgage pot, pensions, and child savings are left in place.

    Returns:
        The amount drawn and the amount still uncovered on each path.
    """
    remaining = np.maximum(need, 0.0)
    sources = [
        (name, account)
        for name, account in state.accounts.items()
        if _is_savings_pot(name, account)
    ]
    sources.append((ISA, state.account(ISA)))
    drawn = np.zeros_like(remaining)
    for name, account in sources:
        taken = _draw(account, remaining)
        remaining = remaining - taken
        drawn = drawn + taken
        if trace is not None and np.any(taken):
            trace.draw(name, taken)
    return drawn, remaining


def _allowed_savings(state: HouseholdState) -> np.ndarray:
    """Return the savings pots and the ISA added on each path."""
    total = state.account(ISA).balance.copy()
    for name, account in state.accounts.items():
        if _is_savings_pot(name, account):
            total = total + account.balance
    return total


def _skip_unaffordable_transfers(
    state: HouseholdState, ledger: Ledger, income: Amount, surplus: Amount
) -> tuple[Ledger, Amount]:
    """Skip fixed transfers on paths that start in debt or would end the month short.

    Returns:
        The ledger with only the transfers paid, and the month's surplus after them.
    """
    if not ledger.transfer:
        return ledger, surplus
    cover = state.cash + np.maximum(state.account(ISA).balance, 0.0)
    for name, account in state.accounts.items():
        if _is_savings_pot(name, account):
            cover = cover + np.maximum(account.balance, 0.0)
    skip = (state.unpaid > 0.0) | (cover + np.minimum(surplus, 0.0) < -ROUNDING_GBP)
    if not np.any(skip):
        return ledger, surplus
    paid: dict[str, list[Amount]] = {
        name: [np.where(skip, 0.0, amount) for amount in entries]
        for name, entries in ledger.transfer.items()
    }
    ledger = replace(ledger, transfer=paid)
    return ledger, income - _outflows(state, ledger)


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

    Fixed transfers are skipped on paths that start the month with an unpaid balance or that
    would end it short. Surplus first repays the unpaid balance, then fills surplus savings,
    the emergency fund, and the ISA. After a New home purchase, cash above the
    emergency-fund target is saved to the ISA the same way. When cash cannot cover the month,
    savings pots are spent first, then the ISA, and what remains joins the unpaid balance.
    Each account and pension then grows and receives its contributions.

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
    income = _income(state, ledger)
    ledger, surplus = _skip_unaffordable_transfers(
        state, ledger, income, income - _outflows(state, ledger)
    )
    if trace is not None:
        trace.pay_transfers(ledger.transfer)
    repaid = np.minimum(np.maximum(surplus, 0.0), state.unpaid)
    surplus = surplus - repaid
    funded = _fund_surplus_saving(state, ledger, surplus)
    saved = entries_total(list(funded.values()))
    if trace is not None:
        for name, amount in funded.items():
            trace.fund_saving(name, amount)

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
    shortfall = np.maximum(
        0.0, -np.broadcast_to(np.asarray(unfloored, dtype=float), state.cash.shape)
    ).copy()
    drawn, uncovered = _draw_shortfall(state, shortfall, trace)
    state.cash = np.maximum(0.0, unfloored + drawn)
    # The uncovered amount is exactly zero when savings covered the shortfall.
    carried = np.where(uncovered > ROUNDING_GBP, uncovered, np.zeros_like(uncovered))
    state.unpaid = state.unpaid - repaid + carried
    state.ever_unpaid |= state.unpaid > 0.0
    # After a purchase, cash above the emergency-fund target is saved like leftover surplus.
    excess = np.where(state.bought_new_home, np.maximum(0.0, state.cash - emergency_cap), 0.0)
    isa = state.account(ISA)
    if isa.cap is not None:
        excess = np.minimum(excess, np.maximum(0.0, isa.cap - isa.balance))
    state.cash = state.cash - excess
    to_isa = to_isa + excess
    if trace is not None:
        trace.cash(to_isa, carried, repaid)

    r_isa = macro.isa_return()
    r_pen = macro.pension_return()

    for name, account in state.accounts.items():
        added = _contribution(ledger, name, funded)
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

    allowed_gone = _allowed_savings(state) <= 0.0
    state.cash_stress |= (state.cash < emergency.cash_stress_threshold_gbp) & allowed_gone
