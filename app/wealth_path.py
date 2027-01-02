"""Keeps a few simulated futures of total wealth for the results chart."""

from __future__ import annotations

import numpy as np

from household_planner.events.child import ACCOUNT_PREFIX
from household_planner.trace import CASH, HOME_VALUE, MORTGAGE, UNPAID, MonthTrace

SAMPLE_COUNT = 8
"""How many simulated futures the wealth path chart draws."""


def sample_indices(n_paths: int, count: int = SAMPLE_COUNT) -> tuple[int, ...]:
    """Return stable path indices spread across the run.

    Raises:
        ValueError: If `n_paths` or `count` is less than 1.
    """
    if n_paths < 1 or count < 1:
        raise ValueError("A wealth path sample needs at least one future.")
    if n_paths <= count:
        return tuple(range(n_paths))
    last = n_paths - 1
    return tuple(round(index * last / (count - 1)) for index in range(count))


def total_wealth(trace: MonthTrace, pension_tax_rate: float = 0.0) -> np.ndarray:
    """Return each future's total wealth at the month's end, in today's money.

    Total wealth is accessible savings, pension after `pension_tax_rate`, and home equity less the unpaid balance. Child
    savings stay out,
    matching the monthly total-wealth metric.
    """
    closing = trace.closing
    liquid = np.array(closing[CASH], dtype=float, copy=True)
    child_prefix = f"account.{ACCOUNT_PREFIX}"
    for name, values in closing.items():
        if name.startswith("account.") and not name.startswith(child_prefix):
            liquid += values
    pension = np.zeros_like(liquid)
    for name, values in closing.items():
        if name.startswith("pension."):
            pension += values
    equity = closing[HOME_VALUE] - closing[MORTGAGE]
    return (liquid + pension * (1.0 - pension_tax_rate) + equity - closing[UNPAID]) / trace.cpi_cum


class PathCollector:
    """Records total wealth for a fixed sample of futures, one month at a time."""

    def __init__(self, n_paths: int, pension_tax_rate: float = 0.0) -> None:
        self.pension_tax_rate = pension_tax_rate
        self.indices = sample_indices(n_paths)
        self._months: list[tuple[float, ...]] = []

    def __call__(self, trace: MonthTrace) -> None:
        """Store the sampled futures' total wealth for this month."""
        wealth = total_wealth(trace, self.pension_tax_rate)
        self._months.append(tuple(float(wealth[index]) for index in self.indices))

    def paths(self) -> tuple[tuple[float, ...], ...]:
        """Return one wealth series per sampled future."""
        if not self._months:
            return ()
        width = len(self.indices)
        return tuple(tuple(month[sample] for month in self._months) for sample in range(width))
