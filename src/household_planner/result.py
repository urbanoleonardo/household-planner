"""The typed result of one simulation run."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields
from enum import StrEnum
from types import MappingProxyType
from typing import Any

import numpy as np


class OutputBasis(StrEnum):
    """What an output's value measures."""

    NOMINAL = "nominal"
    TODAYS_MONEY = "todays_money"
    PERCENTAGE = "percentage"
    SHARE_OF_FUTURES = "share_of_futures"


@dataclass(frozen=True)
class MonthlyRange:
    """The 10th, 50th, and 90th percentiles of a metric in each simulated month."""

    group: str
    basis: OutputBasis
    p10: tuple[float, ...]
    p50: tuple[float, ...]
    p90: tuple[float, ...]


@dataclass(frozen=True)
class MonthlyShare:
    """A single share for each simulated month, on a 0 to 100 scale."""

    group: str
    basis: OutputBasis
    values: tuple[float, ...]


MonthlyMetric = MonthlyRange | MonthlyShare

PER_PATH_WEALTH = ("total_wealth", "accessible_savings", "pension", "child_savings")
"""The wealth metrics that `PerPathResults` holds for each future."""


@dataclass(frozen=True, eq=False)
class PerPathResults:
    """Each simulated future's results at the end of the run.

    Wealth arrays hold unrounded amounts in today's money, one per future. `low_cash` says
    whether each future's cash ran low during the run. `seed` and `months` identify the run.
    """

    seed: int
    months: int
    total_wealth: np.ndarray
    accessible_savings: np.ndarray
    pension: np.ndarray
    child_savings: np.ndarray
    low_cash: np.ndarray

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, PerPathResults):
            return NotImplemented
        return (self.seed, self.months) == (other.seed, other.months) and all(
            np.array_equal(getattr(self, name), getattr(other, name))
            for name in (*PER_PATH_WEALTH, "low_cash")
        )


class MarketUnit(StrEnum):
    """The unit of a market driver's values.

    Rates are decimals, so 0.03 means 3%. `GBP_PER_USD` is pounds per US dollar.
    """

    ANNUAL_RATE = "annual_rate"
    MONTHLY_RATE = "monthly_rate"
    GBP_PER_USD = "gbp_per_usd"


def _same_fields(a: Any, b: object) -> bool:
    """Compare two dataclass instances field by field, treating NaN as equal to NaN."""
    if type(a) is not type(b):
        return NotImplemented
    for f in fields(a):
        x, y = getattr(a, f.name), getattr(b, f.name)
        if isinstance(x, np.ndarray | float) or isinstance(y, np.ndarray | float):
            if x is None or y is None or not np.array_equal(x, y, equal_nan=True):
                return False
        elif x != y:
            return False
    return True


@dataclass(frozen=True, eq=False)
class MarketPath:
    """One market driver's value for each simulated future in each month.

    Attributes:
        driver: The driver's name.
        unit: The unit of the values.
        values: Array of shape (months, futures). NaN marks a month without a value.
        clipped_share: Share of the recorded draws cut off by a bound, from 0 to 1. `None`
            when the driver has no bound, and NaN when it had no draws.
    """

    driver: str
    unit: MarketUnit
    values: np.ndarray
    clipped_share: float | None = None

    def __eq__(self, other: object) -> bool:
        return _same_fields(self, other)


@dataclass(frozen=True, eq=False)
class MarketPercentiles:
    """The 10th, 50th, and 90th percentiles of one market driver in each month.

    Each percentile array holds one value per month. NaN marks a month without a value.
    `clipped_share` is as in `MarketPath`.
    """

    driver: str
    unit: MarketUnit
    p10: np.ndarray
    p50: np.ndarray
    p90: np.ndarray
    clipped_share: float | None = None

    def __eq__(self, other: object) -> bool:
        return _same_fields(self, other)


MarketOutput = MarketPath | MarketPercentiles


@dataclass(frozen=True)
class SimulationResult:
    """Summary outputs for one scenario.

    Money outputs are whole pounds, and percentages are on a 0 to 100 scale. `OUTPUT_BASIS`
    labels each output. Housing outputs are `None` when a scenario has no housing event.
    `monthly` holds the monthly metrics by name when the run asked for them.
    `per_path` holds each future's final results when the run asked for them.
    `market_paths` holds the simulated market drivers by name when the run asked for them.
    """

    name: str
    y10_liq: int
    y10_pen: int
    y10_jisa: int
    y10_p10: int
    y10_p50: int
    y10_p90: int
    crunch_pct: float
    p_under_85: float | None = None
    pmt_p50: int | None = None
    age6_house: int | None = None
    age7_house: int | None = None
    age9_house: int | None = None
    monthly: Mapping[str, MonthlyMetric] | None = None
    per_path: PerPathResults | None = None
    market_paths: Mapping[str, MarketOutput] | None = None


OUTPUT_BASIS: Mapping[str, OutputBasis] = MappingProxyType(
    {
        "y10_liq": OutputBasis.TODAYS_MONEY,
        "y10_pen": OutputBasis.TODAYS_MONEY,
        "y10_jisa": OutputBasis.TODAYS_MONEY,
        "y10_p10": OutputBasis.TODAYS_MONEY,
        "y10_p50": OutputBasis.TODAYS_MONEY,
        "y10_p90": OutputBasis.TODAYS_MONEY,
        "crunch_pct": OutputBasis.PERCENTAGE,
        "p_under_85": OutputBasis.PERCENTAGE,
        "pmt_p50": OutputBasis.NOMINAL,
        "age6_house": OutputBasis.TODAYS_MONEY,
        "age7_house": OutputBasis.TODAYS_MONEY,
        "age9_house": OutputBasis.TODAYS_MONEY,
    }
)
"""The basis of each output in `SimulationResult`.

The house budgets are labeled as today's money. They currently add an undeflated loan to a
deflated deposit.
"""
