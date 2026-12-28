"""Generic mortgage amortization, LTV spreads, and house-budget solver."""

from __future__ import annotations

import numpy as np

from household_planner.jurisdictions.base import Jurisdiction
from household_planner.jurisdictions.uk import UKJurisdiction


def ltv_rate_spread(ltv: np.ndarray) -> np.ndarray:
    return np.where(
        ltv <= 0.60,
        -0.0024,
        np.where(
            ltv <= 0.75,
            -0.0014,
            np.where(ltv <= 0.85, 0.0000, np.where(ltv <= 0.90, 0.0015, 0.0035)),
        ),
    )


def solve_max_house(
    max_loan: float,
    usable_pool: float,
    other_fees: float,
    jurisdiction: Jurisdiction | None = None,
) -> float:
    jur = jurisdiction or UKJurisdiction()
    budget = max_loan + usable_pool - other_fees
    price = max(0.0, budget - 35_000.0)
    for _ in range(25):
        price = max(0.0, budget - jur.property_transaction_tax(price))
    return price


def monthly_pmt(
    principal: np.ndarray, annual_rate: np.ndarray, rem_months: np.ndarray
) -> np.ndarray:
    r = annual_rate / 12.0
    factor = (1.0 + r) ** rem_months
    if np.any(r == 0.0):
        with np.errstate(divide="ignore", invalid="ignore"):
            payment = principal * (r * factor) / (factor - 1.0)
        return np.where(r == 0.0, principal / rem_months, payment)
    return principal * (r * factor) / (factor - 1.0)


def loan_for_payment(payment: float, annual_rate: np.ndarray, term: int) -> np.ndarray:
    """Return the loan that a monthly `payment` repays over `term` months."""
    r_m = annual_rate / 12.0
    with np.errstate(divide="ignore", invalid="ignore"):
        loan = payment * ((1.0 + r_m) ** term - 1.0) / (r_m * (1.0 + r_m) ** term)
    if np.any(r_m == 0.0):
        return np.where(r_m == 0.0, payment * term, loan)
    return loan
