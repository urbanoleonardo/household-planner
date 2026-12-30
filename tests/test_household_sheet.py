"""Tests for the household sheet layout and the synthetic snapshot tables."""

import csv
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
LAYOUT = ROOT / "docs" / "household-sheet.md"
SNAPSHOT = ROOT / "tests" / "household_sheet"
EXAMPLE = ROOT / "configs" / "example_household.yaml"
README = ROOT / "README.md"

TYPES = (
    "Everyday costs",
    "Bill",
    "Can cut",
    "Estate charge",
    "Rent",
    "Mortgage payment",
    "Mortgage overpayment",
    "Set-aside",
    "Goal",
    "Pocket",
    "Cash saving",
    "Invested saving",
)
HEADERS = {
    "today.csv": ["Field", "Value"],
    "people.csv": ["Name", "Id", "Pension (£)"],
    "income.csv": [
        "Person",
        "Id",
        "Yearly salary before tax (£)",
        "Pension from pay (%)",
        "Employer pension (%)",
        "Bonus (%)",
        "Bonus amount (£)",
        "Bonus paid in",
    ],
    "budget_lines.csv": ["Name", "Type", "Monthly (£)", "Id", "Target (£)", "Due month"],
    "more.csv": ["Field", "Person", "Value"],
}
SPENT_TYPES = {
    "Everyday costs",
    "Bill",
    "Can cut",
    "Estate charge",
    "Rent",
    "Mortgage payment",
    "Set-aside",
    "Goal",
}


def _layout() -> str:
    """Return the household sheet layout as one line of collapsed whitespace."""
    return " ".join(LAYOUT.read_text(encoding="utf-8").split())


def _example() -> dict[str, Any]:
    """Return the synthetic example household."""
    loaded = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _table(name: str) -> list[dict[str, str]]:
    """Return one snapshot table as a list of row mappings."""
    with (SNAPSHOT / name).open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == HEADERS[name]
        return list(reader)


def _today() -> dict[str, str]:
    """Return the Today snapshot as a field-to-value mapping."""
    return {row["Field"]: row["Value"] for row in _table("today.csv")}


def _more() -> dict[tuple[str, str], str]:
    """Return the More snapshot keyed by field and person."""
    return {(row["Field"], row["Person"]): row["Value"] for row in _table("more.csv")}


def test_layout_covers_each_tab_and_the_fill_rules() -> None:
    """Check that the layout describes every tab, the legend, and the amount rules."""
    text = _layout()

    for tab in ("Budget", "Today", "Income", "Month", "More"):
        assert tab in text
    assert "Typed" in text and "Formula" in text and "Mismatch" in text
    assert "Name" in text and "Type" in text and "Monthly (£)" in text
    assert "Today and Income are required before a snapshot can replace a starting setup" in text
    assert "Month" in text and "tracking only" in text and "not part of the snapshot" in text
    assert "filled sheet, the CSV export, and any converted household file stay outside" in text
    assert "does not infer a type from the name" in text
    for line_type in TYPES:
        assert line_type in text
    for name in HEADERS:
        assert f"`{name}`" in text
    for headers in HEADERS.values():
        for header in headers:
            assert header in text


def test_readme_points_at_the_layout() -> None:
    """Check that the README links the household sheet layout."""
    readme = README.read_text(encoding="utf-8")

    assert "[Household sheet](docs/household-sheet.md)" in readme


def test_snapshot_tables_use_the_layout_headers() -> None:
    """Check that every named snapshot file exists and uses the documented headers."""
    present = {path.name for path in SNAPSHOT.glob("*.csv")}

    assert present == set(HEADERS)
    for name in HEADERS:
        assert _table(name)


def test_snapshot_lines_use_approved_types_and_resolved_amounts() -> None:
    """Check that each Budget line has an approved type and a resolved monthly amount."""
    rows = _table("budget_lines.csv")
    layout = LAYOUT.read_text(encoding="utf-8")

    assert rows
    for row in rows:
        assert row["Type"] in TYPES
        assert row["Name"]
        monthly = float(row["Monthly (£)"])
        assert monthly >= 0
        assert "formula" not in row["Monthly (£)"].lower()
        assert "mismatch" not in row["Monthly (£)"].lower()
        assert row["Name"] in layout
        assert row["Type"] in layout


