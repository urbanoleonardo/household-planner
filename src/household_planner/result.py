"""The typed result of one simulation run."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields
from enum import StrEnum
from types import MappingProxyType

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

MEMBER_PENSION_PREFIX = "pension:"
"""Prefix of a monthly metric that holds one member's pension. The member id follows it."""


def member_pension_metric(member: str) -> str:
    """Return the monthly metric name for one member's pension."""
    return f"{MEMBER_PENSION_PREFIX}{member}"


@dataclass(frozen=True)
class MemberResult:
    """One adult's pension, savings share, and wealth at the end of a run.

    Money figures are whole pounds in today's money. `member` is the member id.
    Each figure is its own median, so a person's wealth need not equal that person's
    pension plus the savings share plus an equal share of home equity less `unpaid_share`,
    an equal share of the unpaid balance.
    """

    member: str
    end_pension: int
    pension_added: int
    savings_share: int
    equity_share: int
    end_wealth: int
    wealth_added: int
    unpaid_share: int = 0


@dataclass(frozen=True)
class SavingsBreakdown:
    """Accessible savings split into emergency cash, the ISA, and other savings.

    Other savings are remortgage savings and any other savings pot. Each figure is its own
    median in today's money, so the parts need not add up to accessible savings.
    """

    emergency_cash: int
    isa: int
    other_savings: int


@dataclass(frozen=True)
class UnpaidSummary:
    """Spending that savings could not cover, carried as an unpaid balance.

    `end_p10`, `end_p50`, and `end_p90` are percentiles of the balance at the end of the run,
    in whole pounds of today's money. `ever_pct` is the share of futures that had a balance
    in any month and `end_pct` the share that still have one at the end, on a 0 to 100 scale.
    """

    end_p10: int
    end_p50: int
    end_p90: int
    ever_pct: float
    end_pct: float


@dataclass(frozen=True, eq=False)
class PerPathResults:
    """Each simulated future's results at the end of the run.

    Wealth arrays hold unrounded amounts in today's money, one per future. `low_cash` says
    whether each future's cash ran low during the run. `unpaid` is the unpaid balance, already
    subtracted from `total_wealth`, and is zero when left out. `seed` and `months` identify
    the run.
    """

    seed: int
    months: int
    total_wealth: np.ndarray
    accessible_savings: np.ndarray
    pension: np.ndarray
    home_equity: np.ndarray
    child_savings: np.ndarray
    low_cash: np.ndarray
    unpaid: np.ndarray = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.unpaid is None:
            object.__setattr__(self, "unpaid", np.zeros_like(self.total_wealth))

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, PerPathResults):
            return NotImplemented
        return (self.seed, self.months) == (other.seed, other.months) and all(
            np.array_equal(getattr(self, name), getattr(other, name))
            for name in (*PER_PATH_WEALTH, "home_equity", "low_cash", "unpaid")
        )


class MarketUnit(StrEnum):
    """The unit of a market driver's values.

    Rates are decimals, so 0.03 means 3%. `GBP_PER_USD` is pounds per US dollar.
    """

    ANNUAL_RATE = "annual_rate"
    MONTHLY_RATE = "monthly_rate"
    GBP_PER_USD = "gbp_per_usd"


def _same_fields(a: MarketPath | MarketPercentiles, b: object) -> bool:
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
    labels each output. Remortgage outputs are `None` when the current home does not
    remortgage, house budgets are `None` when a scenario has no New home event, and
    `could_not_buy_pct` is `None` when the New home start falls after the simulation.
    `monthly` holds the monthly metrics by name when the run asked for them.
    `per_path` holds each future's final results when the run asked for them.
    `market_paths` holds the simulated market drivers by name when the run asked for them.
    `members` holds each adult's pension, savings share, and wealth. `savings` splits
    accessible savings into cash, the ISA, and other savings. These reporting figures leave
    the household totals unchanged. `unpaid` summarizes the unpaid balance, which the total
    wealth outputs subtract. `home_prices` holds the median new home price at each simulated
    budget check, in the money of that month.
    """

    name: str
    end_liquid: int
    end_pension: int
    end_home_equity: int
    end_child_savings: int
    end_wealth_p10: int
    end_wealth_p50: int
    end_wealth_p90: int
    low_cash_pct: float
    ltv_within_threshold_pct: float | None = None
    remortgage_payment_p50: int | None = None
    home_budget_1: int | None = None
    home_budget_2: int | None = None
    home_budget_3: int | None = None
    could_not_buy_pct: float | None = None
    monthly: Mapping[str, MonthlyMetric] | None = None
    per_path: PerPathResults | None = None
    market_paths: Mapping[str, MarketOutput] | None = None
    members: tuple[MemberResult, ...] = ()
    savings: SavingsBreakdown | None = None
    unpaid: UnpaidSummary | None = None
    home_prices: tuple[int, ...] = ()


OUTPUT_BASIS: Mapping[str, OutputBasis] = MappingProxyType(
    {
        "end_liquid": OutputBasis.TODAYS_MONEY,
        "end_pension": OutputBasis.TODAYS_MONEY,
        "end_home_equity": OutputBasis.TODAYS_MONEY,
        "end_child_savings": OutputBasis.TODAYS_MONEY,
        "end_wealth_p10": OutputBasis.TODAYS_MONEY,
        "end_wealth_p50": OutputBasis.TODAYS_MONEY,
        "end_wealth_p90": OutputBasis.TODAYS_MONEY,
        "low_cash_pct": OutputBasis.PERCENTAGE,
        "ltv_within_threshold_pct": OutputBasis.PERCENTAGE,
        "remortgage_payment_p50": OutputBasis.NOMINAL,
        "home_budget_1": OutputBasis.NOMINAL,
        "home_budget_2": OutputBasis.NOMINAL,
        "home_budget_3": OutputBasis.NOMINAL,
        "could_not_buy_pct": OutputBasis.PERCENTAGE,
    }
)
"""The basis of each output in `SimulationResult`.

The house budgets are in the money of the month that checks them.
"""
