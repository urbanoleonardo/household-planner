"""The monthly ledger of every simulated future, handed over one month at a time."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

import numpy as np

from household_planner.config import ConfigError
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
from household_planner.tax_and_mortgage import mortgage_cash_payment, mortgage_closing_balance

CASH = "cash"
MORTGAGE = "mortgage"
HOME_VALUE = "home_value"
UNPAID = "unpaid"
SPILLOVER = "pension_spillover"

Amounts = Mapping[str, np.ndarray]
"""Amounts in future pounds by name, each with one value per future."""


def account_key(name: str) -> str:
    """Return the balance name of an account."""
    return f"account.{name}"


def pension_key(member: str) -> str:
    """Return the balance name of a member's pension."""
    return f"pension.{member}"


def member_key(member: str) -> str:
    """Return the income name of a member."""
    return f"member.{member}"


@dataclass(frozen=True, eq=False)
class Transfer:
    """An amount moved between two balances during a month.

    Attributes:
        source: Balance the amount leaves. Leaving `unpaid` adds a shortfall to that balance.
        target: Balance the amount reaches. Reaching `mortgage` or `unpaid` pays it down.
        amount: Amount moved on each future.
    """

    source: str
    target: str
    amount: np.ndarray


@dataclass(frozen=True, eq=False)
class MonthTrace:
    """One month's balances and flows for every simulated future.

    Amounts are in future pounds, with one value per future. Each balance closes at its opening
    plus the flows that apply to it, as `expected_closing` adds them.

    Attributes:
        month: Month counted from the start of the simulation.
        cpi_cum: Cumulative CPI index of the month.
        opening: Balances at the start of the month.
        closing: Balances at the end of the month.
        income: Net income by member and pension spillover, paid into cash.
        outflows: Spending by category, paid from cash.
        transfers: Amounts moved between balances, including shortfalls carried into `unpaid`
            and repayments of it. Fixed transfers appear only as paid.
        contributions: Pension contributions by pension.
        returns: Growth of each balance. For `mortgage`, the interest charged.
        repayments: Mortgage payments taken off the loan. The same payment is also the
            `mortgage` outflow from cash.
        dropped: Signed change a floor or cap made to each balance. A floor that absorbs a
            shortfall is positive, and a cap that removes an excess is negative.
        purchase_cash: Signed cash change from a home purchase. Sale proceeds raise cash.
            The deposit, fees, tax, and any sale shortfall lower it.
        purchase_loan: Signed change in the mortgage balance when a purchase replaces the loan.
    """

    month: int
    cpi_cum: np.ndarray
    opening: Amounts
    closing: Amounts
    income: Amounts
    outflows: Amounts
    transfers: tuple[Transfer, ...]
    contributions: Amounts
    returns: Amounts
    repayments: Amounts
    dropped: Amounts
    purchase_cash: np.ndarray
    purchase_loan: np.ndarray

    def expected_closing(self) -> dict[str, np.ndarray]:
        """Return each closing balance as rebuilt from its opening and the month's flows."""
        expected = {name: values.copy() for name, values in self.opening.items()}
        for amount in self.income.values():
            expected[CASH] += amount
        for amount in self.outflows.values():
            expected[CASH] -= amount
        for transfer in self.transfers:
            if transfer.source == UNPAID:
                expected[UNPAID] += transfer.amount
            else:
                expected[transfer.source] -= transfer.amount
            if transfer.target in (MORTGAGE, UNPAID):
                expected[transfer.target] -= transfer.amount
            else:
                expected[transfer.target] += transfer.amount
        for flows in (self.contributions, self.returns, self.dropped):
            for name, amount in flows.items():
                expected[name] += amount
        for name, amount in self.repayments.items():
            expected[name] -= amount
        expected[CASH] += self.purchase_cash
        expected[MORTGAGE] += self.purchase_loan
        return expected


TraceCallback = Callable[[MonthTrace], None]
"""Called with each month's trace as soon as the month ends."""


def _frozen(values: np.ndarray) -> np.ndarray:
    """Mark an array read-only and return it."""
    values.flags.writeable = False
    return values


def _frozen_map(values: dict[str, np.ndarray]) -> Amounts:
    """Return a read-only mapping of read-only arrays."""
    return MappingProxyType({name: _frozen(amount) for name, amount in values.items()})


