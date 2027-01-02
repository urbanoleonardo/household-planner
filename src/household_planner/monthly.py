"""Month-by-month summaries of a simulation run."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import numpy as np

from household_planner.events.child import child_savings
from household_planner.ledger import (
    Amount,
    HouseholdState,
    Ledger,
    Outflow,
    channel_total,
    entries_total,
)
from household_planner.result import (
    MonthlyMetric,
    MonthlyRange,
    MonthlyShare,
    OutputBasis,
    member_pension_metric,
)

WEALTH = "wealth"
EACH_MONTH = "each_month"
HOME = "home"
RISKS = "risks"
PERCENTILES = (10, 50, 90)
WEALTH_METRICS = (
    "total_wealth",
    "accessible_savings",
    "emergency_cash",
    "pension",
    "home_equity",
    "child_savings",
    "unpaid",
)
FLOW_METRICS = ("take_home_income", "spending", "left_over", "pension_contributions")
LOAN_TO_VALUE = "loan_to_value"
HOME_METRICS = ("mortgage_balance", "mortgage_payment", "home_value", LOAN_TO_VALUE)
LOW_CASH = "low_cash_share"

_RANGE_LABELS: dict[str, tuple[str, OutputBasis]] = {
    **{name: (WEALTH, OutputBasis.TODAYS_MONEY) for name in WEALTH_METRICS},
    **{name: (EACH_MONTH, OutputBasis.TODAYS_MONEY) for name in FLOW_METRICS},
    **{name: (HOME, OutputBasis.NOMINAL) for name in HOME_METRICS},
    LOAN_TO_VALUE: (HOME, OutputBasis.PERCENTAGE),
}


def _channel_sum(channel: Mapping[Any, list[Amount]]) -> Amount:
    """Return the total of every entry in a ledger channel."""
    return entries_total([entries_total(entries) for entries in channel.values()])


def _flows(ledger: Ledger, cpi_cum: np.ndarray) -> dict[str, np.ndarray]:
    """Return the month's flows in today's money."""
    income = (_channel_sum(ledger.net_income) + entries_total(ledger.pension_spillover)) / cpi_cum
    spending = _channel_sum(ledger.outflow) / cpi_cum
    return {
        "take_home_income": income,
        "spending": spending,
        "left_over": income - spending,
        "pension_contributions": _channel_sum(ledger.pension_contribution) / cpi_cum,
    }


def _home(state: HouseholdState, ledger: Ledger) -> dict[str, Amount]:
    """Return the home's balances and mortgage payment in future pounds, and the loan-to-value.

    A rent household has no home, so these metrics stay absent and nothing divides by a home
    value of zero.
    """
    if not np.any(state.owns_home):
        return {}
    balance = state.mortgage.balance
    home_value = state.home_value
    loan_to_value = np.divide(
        balance,
        home_value,
        out=np.zeros_like(balance, dtype=float),
        where=home_value != 0.0,
    )
    return {
        "mortgage_balance": balance,
        "mortgage_payment": channel_total(ledger.outflow, Outflow.MORTGAGE),
        "home_value": home_value,
        LOAN_TO_VALUE: loan_to_value * 100.0,
    }


class MonthlyRecorder:
    """Keeps one summary of each metric per month and no per-path values.

    Besides the household metrics, each record adds one pension metric per member.
    """

    def __init__(self) -> None:
        self._ranges: dict[str, list[tuple[float, float, float]]] = {
            name: [] for name in _RANGE_LABELS
        }
        self._low_cash: list[float] = []
        self._seen_home = False

    def record(self, state: HouseholdState, cpi_cum: np.ndarray, ledger: Ledger) -> None:
        """Summarize the balances at the end of one month and the flows during it."""
        liquid = state.liquid_wealth() / cpi_cum
        pension = state.reported_pension() / cpi_cum
        equity = state.home_equity() / cpi_cum
        unpaid = state.unpaid / cpi_cum
        metrics: dict[str, Amount] = {
            "total_wealth": liquid + pension + equity - unpaid,
            "accessible_savings": liquid,
            "emergency_cash": state.cash / cpi_cum,
            "pension": pension,
            "home_equity": equity,
            "child_savings": child_savings(state) / cpi_cum,
            "unpaid": unpaid,
            **_flows(ledger, cpi_cum),
            **self._home_metrics(state, ledger),
        }
        for member, balance in state.pensions.items():
            metrics[member_pension_metric(member)] = state.after_pension_tax(balance) / cpi_cum
        for name, values in metrics.items():
            digits = 2 if name == LOAN_TO_VALUE else None
            p10, p50, p90 = (round(float(p), digits) for p in np.percentile(values, PERCENTILES))
            self._ranges.setdefault(name, []).append((p10, p50, p90))
        self._low_cash.append(round(float(np.mean(state.cash_stress) * 100.0), 2))

    def _home_metrics(self, state: HouseholdState, ledger: Ledger) -> dict[str, Amount]:
        """Return home metrics, filling earlier rent months once any path owns a home."""
        home = _home(state, ledger)
        if home:
            if not self._seen_home:
                missing = len(self._low_cash)
                zeros = (0.0, 0.0, 0.0)
                for name in HOME_METRICS:
                    self._ranges[name] = [zeros] * missing
                self._seen_home = True
            return home
        if not self._seen_home:
            return {}
        zero = np.zeros(state.n_paths)
        return {name: zero for name in HOME_METRICS}

    def metrics(self) -> Mapping[str, MonthlyMetric]:
        """Return the recorded metrics by name."""
        metrics: dict[str, MonthlyMetric] = {}
        for name, rows in self._ranges.items():
            if not rows:
                continue
            p10, p50, p90 = zip(*rows, strict=True)
            group, basis = _RANGE_LABELS.get(name, (WEALTH, OutputBasis.TODAYS_MONEY))
            metrics[name] = MonthlyRange(group, basis, p10, p50, p90)
        metrics[LOW_CASH] = MonthlyShare(RISKS, OutputBasis.SHARE_OF_FUTURES, tuple(self._low_cash))
        return metrics
