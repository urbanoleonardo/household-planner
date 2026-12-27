"""Month-by-month summaries of a simulation run."""

from __future__ import annotations

from collections.abc import Mapping

import numpy as np

from household_planner.events.child import child_savings
from household_planner.ledger import HouseholdState
from household_planner.result import MonthlyMetric, MonthlyRange, MonthlyShare, OutputBasis

WEALTH = "wealth"
RISKS = "risks"
PERCENTILES = (10, 50, 90)
WEALTH_METRICS = (
    "total_wealth",
    "accessible_savings",
    "emergency_cash",
    "pension",
    "child_savings",
)
LOW_CASH = "low_cash_share"


class MonthlyRecorder:
    """Keeps one summary of each metric per month and no per-path values."""

    def __init__(self) -> None:
        self._ranges: dict[str, list[tuple[int, int, int]]] = {name: [] for name in WEALTH_METRICS}
        self._low_cash: list[float] = []

    def record(self, state: HouseholdState, cpi_cum: np.ndarray) -> None:
        """Summarize the balances at the end of one month."""
        liquid = state.liquid_wealth() / cpi_cum
        pension = state.total_pension() / cpi_cum
        balances = {
            "total_wealth": liquid + pension,
            "accessible_savings": liquid,
            "emergency_cash": state.cash / cpi_cum,
            "pension": pension,
            "child_savings": child_savings(state) / cpi_cum,
        }
        for name, values in balances.items():
            p10, p50, p90 = np.percentile(values, PERCENTILES)
            self._ranges[name].append((round(float(p10)), round(float(p50)), round(float(p90))))
        self._low_cash.append(round(float(np.mean(state.cash_stress) * 100.0), 2))

    def metrics(self) -> Mapping[str, MonthlyMetric]:
        """Return the recorded metrics by name."""
        metrics: dict[str, MonthlyMetric] = {}
        for name, rows in self._ranges.items():
            p10, p50, p90 = zip(*rows, strict=True)
            metrics[name] = MonthlyRange(WEALTH, OutputBasis.TODAYS_MONEY, p10, p50, p90)
        metrics[LOW_CASH] = MonthlyShare(RISKS, OutputBasis.SHARE_OF_FUTURES, tuple(self._low_cash))
        return metrics
