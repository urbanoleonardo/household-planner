"""The typed result of one simulation run."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType


class OutputBasis(StrEnum):
    """What an output's value measures."""

    NOMINAL = "nominal"
    TODAYS_MONEY = "todays_money"
    PERCENTAGE = "percentage"


@dataclass(frozen=True)
class SimulationResult:
    """Summary outputs for one scenario.

    Money outputs are whole pounds, and percentages are on a 0 to 100 scale. `OUTPUT_BASIS`
    labels each output. Housing outputs are `None` when a scenario has no housing event.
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