def test_month_actuals_are_absent_from_the_snapshot() -> None:
    """Check that Month tracking columns are not exported as snapshot tables."""
    names = {path.name for path in SNAPSHOT.iterdir()}
    text = " ".join(path.read_text(encoding="utf-8") for path in SNAPSHOT.glob("*.csv"))

    assert names == set(HEADERS)
    assert "actual" not in text.lower()
    assert "March 2030" not in text
    assert "February 2030" not in text


def test_snapshot_matches_the_synthetic_household() -> None:
    """Check that Today, people, Income, housing, and More follow the example household."""
    example = _example()
    today = _today()
    people = {row["Id"]: row for row in _table("people.csv")}
    income = _table("income.csv")
    lines = {row["Name"]: row for row in _table("budget_lines.csv")}
    more = _more()
    partner = example["members"][1]
    job = partner["current_job"]
    mortgage = example["mortgage"]
    spending = example["spending"]

    assert today["Country"] == "United Kingdom"
    assert today["As of"] == example["start_month"]
    assert float(today["Emergency cash (£)"]) == example["starting_balances"]["cash_gbp"]
    assert float(today["Invested savings (£)"]) == example["starting_balances"]["isa_gbp"]
    assert float(today["Purchase price (£)"]) == mortgage["purchase_price_gbp"]
    assert float(today["Outstanding balance (£)"]) == mortgage["current_balance_gbp"]
    assert today["Interest rate (%)"] == f"{mortgage['initial_rate'] * 100:.2f}"
    assert int(today["Remaining term (months)"]) == mortgage["remaining_months"]
    assert float(today["Monthly payment (£)"]) == mortgage["monthly_payment_gbp"]
    assert float(lines["Mortgage payment"]["Monthly (£)"]) == mortgage["monthly_payment_gbp"]

    for member in example["members"]:
        row = people[member["id"]]
        assert row["Name"] == member["name"]
        assert float(row["Pension (£)"]) == member["pension_gbp"]
        assert float(today[f"Pension, {member['name']} (£)"]) == member["pension_gbp"]

    assert example["members"][0].get("current_job") is None
    assert len(income) == 1
    assert income[0]["Person"] == partner["name"]
    assert income[0]["Id"] == partner["id"]
    assert float(income[0]["Yearly salary before tax (£)"]) == job["base_salary_gbp"]
    assert income[0]["Pension from pay (%)"] == f"{job['employee_pension_pct'] * 100:.2f}"
    assert income[0]["Employer pension (%)"] == f"{job['employer_pension_pct'] * 100:.2f}"
    assert income[0]["Bonus (%)"] == f"{job['bonus_target_pct'] * 100:.2f}"
    assert income[0]["Bonus amount (£)"] == ""
    assert income[0]["Bonus paid in"] == "April"

    assert (
        float(lines["Estate charge"]["Monthly (£)"])
        == example["estate_charge"]["initial_monthly_gbp"]
    )
    pots = {pot["id"]: pot for pot in example["savings_pots"]}
    pocket = lines["Savings pot"]
    assert pocket["Id"] == "savings_pot"
    assert float(pocket["Monthly (£)"]) == pots["savings_pot"]["monthly_gbp"]
    assert float(pocket["Target (£)"]) == pots["savings_pot"]["target_gbp"]

    items = {item["id"]: item for item in spending["items"]}
    for name, item_id in (("Holiday", "holiday"), ("New laptop", "laptop"), ("Gifts", "gifts")):
        assert lines[name]["Id"] == item_id
        assert float(lines[name]["Monthly (£)"]) == items[item_id]["monthly_gbp"]

    everyday = sum(
        float(row["Monthly (£)"])
        for row in _table("budget_lines.csv")
        if row["Type"] == "Everyday costs"
    )
    bills = sum(
        float(row["Monthly (£)"]) for row in _table("budget_lines.csv") if row["Type"] == "Bill"
    )
    can_cut = sum(
        float(row["Monthly (£)"]) for row in _table("budget_lines.csv") if row["Type"] == "Can cut"
    )
    assert everyday == spending["living_monthly_gbp"]
    assert bills == spending["fixed_bills_monthly_gbp"]
    assert can_cut == pytest.approx(spending["discretionary_monthly_gbp"])

    assert float(more[("Lowest living costs", "")]) == spending["living_floor_monthly_gbp"]
    assert (
        float(more[("Monthly variation in living costs", "")]) == spending["living_noise_std_gbp"]
    )
    assert more[("Yearly chance of an unexpected cost", "")] == (
        f"{spending['shock_annual_probability'] * 100:.2f}"
    )
    assert float(more[("Smallest one-off cost", "")]) == spending["shock_min_gbp"]
    assert float(more[("Largest one-off cost", "")]) == spending["shock_max_gbp"]
    fund = example["emergency_fund"]
    assert float(more[("Emergency fund target", "")]) == fund["initial_target_gbp"]
    assert float(more[("Later target", "")]) == fund["later_target_gbp"]
    assert more[("Later target from", "")] == "2035-01"
    assert float(more[("Warn when cash falls below", "")]) == fund["cash_stress_threshold_gbp"]
    remortgage = mortgage["remortgage"]
    assert more[("Remortgage this home", "")] == "On"
    assert (
        float(more[("Monthly saving toward the remortgage paydown", "")])
        == remortgage["ltv_pot_monthly_gbp"]
    )
    assert more[("Salary growth", "Partner")] == f"{job['salary_growth_mean'] * 100:.2f}"
    assert more[("Pay rules", "Partner")] == "Flat salary (no growth or RSUs)"
    assert more[("Current fixed rate ends", "")] == "2032-01"


