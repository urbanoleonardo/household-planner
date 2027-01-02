"""Generic mortgage amortization, LTV spreads, and house-budget solver."""

from __future__ import annotations

import numpy as np

from household_planner.jurisdictions.base import Jurisdiction
from household_planner.jurisdictions.uk import UKJurisdiction


def ltv_rate_spread(ltv: np.ndarray) -> np.ndarray:
    """Return the fixed annual mortgage rate adjustment for each loan-to-value ratio.

    The adjustment steps up at loan-to-value ratios of 60%, 75%, 85%, and 90%.
    """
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
    max_ltv: float = 1.0,
) -> float:
    """Return the highest home price that a loan and savings can buy.

    Args:
        max_loan: Largest mortgage available.
        usable_pool: Savings available for the purchase.
        other_fees: Moving costs other than property transaction tax.
        jurisdiction: Country rules for the property transaction tax. Defaults to the UK.
        max_ltv: Largest loan as a share of the price.

    Returns:
        The price left after the fees and the transaction tax on that price, or 0.
    """
    jur = jurisdiction or UKJurisdiction()
    budget = max_loan + usable_pool - other_fees
    price = max(0.0, budget - 35_000.0)
    for _ in range(25):
        price = max(0.0, budget - jur.property_transaction_tax(price))
    if max_ltv * price >= max_loan:
        return price
    spare = usable_pool - other_fees
    if spare <= 0.0:
        return 0.0

    def affordable(candidate: float) -> bool:
        loan = min(max_loan, max_ltv * candidate)
        return loan + spare >= candidate + jur.property_transaction_tax(candidate)

    low, high = 0.0, price
    for _ in range(60):
        middle = (low + high) / 2.0
        if affordable(middle):
            low = middle
        else:
            high = middle
    return low


def monthly_pmt(
    principal: np.ndarray, annual_rate: np.ndarray, rem_months: np.ndarray
) -> np.ndarray:
    """Return the monthly payment that repays `principal` over `rem_months` months."""
    r = annual_rate / 12.0
    factor = (1.0 + r) ** rem_months
    if np.any(r == 0.0):
        with np.errstate(divide="ignore", invalid="ignore"):
            payment = principal * (r * factor) / (factor - 1.0)
        return np.where(r == 0.0, principal / rem_months, payment)
    return principal * (r * factor) / (factor - 1.0)


def mortgage_cash_payment(
    balance: np.ndarray, annual_rate: np.ndarray, payment: np.ndarray
) -> np.ndarray:
    """Return the cash charged this month, capped at the amount still owed.

    The amount still owed is the opening balance plus that month's interest. A zero balance
    charges nothing. A payment that would clear the loan charges only what is still owed.
    """
    owed = np.maximum(0.0, balance + balance * (annual_rate / 12.0))
    return np.minimum(np.maximum(payment, 0.0), owed)


def mortgage_closing_balance(
    balance: np.ndarray, annual_rate: np.ndarray, payment: np.ndarray
) -> np.ndarray:
    """Return the balance after this month's interest and cash charge.

    Interest is added, then the cash charged this month is taken off. A payment smaller
    than the interest raises the balance by the unpaid interest. The balance does not go
    below zero.
    """
    interest = balance * (annual_rate / 12.0)
    charged = mortgage_cash_payment(balance, annual_rate, payment)
    return np.maximum(0.0, balance + interest - charged)


def loan_for_payment(payment: float | np.ndarray, annual_rate: np.ndarray, term: int) -> np.ndarray:
    """Return the loan that a monthly `payment` repays over `term` months."""
    r_m = annual_rate / 12.0
    with np.errstate(divide="ignore", invalid="ignore"):
        loan = payment * ((1.0 + r_m) ** term - 1.0) / (r_m * (1.0 + r_m) ** term)
    if np.any(r_m == 0.0):
        return np.where(r_m == 0.0, payment * term, loan)
    return loan
