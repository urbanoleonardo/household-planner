"""Tests for the UK jurisdiction rules, using invented incomes and prices."""

import numpy as np
import pytest

from household_planner.jurisdictions.base import Jurisdiction
from household_planner.jurisdictions.uk import UKJurisdiction


@pytest.fixture
def uk() -> Jurisdiction:
    """Return the UK jurisdiction through the shared protocol."""
    return UKJurisdiction()


def test_uk_defaults(uk: Jurisdiction) -> None:
    """Check the UK code, currency, and pension limits."""
    assert uk.code == "uk"
    assert uk.currency == "GBP"
    assert uk.pension_access_age == 57
    assert uk.state_pension_age == 68
    assert uk.annual_pension_allowance == 60_000.0
    assert uk.childcare_income_limit == 100_000.0


def test_net_pay_without_pension(uk: Jurisdiction) -> None:
    """Check net pay across the tax and NI bands, including the allowance taper."""
    gross = np.array([10_000.0, 30_000.0, 80_000.0, 110_000.0, 200_000.0])

    net, contribution = uk.net_pay(gross)

    np.testing.assert_allclose(net, [10_000.0, 25_119.6, 56_957.4, 72_357.4, 117_786.4])
    np.testing.assert_array_equal(contribution, np.zeros_like(gross))


@pytest.mark.parametrize(
    ("salary_sacrifice", "expected_net"),
    [(True, 30_015.6), (False, 29_759.6)],
)
def test_net_pay_with_pension_contribution(
    uk: Jurisdiction, salary_sacrifice: bool, expected_net: float
) -> None:
    """Check that only salary sacrifice reduces NI on pension contributions."""
    gross = np.array([40_000.0])

    net, contribution = uk.net_pay(gross, emp_pension_pct=0.08, salary_sacrifice=salary_sacrifice)

    np.testing.assert_allclose(net, [expected_net])
    np.testing.assert_allclose(contribution, [3_200.0])


def test_net_pay_with_extra_sacrifice(uk: Jurisdiction) -> None:
    """Check that per-path extra sacrifice adds to the percentage contribution."""
    gross = np.array([120_000.0, 120_000.0])
    extra = np.array([8_000.0, 0.0])

    net, contribution = uk.net_pay(gross, emp_pension_pct=0.10, extra_sacrifice=extra)

    np.testing.assert_allclose(contribution, [20_000.0, 12_000.0])
    np.testing.assert_allclose(net, [68_557.4, 71_597.4])


def test_net_pay_with_scalar_extra_sacrifice(uk: Jurisdiction) -> None:
    """Check that a scalar extra sacrifice applies to every path."""
    gross = np.array([40_000.0, 40_000.0])

    net, contribution = uk.net_pay(gross, extra_sacrifice=3_200.0)

    np.testing.assert_allclose(contribution, [3_200.0, 3_200.0])
    np.testing.assert_allclose(net, [30_015.6, 30_015.6])


@pytest.mark.parametrize(
    ("price", "expected_sdlt"),
    [
        (90_000.0, 0.0),
        (125_000.0, 0.0),
        (200_000.0, 1_500.0),
        (250_000.0, 2_500.0),
        (400_000.0, 10_000.0),
        (925_000.0, 36_250.0),
        (1_100_000.0, 53_750.0),
    ],
)
def test_property_transaction_tax(uk: Jurisdiction, price: float, expected_sdlt: float) -> None:
    """Check SDLT below, at, and above each band threshold."""
    assert uk.property_transaction_tax(price) == pytest.approx(expected_sdlt)


def test_extra_pay_after_tax(uk: Jurisdiction) -> None:
    """Check the marginal charge on extra pay, with and without salary sacrifice."""
    gross = np.array([30_000.0, 45_000.0, 60_000.0, 100_000.0, 120_000.0, 150_000.0])
    extra = np.array([5_000.0, 10_000.0, 10_000.0, 10_000.0, 10_000.0, 10_000.0])
    none = np.zeros(6)

    cash = uk.extra_pay_after_tax(gross, none, extra, none)

    np.testing.assert_allclose(extra - cash, [1_400.0, 3_462.2, 4_200.0, 6_200.0, 5_471.0, 4_700.0])
    one = np.ones(1)
    for sacrifice, expected in ((True, 8_410.0), (False, 8_300.0)):
        cash = uk.extra_pay_after_tax(
            one * 90_000.0, one * 4_500.0, one * 20_000.0, one * 5_500.0, sacrifice
        )
        np.testing.assert_allclose(cash, [expected])
