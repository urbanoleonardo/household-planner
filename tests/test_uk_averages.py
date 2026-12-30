"""Tests for the published UK average figures."""

from decimal import Decimal
from pathlib import Path

import pytest

from household_planner.config_io import REPOSITORY_ROOT
from household_planner.uk_averages import (
    download_sources,
    normalize_code,
    parse_house_price,
    repayment_payment,
    spending_from_family_spending,
    weekly_to_monthly,
)


def test_weekly_amounts_become_monthly_amounts() -> None:
    """Check the 52/12 conversion used for spending and childcare."""
    assert weekly_to_monthly("249.30") == Decimal("1080.30")
    assert weekly_to_monthly("1.50") == Decimal("6.50")
    assert weekly_to_monthly("148.82") == Decimal("644.89")
    assert weekly_to_monthly("132.72") == Decimal("575.12")


def test_repayment_payment_matches_the_published_balance_and_rate() -> None:
    """Check the repayment on the UK Finance balance and the Bank of England rate."""
    payment = repayment_payment(Decimal(175655), Decimal("0.0404"), 300)

    assert payment == Decimal("931.06")


def test_family_spending_maps_onto_the_household_items() -> None:
    """Check the Family Spending mapping, including the discretionary remainder."""
    amounts = {
        "1": Decimal("73.70"),
        "3": Decimal("18.00"),
        "5": Decimal("40.60"),
        "6": Decimal("11.90"),
        "7": Decimal("96.40"),
        "10": Decimal("8.70"),
        "4.2": Decimal("11.90"),
        "4.3": Decimal("12.90"),
        "4.4": Decimal("35.90"),
        "8": Decimal("22.40"),
        "12.4.1": Decimal("6.30"),
        "12.5.2.1": Decimal("0.50"),
        "13.1.2": Decimal("1.00"),
        "13.1.3": Decimal("32.30"),
        "9.6": Decimal("35.40"),
        "11.2.1": Decimal("7.60"),
        "11.2.2": Decimal("6.80"),
        "13.3.1": Decimal("8.50"),
        "9.1.2.7": Decimal("1.50"),
        "13.4.2.1": Decimal("4.90"),
        "4.1.3": Decimal("57.70"),
        "13.1.1": Decimal("30.40"),
        "total": Decimal("676.60"),
    }

    spending = spending_from_family_spending(amounts)

    assert spending["living"] == Decimal("1080.30")
    assert spending["fixed_bills"] == Decimal("533.87")
    assert spending["holiday"] == Decimal("252.63")
    assert spending["laptop"] == Decimal("6.50")
    assert spending["gifts"] == Decimal("21.23")
    assert spending["discretionary"] == Decimal("655.63")


def test_excel_codes_round_back_to_family_spending_categories() -> None:
    """Check that spreadsheet rounding does not lose a category such as 4.4."""
    assert normalize_code("4.4000000000000004") == "4.4"
    assert normalize_code("1.1000000000000001") == "1.1"
    assert normalize_code("9.1.2.7") == "9.1.2.7"


def test_house_price_comes_from_the_stored_index() -> None:
    """Check that the UK average is read from the repository series."""
    assert parse_house_price() == Decimal(272566)


def test_download_folder_must_stay_outside_the_repository(tmp_path: Path) -> None:
    """Check that published downloads cannot be written inside the repository."""
    with pytest.raises(ValueError, match="outside the repository"):
        download_sources(REPOSITORY_ROOT / "data")

    outside = tmp_path / "averages"
    outside.mkdir()
    for name in (
        "family_spending.xlsx",
        "ashe.zip",
        "was_percentiles.xlsx",
        "pension.xlsx",
        "boe_cfmz6k6.csv",
        "hpi_buyers.csv",
        "ukfinance.html",
        "coram.pdf",
    ):
        (outside / name).write_text("cached", encoding="utf-8")

    assert download_sources(outside) == outside.resolve()