def test_plan_lines_that_stay_off_the_starting_setup_are_still_exported() -> None:
    """Check that Cash saving and Invested saving publish a resolved monthly amount."""
    lines = {row["Name"]: row for row in _table("budget_lines.csv")}

    assert lines["Emergency cash top-up"]["Type"] == "Cash saving"
    assert float(lines["Emergency cash top-up"]["Monthly (£)"]) == 400
    assert lines["Invested top-up"]["Type"] == "Invested saving"
    assert float(lines["Invested top-up"]["Monthly (£)"]) == 100
    spent = sum(
        float(row["Monthly (£)"])
        for row in _table("budget_lines.csv")
        if row["Type"] in SPENT_TYPES
    )
    assert spent == pytest.approx(3631.22)


def test_snapshot_uses_the_synthetic_household_names() -> None:
    """Check that the layout and snapshot use the synthetic household names."""
    layout = LAYOUT.read_text(encoding="utf-8")
    people = {row["Name"] for row in _table("people.csv")}

    assert people == {"Primary earner", "Partner"}
    assert "Primary earner" in layout
    assert "Partner" in layout
    assert "3200" in layout
    assert "2800" in layout
    assert "Employer names stay off the required fields." in _layout()


def test_layout_keeps_the_household_fill_rules() -> None:
    """Check that Pocket, Set-aside, Goal, Today, Month, and More stay fillable."""
    text = _layout()
    layout = LAYOUT.read_text(encoding="utf-8")

    assert "Set-aside is money saved to spend on a bill" in text
    assert "Goal is money saved to spend on a named plan" in text
    assert "belongs under Kept money, with type Pocket" in text
    assert "Cash saving and Invested saving are this month's plan to add money" in text
    assert "They are not the balances on Today" in text
    assert "Emergency cash and Invested savings are what the household holds now" in text
    assert "Cost divided by 12" in text
    assert "Gifts | Set-aside | formula, 21.23 | 254.76 |" in layout
    assert "A Goal can be filled with a typed Monthly alone" in text
    assert "Each pension is typed once" in text
    assert "Id is left blank unless it is already filled, or derived from the display name" in text
    assert "| Primary earner | primary |" in layout
    assert "| Partner | partner |" in layout
    assert "| Primary earner | primary | 40000 |" not in layout
    assert "January 2030 actual (£)" in layout
    assert "| Gifts | Set-aside | typed |" in layout
    assert "Paid in is this month's amount put into that Pocket, Set-aside, or Goal" in text
    assert "They are loan settings, not job settings" in text
    assert "Repeat the job rows for each person who has a current job" in text
    job_table = layout.split("Partner's current job:")[1].split("## Snapshot export")[0]
    assert "Current fixed rate ends" not in job_table
    assert "Paydown limit" not in job_table
    remortgage_table = layout.split("Remortgage settings apply")[1].split("Repeat the job rows")[0]
    assert "Current fixed rate ends" in remortgage_table
    assert "Salary growth" not in remortgage_table
