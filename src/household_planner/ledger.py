"""Household balances and the monthly ledger of flows between them."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, cast

import numpy as np

from household_planner.config import MortgageState

Amount = np.ndarray | float
"""A per-path amount, or one amount shared by every path."""

ISA = "isa"
"""Name of the account that receives surplus left after the emergency fund."""


class Growth(StrEnum):
    """How an account's balance grows each month."""

    NONE = "none"
    CASH_ISA = "cash_isa"
    ISA = "isa"


class Outflow(StrEnum):
    """Fixed spending categories, in the order settlement adds them."""

    MORTGAGE = "mortgage"
    RENT = "rent"
    BILLS = "bills"
    LIVING = "living"
    DISCRETIONARY = "discretionary"
    OUTFLOW_GOALS = "outflow_goals"
    CHILD = "child"
    SHOCK = "shock"


@dataclass
class Account:
    """A savings account and its balance on each path.

    Attributes:
        growth: Growth rule applied each month.
        liquid: Whether the balance counts as liquid wealth.
        balance: Balance on each path.
        transfer_after: Outflow category after which settlement subtracts this account's
            transfers.
        cap: Largest balance the account holds, or `None` for no limit.
    """

    growth: Growth
    liquid: bool
    balance: np.ndarray
    transfer_after: Outflow = Outflow.SHOCK
    cap: float | None = None


@dataclass
class Mortgage:
    """The household's mortgage on each path."""

    balance: np.ndarray
    rate: np.ndarray
    remaining_months: np.ndarray
    payment: np.ndarray

    @classmethod
    def from_config(cls, config: MortgageState, n_paths: int) -> Mortgage:
        """Start the mortgage from its configured values."""
        return cls(
            balance=np.full(n_paths, config.current_balance_gbp),
            rate=np.full(n_paths, config.initial_rate),
            remaining_months=np.full(n_paths, float(config.remaining_months)),
            payment=np.full(n_paths, config.monthly_payment_gbp),
        )

    @classmethod
    def absent(cls, n_paths: int) -> Mortgage:
        """Return a zero loan for a household that starts without a mortgage."""
        zero = np.zeros(n_paths)
        return cls(
            balance=zero, rate=zero.copy(), remaining_months=zero.copy(), payment=zero.copy()
        )


def _total(amounts: Sequence[Amount]) -> Amount:
    """Add amounts in order, returning a single amount unchanged."""
    if len(amounts) == 1:
        return amounts[0]
    return sum(amounts)


