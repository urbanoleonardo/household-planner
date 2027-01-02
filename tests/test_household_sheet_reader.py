"""Tests for reading a snapshot and merging it into a household file."""

import csv
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml

from household_planner import household_sheet
from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    EventSchema,
    load_event_household,
    load_market_priors,
)
from household_planner.config_io import REPOSITORY_ROOT, event_household_to_mapping
from household_planner.engine import run_simulation
from household_planner.events import REGISTRY, housing
from household_planner.events.base import EventConfig, Timing
from household_planner.events.scenario import load_scenarios
from household_planner.household_sheet import FIRST_SCENARIO, SnapshotError, merge_snapshot
from household_planner.ledger import Outflow
from household_planner.trace import MonthTrace
from tests.example_fixture import EARLIER_EXAMPLE

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "tests" / "household_sheet"
EXAMPLE = EARLIER_EXAMPLE
SCHEMA = EventSchema(EventConfig, Timing, REGISTRY.config_types())
MARKET = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
RENT = 1_400.0
N_PATHS = 8
LOAN_TODAY_FIELDS = (
    "Purchase price (£)",
    "Outstanding balance (£)",
    "Interest rate (%)",
    "Remaining term (months)",
    "Monthly payment (£)",
)
REMORTGAGE_MORE_FIELDS = (
    "Remortgage this home",
    "Monthly saving toward the remortgage paydown",
    "Current fixed rate ends",
    "Target loan-to-value",
    "Later fixed rates last",
    "Lump-sum paydown",
    "Paydown limit",
)


def _copy_snapshot(destination: Path) -> Path:
    """Copy the synthetic snapshot tables into a temporary folder."""
    shutil.copytree(SNAPSHOT, destination)
    return destination


def _rewrite(path: Path, rows: list[dict[str, str]]) -> None:
    """Replace a snapshot table with the given rows, keeping its headers."""
    with path.open(encoding="utf-8", newline="") as handle:
        headers = csv.DictReader(handle).fieldnames
    assert headers is not None
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def _rows(path: Path) -> list[dict[str, str]]:
    """Return one snapshot table as row mappings."""
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _load(path: Path):
    """Load a written household file with the current loader."""
    return load_event_household(path, SCHEMA)


def _rent_snapshot(destination: Path) -> Path:
    """Copy the synthetic snapshot and turn it into a Rent snapshot."""
    snapshot = _copy_snapshot(destination)
    rows = _rows(snapshot / "budget_lines.csv")
    for row in rows:
        if row["Type"] == "Mortgage payment":
            row["Type"] = "Rent"
            row["Name"] = "Rent"
            row["Monthly (£)"] = "1400"
    _rewrite(snapshot / "budget_lines.csv", rows)
    today = [row for row in _rows(snapshot / "today.csv") if row["Field"] not in LOAN_TODAY_FIELDS]
    _rewrite(snapshot / "today.csv", today)
    more = [
        row for row in _rows(snapshot / "more.csv") if row["Field"] not in REMORTGAGE_MORE_FIELDS
    ]
    _rewrite(snapshot / "more.csv", more)
    return snapshot


def _traced(path: Path, months: int) -> list[MonthTrace]:
    """Run the first scenario of a written household and return each month's trace."""
    traces: list[MonthTrace] = []
    run_simulation(
        load_scenarios(path)[0],
        MARKET,
        n_paths=N_PATHS,
        months=months,
        seed=7,
        trace=traces.append,
    )
    return traces


def _capture_budget(monkeypatch: pytest.MonkeyPatch) -> dict[str, float]:
    """Record the loan and usable savings passed to the house-budget solver."""
    seen: dict[str, float] = {}
    original = housing.solve_max_house

    def capture(
        max_loan: float, usable: float, fees: float, jurisdiction: Any, max_ltv: float
    ) -> float:
        seen["loan"] = max_loan
        seen["usable"] = usable
        return original(max_loan, usable, fees, jurisdiction, max_ltv)

    monkeypatch.setattr(housing, "solve_max_house", capture)
    return seen