def _floor(values: Amount) -> Amount:
    """Return the change a floor at zero makes."""
    return np.maximum(0.0, -values)


class Tracer:
    """Collects one month of a run's ledger and hands it to a callback."""

    def __init__(self, state: HouseholdState, callback: TraceCallback) -> None:
        """Watch `state` and report each month to `callback`.

        Raises:
            ConfigError: If `callback` cannot be called.
        """
        if not callable(callback):
            raise ConfigError("trace: must be a function that takes a MonthTrace.", key="trace")
        self._state = state
        self._callback = callback
        self._pay_down = state.pay_down_mortgage
        state.pay_down_mortgage = self._observed_pay_down

    def _paths(self, amount: Amount) -> np.ndarray:
        """Return a new array with the amount on each future."""
        return np.array(np.broadcast_to(amount, (self._state.n_paths,)), dtype=float)

    def _balances(self) -> dict[str, np.ndarray]:
        """Return copies of every balance."""
        state = self._state
        balances = {CASH: state.cash}
        balances |= {account_key(name): a.balance for name, a in state.accounts.items()}
        balances |= {pension_key(member): value for member, value in state.pensions.items()}
        balances |= {MORTGAGE: state.mortgage.balance, HOME_VALUE: state.home_value}
        balances[UNPAID] = state.unpaid
        return {name: self._paths(values) for name, values in balances.items()}

    def _transfer(self, source: str, target: str, amount: Amount) -> None:
        """Record a movement between two balances."""
        self._transfers.append(Transfer(source, target, _frozen(self._paths(amount))))

    def open(self, month: int) -> None:
        """Start recording a month."""
        self._month = month
        self._opening = self._balances()
        self._returns = {name: self._paths(0.0) for name in self._opening}
        self._dropped = {name: self._paths(0.0) for name in self._opening}
        self._transfers: list[Transfer] = []
        self._funded_saving: dict[str, Amount] = {}
        self._paid_transfers: dict[str, list[Amount]] | None = None
        self._repayment = self._paths(0.0)
        self._purchase_cash = self._paths(0.0)
        self._purchase_loan = self._paths(0.0)
        self._before_purchase = None

    def home_grown(self) -> None:
        """Record the month's change in home value."""
        self._returns[HOME_VALUE] += self._state.home_value - self._opening[HOME_VALUE]

    def before_plans(self) -> None:
        """Remember balances before a possible home purchase."""
        self._before_purchase = self._balances()

    def purchase(self) -> None:
        """Record a home purchase that changed cash, savings, the loan, and the home."""
        before = getattr(self, "_before_purchase", None)
        if before is None:
            return
        after = self._balances()
        drawn = np.zeros(self._state.n_paths)
        for name in self._state.accounts:
            key = account_key(name)
            taken = before[key] - after[key]
            if np.any(taken):
                self._transfer(key, CASH, taken)
                drawn = drawn + taken
        repaid = before[UNPAID] - after[UNPAID]
        if np.any(repaid):
            self._transfer(CASH, UNPAID, repaid)
            drawn = drawn - repaid
        self._purchase_cash = after[CASH] - before[CASH] - drawn
        self._purchase_loan = after[MORTGAGE] - before[MORTGAGE]
        self._returns[HOME_VALUE] += after[HOME_VALUE] - before[HOME_VALUE]
        self._before_purchase = None

    def _observed_pay_down(self, amount: np.ndarray, pot: str) -> None:
        """Pay down the mortgage and record the movements."""
        state = self._state
        source, isa = state.account(pot).balance, state.account(ISA).balance
        loan = state.mortgage.balance
        from_pot = np.minimum(amount, source)
        from_isa = np.maximum(0.0, amount - from_pot)
        left = source - from_pot
        self._transfer(account_key(pot), MORTGAGE, from_pot)
        self._transfer(account_key(ISA), MORTGAGE, from_isa)
        self._transfer(account_key(pot), account_key(ISA), np.maximum(0.0, left))
        self._dropped[account_key(pot)] += _floor(left)
        self._dropped[account_key(ISA)] += _floor(isa - from_isa)
        self._dropped[MORTGAGE] += _floor(loan - amount)
        self._pay_down(amount, pot)

    def repay(self) -> None:
        """Record the month's mortgage interest and repayment before they are applied."""
        loan = self._state.mortgage
        interest = loan.balance * (loan.rate / 12.0)
        charged = mortgage_cash_payment(loan.balance, loan.rate, loan.payment)
        raw = loan.balance + interest - charged
        closing = mortgage_closing_balance(loan.balance, loan.rate, loan.payment)
        self._returns[MORTGAGE] += interest
        self._repayment += charged
        self._dropped[MORTGAGE] += closing - raw

    def draw(self, name: str, amount: Amount) -> None:
        """Record a cash shortfall drawn from a savings pot or the ISA."""
        self._transfer(account_key(name), CASH, amount)

    def fund_saving(self, name: str, amount: Amount) -> None:
        """Record the surplus saving actually paid into a pot this month."""
        self._funded_saving[name] = amount

    def pay_transfers(self, transfers: dict[str, list[Amount]]) -> None:
        """Record the fixed transfers actually paid this month."""
        self._paid_transfers = transfers

    def cash(self, to_isa: Amount, unfloored: Amount, repaid: Amount = 0.0) -> None:
        """Record surplus moved into the ISA and changes in the unpaid balance."""
        self._transfer(CASH, account_key(ISA), to_isa)
        carried = _floor(unfloored)
        if np.any(carried):
            self._transfer(UNPAID, CASH, carried)
        if np.any(repaid):
            self._transfer(CASH, UNPAID, repaid)

    def _grow(
        self,
        key: str,
        before: np.ndarray,
        rate: Amount,
        added: Amount,
        floor: bool,
        cap: float | None = None,
    ) -> None:
        """Record a balance's growth and the change its floor and cap make."""
        gain = before * rate
        raw = before + gain + added
        limited = np.maximum(0.0, raw) if floor else raw
        if cap is not None:
            limited = np.minimum(cap, limited)
        self._returns[key] += gain
        self._dropped[key] += limited - raw

    def account(
        self,
        name: str,
        account: Account,
        before: np.ndarray,
        added: Amount,
        isa_rate: Amount,
        cash_rate: Amount,
    ) -> None:
        """Record an account's growth under its growth rule."""
        key = account_key(name)
        if account.growth is Growth.NONE:
            self._grow(key, before, 0.0, added, False, account.cap)
        elif account.growth is Growth.CASH_ISA:
            self._grow(key, before, cash_rate, added, False, account.cap)
        else:
            self._grow(key, before, isa_rate, added, True, account.cap)

    def pension(self, member: str, before: np.ndarray, rate: Amount, added: Amount) -> None:
        """Record a pension's growth."""
        self._grow(pension_key(member), before, rate, added, True)

    def close(self, ledger: Ledger, cpi_cum: np.ndarray) -> None:
        """Hand the finished month to the callback."""
        members = self._state.members
        paid = ledger.transfer if self._paid_transfers is None else self._paid_transfers
        for name, entries in paid.items():
            self._transfer(CASH, account_key(name), entries_total(entries))
        savings = self._funded_saving or {
            name: entries_total(entries) for name, entries in ledger.surplus_saving.items()
        }
        for name, amount in savings.items():
            self._transfer(CASH, account_key(name), amount)
        income = {member_key(m): self._paths(channel_total(ledger.net_income, m)) for m in members}
        income[SPILLOVER] = self._paths(entries_total(ledger.pension_spillover))
        trace = MonthTrace(
            month=self._month,
            cpi_cum=_frozen(self._paths(cpi_cum)),
            opening=_frozen_map(self._opening),
            closing=_frozen_map(self._balances()),
            income=_frozen_map(income),
            outflows=_frozen_map(
                {c.value: self._paths(channel_total(ledger.outflow, c)) for c in Outflow}
            ),
            transfers=tuple(self._transfers),
            contributions=_frozen_map(
                {
                    pension_key(m): self._paths(channel_total(ledger.pension_contribution, m))
                    for m in members
                }
            ),
            returns=_frozen_map(self._returns),
            repayments=_frozen_map({MORTGAGE: self._repayment}),
            dropped=_frozen_map(self._dropped),
            purchase_cash=_frozen(self._paths(self._purchase_cash)),
            purchase_loan=_frozen(self._paths(self._purchase_loan)),
        )
        self._callback(trace)