class HouseholdState:
    """Balances of one household across all simulated paths.

    Args:
        n_paths: Number of simulated paths.
        cash: Starting emergency cash.
        pensions: Starting pension of each member, in member order.
        mortgage: The household's mortgage.
        home_value: Starting value of the home.
        owns_home: Whether each path starts with a home, or one flag for every path.

    Attributes:
        unpaid: Interest-free balance of spending that savings could not cover.
        ever_unpaid: Whether each path has had an unpaid balance in any month.
        pension_tax_rate: Share taken off pension balances when they are reported. The
            balances in `pensions` stay before tax.
    """

    def __init__(
        self,
        n_paths: int,
        cash: float,
        pensions: Mapping[str, float],
        mortgage: Mortgage,
        home_value: float,
        owns_home: bool | np.ndarray = True,
    ) -> None:
        self.n_paths = n_paths
        self.cash = np.full(n_paths, cash)
        self.pensions = {member: np.full(n_paths, value) for member, value in pensions.items()}
        self.accounts: dict[str, Account] = {}
        self.mortgage = mortgage
        self.home_value = np.full(n_paths, home_value)
        flag = np.asarray(owns_home)
        self.owns_home = (
            np.full(n_paths, bool(flag)) if flag.shape == () else flag.astype(bool, copy=True)
        )
        self.cash_stress = np.zeros(n_paths, dtype=bool)
        self.unpaid = np.zeros(n_paths)
        self.ever_unpaid = np.zeros(n_paths, dtype=bool)
        self.bought_new_home = np.zeros(n_paths, dtype=bool)
        self.pension_tax_rate = 0.0

    @property
    def members(self) -> tuple[str, ...]:
        """Ids of the household's members, in order."""
        return tuple(self.pensions)

    def declare_account(
        self,
        name: str,
        growth: Growth,
        liquid: bool,
        balance: float = 0.0,
        transfer_after: Outflow = Outflow.SHOCK,
        cap: float | None = None,
        before: str | None = None,
    ) -> Account:
        """Add an account. Liquid accounts are added up in declaration order.

        Args:
            name: Unique name of the account.
            growth: Growth rule applied each month.
            liquid: Whether the balance counts as liquid wealth.
            balance: Starting balance.
            transfer_after: Outflow category after which its transfers are subtracted.
            cap: Largest balance the account holds, or `None` for no limit.
            before: Existing account to place this one ahead of, or `None` to append it.

        Raises:
            ValueError: If the name is taken, `transfer_after` is `outflow_goals`, or `before`
                names no account.
        """
        if name in self.accounts:
            raise ValueError(f"Account '{name}' is already declared.")
        if transfer_after == Outflow.OUTFLOW_GOALS:
            raise ValueError("Place transfers after 'discretionary', which includes outflow goals.")
        account = Account(
            Growth(growth), liquid, np.full(self.n_paths, balance), Outflow(transfer_after), cap
        )
        if before is None:
            self.accounts[name] = account
            return account
        if before not in self.accounts:
            raise ValueError(f"No account named '{before}'.")
        ordered: dict[str, Account] = {}
        for key, existing in self.accounts.items():
            if key == before:
                ordered[name] = account
            ordered[key] = existing
        self.accounts = ordered
        return account

    def account(self, name: str) -> Account:
        """Return the named account."""
        if name not in self.accounts:
            raise ValueError(f"No account named '{name}'.")
        return self.accounts[name]

    def liquid_wealth(self) -> np.ndarray:
        """Return cash plus every liquid account."""
        return cast(
            np.ndarray,
            _total([self.cash, *(a.balance for a in self.accounts.values() if a.liquid)]),
        )

    def home_equity(self) -> np.ndarray:
        """Return the home's value minus the mortgage still owed.

        A path that owns no home has zero equity. Equity can be negative when the
        mortgage is larger than the home's value. Equity is not cash and is not spent.
        """
        equity = self.home_value - self.mortgage.balance
        return np.where(self.owns_home, equity, 0.0)

    def total_pension(self) -> np.ndarray:
        """Return the pensions of all members added in member order."""
        return cast(np.ndarray, _total(list(self.pensions.values())))

    def after_pension_tax[T: (float, np.ndarray)](self, balance: T) -> T:
        """Return a pension balance after the effective tax rate."""
        return balance * (1.0 - self.pension_tax_rate)

    def reported_pension(self) -> np.ndarray:
        """Return the pensions of all members after the effective tax rate."""
        return self.after_pension_tax(self.total_pension())

    def pay_down_mortgage(self, amount: np.ndarray, pot: str) -> None:
        """Pay down the mortgage from the named pot, then the ISA, and sweep the pot into the ISA.

        Args:
            amount: Amount to pay on each path.
            pot: Name of the account that pays first.
        """
        source = self.account(pot)
        isa = self.account(ISA)
        from_pot = np.minimum(amount, source.balance)
        from_isa = np.maximum(0.0, amount - from_pot)
        self.mortgage.balance = np.maximum(0.0, self.mortgage.balance - amount)
        source.balance = np.maximum(0.0, source.balance - from_pot)
        isa.balance = np.maximum(0.0, isa.balance - from_isa) + source.balance
        source.balance[:] = 0.0


@dataclass
class Ledger:
    """Flows and facts recorded during one simulated month.

    Each channel keeps its entries in the order they were added.
    """

    net_income: dict[str, list[Amount]] = field(default_factory=dict)
    pension_contribution: dict[str, list[Amount]] = field(default_factory=dict)
    pension_spillover: list[Amount] = field(default_factory=list)
    outflow: dict[Outflow, list[Amount]] = field(default_factory=dict)
    transfer: dict[str, list[Amount]] = field(default_factory=dict)
    surplus_saving: dict[str, list[Amount]] = field(default_factory=dict)
    facts: dict[str, Any] = field(default_factory=dict)
    reports: dict[str, float] = field(default_factory=dict)

    def add_income(self, member: str, amount: Amount) -> None:
        """Record cash income for a member."""
        self.net_income.setdefault(member, []).append(amount)

    def add_pension(self, member: str, amount: Amount) -> None:
        """Record a pension contribution for a member."""
        self.pension_contribution.setdefault(member, []).append(amount)

    def add_spillover(self, amount: Amount) -> None:
        """Record cash returned from contributions above the pension allowance."""
        self.pension_spillover.append(amount)

    def add_outflow(self, category: Outflow, amount: Amount) -> None:
        """Record spending in a fixed category."""
        self.outflow.setdefault(Outflow(category), []).append(amount)

    def add_transfer(self, account: str, amount: Amount) -> None:
        """Record a fixed contribution into an account, taken before surplus."""
        self.transfer.setdefault(account, []).append(amount)

    def add_surplus_saving(self, account: str, amount: Amount) -> None:
        """Record a contribution into an account, taken from surplus before the emergency fund."""
        self.surplus_saving.setdefault(account, []).append(amount)


def channel_total(channel: Mapping[Any, list[Amount]], key: Any) -> Amount:
    """Return the total recorded under `key`, or 0.0 if nothing was recorded."""
    entries = channel.get(key)
    return _total(entries) if entries else 0.0


def entries_total(entries: Sequence[Amount]) -> Amount:
    """Return the total of a list of entries, or 0.0 if it is empty."""
    return _total(entries) if entries else 0.0