def test_synthetic_mortgage_snapshot_writes_a_loadable_household(tmp_path: Path) -> None:
    """Check that the synthetic mortgage snapshot writes the snapshot's starting values."""
    written = merge_snapshot(SNAPSHOT, tmp_path / "household.yaml", household=EXAMPLE)
    loaded = _load(written)
    example = load_event_household(EXAMPLE, SCHEMA)
    household = loaded.household
    partner = household.members[1]
    job = partner.current_job
    today = {row["Field"]: row["Value"] for row in _rows(SNAPSHOT / "today.csv")}
    income = _rows(SNAPSHOT / "income.csv")[0]
    lines = {row["Name"]: row for row in _rows(SNAPSHOT / "budget_lines.csv")}

    assert written == tmp_path / "household.yaml"
    assert loaded.start_month == today["As of"]
    assert household.country == "uk"
    assert household.starting_balances.cash_gbp == float(today["Emergency cash (£)"])
    assert household.starting_balances.isa_gbp == float(today["Invested savings (£)"])
    assert household.members[0].id == "primary"
    assert household.members[0].name == "Primary earner"
    assert household.members[0].pension_gbp == 19700
    assert partner.id == "partner"
    assert partner.pension_gbp == 19700
    assert job is not None
    assert job.config.base_salary_gbp == float(income["Yearly salary before tax (£)"])
    assert job.config.employee_pension_pct == 0.03
    assert job.config.employer_pension_pct == 0.05
    assert job.config.bonus_target_pct == 0.08
    assert job.config.bonus_month_of_year == 3
    assert household.spending.living_monthly_gbp == 1080.30
    assert household.spending.fixed_bills_monthly_gbp == 533.87
    assert household.spending.discretionary_monthly_gbp == pytest.approx(655.63)
    items = {item.id: item for item in household.spending.items}
    assert items["holiday"].monthly_gbp == float(lines["Holiday"]["Monthly (£)"])
    assert items["holiday"].end == 12
    assert items["laptop"].monthly_gbp == float(lines["New laptop"]["Monthly (£)"])
    assert items["laptop"].end == 12
    assert items["gifts"].monthly_gbp == float(lines["Gifts"]["Monthly (£)"])
    assert items["gifts"].end == 120
    assert household.savings_pots[0].id == "savings_pot"
    assert household.savings_pots[0].monthly_gbp == 500
    assert household.savings_pots[0].target_gbp == 4000
    assert household.estate_charge.initial_monthly_gbp == 150
    assert household.rent is None
    assert household.mortgage is not None
    assert example.household.mortgage is not None
    assert household.mortgage.purchase_price_gbp == 272566
    assert household.mortgage.current_balance_gbp == 175655
    assert household.mortgage.initial_rate == 0.0404
    assert household.mortgage.remaining_months == 300
    assert household.mortgage.monthly_payment_gbp == 931.06
    assert loaded.shared_events == example.shared_events
    assert loaded.scenarios == example.scenarios
    assert loaded.simulation_months == example.simulation_months
    assert household.mortgage.remortgage == example.household.mortgage.remortgage
    assert household.estate_charge.index_type == example.household.estate_charge.index_type


def test_merge_without_a_household_file_starts_from_the_synthetic_example(tmp_path: Path) -> None:
    """Check that a first-time merge uses the synthetic example for fields the sheet omits."""
    written = merge_snapshot(SNAPSHOT, tmp_path)
    loaded = _load(written)
    example = load_event_household(EXAMPLE, SCHEMA)

    assert written == tmp_path / "household.yaml"
    assert loaded.household.spending.living_floor_monthly_gbp == (
        example.household.spending.living_floor_monthly_gbp
    )
    assert loaded.household.members[1].current_job is not None
    assert loaded.household.members[1].current_job.config.pay_rules == "flat_salary"
    assert loaded.simulation_months == example.simulation_months


