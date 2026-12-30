"""Tests for mortgage payments, LTV spreads, and house budgets, using invented values."""

import numpy as np
import pytest

from household_planner.jurisdictions.uk import UKJurisdiction
from household_planner.tax_and_mortgage import (
    ltv_rate_spread,
    monthly_pmt,
    mortgage_cash_payment,
    mortgage_closing_balance,
    solve_max_house,
)


class FlatTaxJurisdiction(UKJurisdiction):
    """Invented jurisdiction with a flat 4% property transaction tax."""

    def property_transaction_tax(self, price: float) -> float:
        return price * 0.04


def test_monthly_pmt() -> None:
    """Check the repayment on each path for different loans, rates, and terms."""
    principal = np.array([200_000.0, 120_000.0, 50_000.0])
    annual_rate = np.array([0.06, 0.03, 0.12])
    rem_months = np.array([300.0, 180.0, 12.0])

    payment = monthly_pmt(principal, annual_rate, rem_months)

    np.testing.assert_allclose(payment, [1_288.602803, 828.697968, 4_442.439434])


def test_mortgage_cash_payment_caps_at_the_amount_still_owed() -> None:
    """Check that a payoff month charges only what is still owed, including interest."""
    balance = np.array([1_000.0, 0.0, 320_000.0])
    annual_rate = np.array([0.045, 0.045, 0.045])
    payment = np.array([1_778.66, 1_778.66, 1_778.66])

    charged = mortgage_cash_payment(balance, annual_rate, payment)

    np.testing.assert_allclose(charged, [1_003.75, 0.0, 1_778.66])


def test_mortgage_closing_balance_adds_unpaid_interest() -> None:
    """Check that a payment smaller than the interest raises the balance."""
    balance = np.array([10_000.0, 10_000.0, 320_000.0, 1_000.0, 0.0])
    annual_rate = np.array([0.045, 0.045, 0.045, 0.045, 0.045])
    payment = np.array([20.0, 0.0, 1_778.66, 1_778.66, 1_778.66])

    closing = mortgage_closing_balance(balance, annual_rate, payment)

    np.testing.assert_allclose(closing, [10_017.50, 10_037.50, 319_421.34, 0.0, 0.0])


@pytest.mark.parametrize(
    ("ltv", "expected_spread"),
    [
        (0.40, -0.0024),
        (0.60, -0.0024),
        (0.61, -0.0014),
        (0.75, -0.0014),
        (0.76, 0.0000),
        (0.85, 0.0000),
        (0.86, 0.0015),
        (0.90, 0.0015),
        (0.91, 0.0035),
        (1.05, 0.0035),
    ],
)
def test_ltv_rate_spread(ltv: float, expected_spread: float) -> None:
    """Check the rate spread inside and at the upper edge of each LTV band."""
    np.testing.assert_array_equal(ltv_rate_spread(np.array([ltv])), [expected_spread])


def test_solve_max_house_with_default_jurisdiction() -> None:
    """Check that price plus UK SDLT equals the loan and deposit less fees."""
    price = solve_max_house(max_loan=320_000.0, usable_pool=100_000.0, other_fees=8_000.0)

    assert price == pytest.approx(401_904.761905)
    assert price + UKJurisdiction().property_transaction_tax(price) == pytest.approx(412_000.0)


def test_solve_max_house_with_given_jurisdiction() -> None:
    """Check that the house budget uses the given jurisdiction's transaction tax."""
    price = solve_max_house(250_000.0, 70_000.0, 8_000.0, FlatTaxJurisdiction())

    assert price == pytest.approx(300_000.0)


def test_solve_max_house_floors_at_zero() -> None:
    """Check that fees above the available funds give a zero house budget."""
    assert solve_max_house(max_loan=2_000.0, usable_pool=1_000.0, other_fees=8_000.0) == 0.0


def test_solve_max_house_requires_fees() -> None:
    """Check that the fees argument has no default."""
    with pytest.raises(TypeError, match="other_fees"):
        solve_max_house(max_loan=320_000.0, usable_pool=100_000.0)  # type: ignore[call-arg]