def test_first_merge_takes_no_jobs_or_plans_from_the_example(tmp_path: Path) -> None:
    """Check that a first-time merge leaves out the example's jobs, events, and scenarios."""
    example = _load(DEFAULT_CONFIG_FOLDER / "example_household.yaml")
    assert example.household.members[0].current_job is not None

    written = merge_snapshot(SNAPSHOT, tmp_path)
    loaded = _load(written)

    assert loaded.household.members[0].current_job is None
    assert loaded.shared_events == ()
    (scenario,) = loaded.scenarios
    assert scenario.name == FIRST_SCENARIO
    assert (scenario.events, scenario.remove_events, scenario.overrides) == ((), (), ())
    assert _traced(written, 2)


def test_first_merge_builds_each_job_from_the_snapshot_alone(tmp_path: Path) -> None:
    """Check that job settings the snapshot omits stay empty in a first-time merge."""
    snapshot = _copy_snapshot(tmp_path / "snapshot")
    (row,) = _rows(snapshot / "income.csv")
    blank = {key: "" for key in row}
    _rewrite(
        snapshot / "income.csv",
        [
            blank
            | {"Person": "Primary earner", "Id": "primary", "Yearly salary before tax (£)": "30000"}
        ],
    )
    more = [item for item in _rows(snapshot / "more.csv") if not item["Person"]]
    _rewrite(snapshot / "more.csv", more)

    with pytest.raises(SnapshotError, match="missing Pay rules"):
        merge_snapshot(snapshot, tmp_path / "household.yaml")

    more.append({"Field": "Pay rules", "Person": "Primary earner", "Value": "full"})
    _rewrite(snapshot / "more.csv", more)
    primary, partner = _load(
        merge_snapshot(snapshot, tmp_path / "household.yaml")
    ).household.members

    assert partner.current_job is None
    assert primary.current_job is not None
    job = primary.current_job.config
    assert job.base_salary_gbp == 30000
    assert job.salary_growth_mean is None
    assert job.bonus_target_pct is None
    assert job.employee_pension_pct is None
    assert job.employer_pension_pct is None
    assert job.paid_parental_leave_weeks is None


def test_first_merge_ignores_changes_to_example_jobs_and_plans(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that two examples that differ only in jobs and plans give the same first merge."""
    current = merge_snapshot(SNAPSHOT, tmp_path / "current.yaml")
    monkeypatch.setattr(household_sheet, "EXAMPLE_HOUSEHOLD", EARLIER_EXAMPLE)
    earlier = merge_snapshot(SNAPSHOT, tmp_path / "earlier.yaml")

    assert current.read_text(encoding="utf-8") == earlier.read_text(encoding="utf-8")


def test_merge_into_a_named_file_keeps_its_jobs(tmp_path: Path) -> None:
    """Check that a named household file keeps the job of a person with no Income row."""
    base = DEFAULT_CONFIG_FOLDER / "example_household.yaml"

    loaded = _load(merge_snapshot(SNAPSHOT, tmp_path / "household.yaml", household=base))

    assert loaded.household.members[0].current_job == _load(base).household.members[0].current_job


def test_budget_only_folder_is_refused(tmp_path: Path) -> None:
    """Check that a Budget-only folder cannot replace a starting setup."""
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    shutil.copy(SNAPSHOT / "budget_lines.csv", snapshot / "budget_lines.csv")
    destination = tmp_path / "household.yaml"

    with pytest.raises(SnapshotError, match="today.csv and income.csv must be present"):
        merge_snapshot(snapshot, destination)

    assert not destination.exists()


def test_blank_or_unknown_type_is_an_error(tmp_path: Path) -> None:
    """Check that a blank type or a type outside the list is an error."""
    snapshot = _copy_snapshot(tmp_path / "snapshot")
    rows = _rows(snapshot / "budget_lines.csv")
    rows[0]["Type"] = ""
    _rewrite(snapshot / "budget_lines.csv", rows)

    with pytest.raises(SnapshotError, match="Type"):
        merge_snapshot(snapshot, tmp_path / "blank.yaml")

    rows[0]["Type"] = "Groceries"
    _rewrite(snapshot / "budget_lines.csv", rows)
    with pytest.raises(SnapshotError, match="outside the approved list"):
        merge_snapshot(snapshot, tmp_path / "unknown.yaml")


def test_type_is_not_inferred_from_the_name(tmp_path: Path) -> None:
    """Check that a Bill named like a pocket stays a Bill."""
    snapshot = _copy_snapshot(tmp_path / "snapshot")
    rows = _rows(snapshot / "budget_lines.csv")
    rows[0]["Name"] = "Savings pocket"
    rows[0]["Type"] = "Bill"
    _rewrite(snapshot / "budget_lines.csv", rows)

    loaded = _load(merge_snapshot(snapshot, tmp_path / "household.yaml"))

    assert loaded.household.spending.fixed_bills_monthly_gbp == 533.87
    assert [pot.id for pot in loaded.household.savings_pots] == ["savings_pot"]


def test_missing_required_field_names_the_field(tmp_path: Path) -> None:
    """Check that a missing required Today field is a clear error."""
    snapshot = _copy_snapshot(tmp_path / "snapshot")
    rows = [row for row in _rows(snapshot / "today.csv") if row["Field"] != "Emergency cash (£)"]
    _rewrite(snapshot / "today.csv", rows)

    with pytest.raises(SnapshotError, match="Emergency cash"):
        merge_snapshot(snapshot, tmp_path / "household.yaml")


def test_mortgage_payment_without_loan_fields_is_not_runnable(tmp_path: Path) -> None:
    """Check that a payment without Today loan fields does not write a mortgage setup."""
    snapshot = _copy_snapshot(tmp_path / "snapshot")
    keep = {
        "Country",
        "As of",
        "Emergency cash (£)",
        "Invested savings (£)",
        "Pension, Primary earner (£)",
        "Pension, Partner (£)",
        "Monthly payment (£)",
    }
    rows = [row for row in _rows(snapshot / "today.csv") if row["Field"] in keep]
    _rewrite(snapshot / "today.csv", rows)
    destination = tmp_path / "household.yaml"

    with pytest.raises(SnapshotError, match="Outstanding balance"):
        merge_snapshot(snapshot, destination)

    assert not destination.exists()


def test_plan_lines_and_month_values_do_not_change_the_starting_setup(tmp_path: Path) -> None:
    """Check that saving-plan lines stay off the starting setup."""
    snapshot = _copy_snapshot(tmp_path / "snapshot")
    rows = _rows(snapshot / "budget_lines.csv")
    for row in rows:
        if row["Type"] in {"Cash saving", "Invested saving"}:
            row["Monthly (£)"] = "1"
    rows.append(
        {
            "Name": "Extra paydown",
            "Type": "Mortgage overpayment",
            "Monthly (£)": "250",
            "Id": "",
            "Target (£)": "",
            "Due month": "",
        }
    )
    _rewrite(snapshot / "budget_lines.csv", rows)
    (snapshot / "month.csv").write_text(
        "Name,Type,January 2030 actual (£)\nGroceries,Everyday costs,9\n"
    )

    loaded = _load(merge_snapshot(snapshot, tmp_path / "household.yaml"))
    baseline = _load(merge_snapshot(SNAPSHOT, tmp_path / "baseline.yaml"))

    assert loaded.household.starting_balances == baseline.household.starting_balances
    assert loaded.household.mortgage == baseline.household.mortgage
    assert loaded.household.spending == baseline.household.spending
    assert loaded.household.savings_pots == baseline.household.savings_pots


def test_estate_charge_copies_the_amount_and_does_not_change_other_settings(
    tmp_path: Path,
) -> None:
    """Check that an Estate charge line copies the monthly amount only."""
    snapshot = _copy_snapshot(tmp_path / "snapshot")
    rows = _rows(snapshot / "budget_lines.csv")
    for row in rows:
        if row["Type"] == "Estate charge":
            row["Monthly (£)"] = "175"
    _rewrite(snapshot / "budget_lines.csv", rows)

    loaded = _load(merge_snapshot(snapshot, tmp_path / "household.yaml"))
    example = load_event_household(EXAMPLE, SCHEMA)

    assert loaded.household.estate_charge.initial_monthly_gbp == 175
    assert loaded.household.estate_charge.index_type == example.household.estate_charge.index_type
    assert (
        loaded.household.estate_charge.annual_reset_month
        == example.household.estate_charge.annual_reset_month
    )


def test_pocket_without_a_target_keeps_the_household_target(tmp_path: Path) -> None:
    """Check that a matching Pocket with no target keeps the household-file target."""
    snapshot = _copy_snapshot(tmp_path / "snapshot")
    rows = _rows(snapshot / "budget_lines.csv")
    for row in rows:
        if row["Type"] == "Pocket":
            row["Target (£)"] = ""
    _rewrite(snapshot / "budget_lines.csv", rows)

    loaded = _load(merge_snapshot(snapshot, tmp_path / "household.yaml"))

    assert loaded.household.savings_pots[0].target_gbp == 4000


def test_new_pocket_without_a_target_is_an_error(tmp_path: Path) -> None:
    """Check that a new Pocket with no target is an error."""
    snapshot = _copy_snapshot(tmp_path / "snapshot")
    rows = _rows(snapshot / "budget_lines.csv")
    rows.append(
        {
            "Name": "Holiday pocket",
            "Type": "Pocket",
            "Monthly (£)": "50",
            "Id": "",
            "Target (£)": "",
            "Due month": "",
        }
    )
    _rewrite(snapshot / "budget_lines.csv", rows)

    with pytest.raises(SnapshotError, match="Target"):
        merge_snapshot(snapshot, tmp_path / "household.yaml")


def test_filled_due_month_updates_an_existing_item_end(tmp_path: Path) -> None:
    """Check that a filled Due month sets the spending item end."""
    snapshot = _copy_snapshot(tmp_path / "snapshot")
    rows = _rows(snapshot / "budget_lines.csv")
    for row in rows:
        if row["Name"] == "Holiday":
            row["Due month"] = "2032-06"
        if row["Name"] == "Gifts":
            row["Due month"] = "2031-01"
    _rewrite(snapshot / "budget_lines.csv", rows)

    loaded = _load(merge_snapshot(snapshot, tmp_path / "household.yaml"))
    items = {item.id: item for item in loaded.household.spending.items}

    assert items["holiday"].end == 29
    assert items["gifts"].end == 12


def test_blank_due_month_keeps_an_existing_item_end(tmp_path: Path) -> None:
    """Check that a blank Due month leaves the household-file end unchanged."""
    snapshot = _copy_snapshot(tmp_path / "snapshot")
    rows = _rows(snapshot / "budget_lines.csv")
    for row in rows:
        if row["Name"] == "Holiday":
            row["Due month"] = ""
    _rewrite(snapshot / "budget_lines.csv", rows)

    loaded = _load(merge_snapshot(snapshot, tmp_path / "household.yaml"))
    items = {item.id: item for item in loaded.household.spending.items}
    example = load_event_household(EXAMPLE, SCHEMA)
    example_items = {item.id: item for item in example.household.spending.items}

    assert items["holiday"].end == example_items["holiday"].end
    assert items["laptop"].end == example_items["laptop"].end
    assert items["gifts"].end == example_items["gifts"].end


def test_ids_stay_stable_when_the_same_snapshot_is_read_again(tmp_path: Path) -> None:
    """Check that a second read keeps member, item, and pocket ids."""
    first = merge_snapshot(SNAPSHOT, tmp_path / "first.yaml")
    second = merge_snapshot(SNAPSHOT, tmp_path / "second.yaml", household=first)
    loaded_first = _load(first)
    loaded_second = _load(second)

    assert [member.id for member in loaded_second.household.members] == [
        member.id for member in loaded_first.household.members
    ]
    assert [item.id for item in loaded_second.household.spending.items] == [
        item.id for item in loaded_first.household.spending.items
    ]
    assert [pot.id for pot in loaded_second.household.savings_pots] == [
        pot.id for pot in loaded_first.household.savings_pots
    ]


def test_existing_id_is_kept_when_the_display_name_matches(tmp_path: Path) -> None:
    """Check that a blank snapshot id keeps the household id for the same display name."""
    snapshot = _copy_snapshot(tmp_path / "snapshot")
    people = _rows(snapshot / "people.csv")
    for row in people:
        row["Id"] = ""
    _rewrite(snapshot / "people.csv", people)
    income = _rows(snapshot / "income.csv")
    income[0]["Id"] = ""
    _rewrite(snapshot / "income.csv", income)
    lines = _rows(snapshot / "budget_lines.csv")
    for row in lines:
        row["Id"] = ""
    _rewrite(snapshot / "budget_lines.csv", lines)

    loaded = _load(merge_snapshot(snapshot, tmp_path / "household.yaml"))

    assert [member.id for member in loaded.household.members] == ["primary", "partner"]
    assert {item.id for item in loaded.household.spending.items} == {"holiday", "laptop", "gifts"}
    assert loaded.household.savings_pots[0].id == "savings_pot"


def test_output_inside_the_repository_is_refused() -> None:
    """Check that a destination inside the repository is refused."""
    destination = REPOSITORY_ROOT / "household.yaml"

    with pytest.raises(ConfigError, match="cannot be written inside the repository"):
        merge_snapshot(SNAPSHOT, destination)

    assert not destination.exists()


def test_rent_snapshot_writes_a_loadable_rent_setup(tmp_path: Path) -> None:
    """Check that a Rent snapshot writes rent and does not need the loan fields."""
    snapshot = _rent_snapshot(tmp_path / "snapshot")

    loaded = _load(merge_snapshot(snapshot, tmp_path / "household.yaml", household=EXAMPLE))
    example = load_event_household(EXAMPLE, SCHEMA)

    assert loaded.household.rent is not None
    assert loaded.household.rent.monthly_gbp == RENT
    assert loaded.household.mortgage is None
    assert loaded.shared_events == example.shared_events
    assert loaded.scenarios == example.scenarios
    assert loaded.simulation_months == example.simulation_months


def test_rent_snapshot_run_digests_rent_as_housing_spending(tmp_path: Path) -> None:
    """Check that a written rent household spends the rent and records no home."""
    written = merge_snapshot(_rent_snapshot(tmp_path / "snapshot"), tmp_path / "household.yaml")
    month = _traced(written, 1)[0]

    np.testing.assert_allclose(month.outflows[Outflow.RENT], RENT * month.cpi_cum)
    np.testing.assert_array_equal(month.outflows[Outflow.MORTGAGE], np.zeros(N_PATHS))
    np.testing.assert_array_equal(month.closing["mortgage"], np.zeros(N_PATHS))
    np.testing.assert_array_equal(month.closing["home_value"], np.zeros(N_PATHS))


def test_rent_snapshot_with_loan_fields_is_an_error(tmp_path: Path) -> None:
    """Check that a Rent snapshot with mortgage loan fields is refused."""
    snapshot = _rent_snapshot(tmp_path / "snapshot")
    today = _rows(snapshot / "today.csv")
    today.append({"Field": "Outstanding balance (£)", "Value": "320000"})
    _rewrite(snapshot / "today.csv", today)
    destination = tmp_path / "household.yaml"

    with pytest.raises(SnapshotError, match="mortgage loan fields"):
        merge_snapshot(snapshot, destination)

    assert not destination.exists()


def test_rent_is_not_copied_into_the_mortgage_payment(tmp_path: Path) -> None:
    """Check that a Rent snapshot does not write the rent as a mortgage payment."""
    written = merge_snapshot(_rent_snapshot(tmp_path / "snapshot"), tmp_path / "household.yaml")
    raw = yaml.safe_load(written.read_text(encoding="utf-8"))
    loaded = _load(written)

    assert "mortgage" not in raw
    assert loaded.household.mortgage is None
    assert loaded.household.rent is not None
    assert loaded.household.rent.monthly_gbp == RENT


def test_rent_overlay_on_the_example_removes_the_mortgage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that overlaying Rent drops the example loan, home, and remortgage."""
    written = merge_snapshot(
        _rent_snapshot(tmp_path / "snapshot"), tmp_path / "household.yaml", household=EXAMPLE
    )
    loaded = _load(written)
    example = load_event_household(EXAMPLE, SCHEMA)
    rent_seen = _capture_budget(monkeypatch)
    months = 109
    run_simulation(load_scenarios(written)[0], MARKET, n_paths=N_PATHS, months=months, seed=7)
    rent_usable = rent_seen["usable"]

    mortgage_seen = _capture_budget(monkeypatch)
    run_simulation(load_scenarios(EXAMPLE)[0], MARKET, n_paths=N_PATHS, months=months, seed=7)

    assert loaded.household.mortgage is None
    assert loaded.household.rent is not None
    assert loaded.shared_events == example.shared_events
    assert loaded.scenarios == example.scenarios
    assert any(event.type == "new_home" for event in loaded.shared_events)
    assert rent_usable < mortgage_seen["usable"]
    assert mortgage_seen["usable"] - rent_usable > 50_000.0


def test_rent_snapshot_output_inside_the_repository_is_refused(tmp_path: Path) -> None:
    """Check that a Rent snapshot still cannot write inside the repository."""
    destination = REPOSITORY_ROOT / "household.yaml"

    with pytest.raises(ConfigError, match="cannot be written inside the repository"):
        merge_snapshot(_rent_snapshot(tmp_path / "snapshot"), destination)

    assert not destination.exists()


def test_mortgage_snapshot_replaces_rent_on_the_base_household(tmp_path: Path) -> None:
    """Check that a mortgage snapshot writes a mortgage and leaves rent unset."""
    raw = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    del raw["mortgage"]
    raw["rent"] = {"monthly_gbp": 1400.0}
    household = tmp_path / "rent.yaml"
    household.write_text(yaml.safe_dump(raw), encoding="utf-8")

    loaded = _load(merge_snapshot(SNAPSHOT, tmp_path / "household.yaml", household=household))

    assert loaded.household.rent is None
    assert loaded.household.mortgage is not None
    assert loaded.household.mortgage.monthly_payment_gbp == 931.06
    assert loaded.household.mortgage.current_balance_gbp == 175655


def test_example_household_file_is_unchanged_by_a_merge(tmp_path: Path) -> None:
    """Check that merging does not edit the synthetic example household."""
    example = DEFAULT_CONFIG_FOLDER / "example_household.yaml"
    before = example.read_text(encoding="utf-8")

    merge_snapshot(SNAPSHOT, tmp_path / "household.yaml")

    assert example.read_text(encoding="utf-8") == before
    loaded = load_event_household(example, SCHEMA)
    raw = yaml.safe_load(before)
    assert (
        event_household_to_mapping(loaded)["mortgage"]["monthly_payment_gbp"]
        == (raw["mortgage"]["monthly_payment_gbp"])
    )
