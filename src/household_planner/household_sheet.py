"""Read a household sheet snapshot and merge a starting setup.

Usage: `uv run python -m household_planner.household_sheet SNAPSHOT DESTINATION [--household FILE]`

The snapshot folder and the written household file stay outside the repository.
A Rent snapshot writes rent. A Mortgage payment snapshot writes the loan.
"""

from __future__ import annotations

import argparse
import calendar
import csv
import math
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import fields, replace
from pathlib import Path
from typing import Any

import yaml

from household_planner.calendar import Calendar, CalendarMonth
from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    CurrentJob,
    EmergencyFundConfig,
    EstateChargeSettings,
    EventHousehold,
    EventScenario,
    EventSchema,
    GrowthSetting,
    LoanConfig,
    MemberConfig,
    RemortgageConfig,
    RentConfig,
    SavingsPot,
    SpendingConfig,
    SpendingItem,
    check_start_month,
    event_household_from_mapping,
    load_event_household,
    parse_start_month,
)
from household_planner.config_io import REPOSITORY_ROOT, event_household_to_mapping
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, Timing
from household_planner.events.job import JobConfig
from household_planner.jurisdictions import COUNTRY_NAMES

READ_COMMAND = "python -m household_planner.household_sheet"
EXAMPLE_HOUSEHOLD = DEFAULT_CONFIG_FOLDER / "example_household.yaml"
FIRST_SCENARIO = "Current path"
SCHEMA = EventSchema(EventConfig, Timing, REGISTRY.config_types())

TABLES = {
    "today.csv": ("Field", "Value"),
    "people.csv": ("Name", "Id", "Pension (£)"),
    "income.csv": (
        "Person",
        "Id",
        "Yearly salary before tax (£)",
        "Pension from pay (%)",
        "Employer pension (%)",
        "Bonus (%)",
        "Bonus amount (£)",
        "Bonus paid in",
    ),
    "budget_lines.csv": ("Name", "Type", "Monthly (£)", "Id", "Target (£)", "Due month"),
    "more.csv": ("Field", "Person", "Value"),
}
LINE_TYPES = (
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
HOUSING_TYPES = ("Rent", "Mortgage payment")
LOAN_FIELDS = (
    "Purchase price (£)",
    "Outstanding balance (£)",
    "Interest rate (%)",
    "Remaining term (months)",
)
MORTGAGE_TODAY_FIELDS = (*LOAN_FIELDS, "Monthly payment (£)")
PAY_RULES = {
    "Flat salary (no growth or RSUs)": "flat_salary",
    "Salary growth, bonus, and RSUs": "full",
    "flat_salary": "flat_salary",
    "full": "full",
}
LTV_MODES = {
    "Use the remortgage savings and the ISA to pay down toward the target": "lump_always",
    "Use the remortgage savings only if the amount needed is within a limit": (
        "lump_if_under_trigger"
    ),
    "lump_always": "lump_always",
    "lump_if_under_trigger": "lump_if_under_trigger",
}
NEW_ITEM_GROWTH = GrowthSetting(mode="fixed", rate=0.0)
_SLUG = re.compile(r"[^a-z0-9]+")
_MONTH_NAMES = {calendar.month_name[month].lower(): month for month in range(1, 13)}


class SnapshotError(ValueError):
    """Raised when a snapshot folder cannot replace a starting setup."""


def merge_snapshot(
    snapshot: str | Path,
    destination: str | Path,
    household: str | Path | None = None,
) -> Path:
    """Merge a snapshot into a household file written outside the repository.

    Args:
        snapshot: Folder of exported snapshot CSV tables.
        destination: Household YAML file, or a folder that will receive `household.yaml`.
        household: Existing household file. Defaults to the synthetic example without its
            jobs, life events, or scenarios.

    Returns:
        The path of the written household file.

    Raises:
        SnapshotError: If the snapshot is incomplete, invalid, or not a runnable setup.
        ConfigError: If the destination is inside the repository or the merged file is invalid.
    """
    destination_path = _destination_file(destination)
    _check_outside_repository(destination_path)
    if household is None:
        base = _first_merge_base(load_event_household(EXAMPLE_HOUSEHOLD, SCHEMA))
    else:
        base = load_event_household(Path(household).expanduser(), SCHEMA)
    merged = _merge(base, Path(snapshot).expanduser())
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    destination_path.write_text(
        yaml.safe_dump(event_household_to_mapping(merged), sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return destination_path


def _first_merge_base(example: EventHousehold) -> EventHousehold:
    """Return the example without its jobs and plans, with one scenario that adds nothing."""
    members = tuple(replace(member, current_job=None) for member in example.household.members)
    return replace(
        example,
        household=replace(example.household, members=members),
        shared_events=(),
        scenarios=(EventScenario(FIRST_SCENARIO, (), (), ()),),
    )


def _destination_file(destination: str | Path) -> Path:
    """Return the household file a destination path names."""
    path = Path(destination).expanduser()
    if path.exists() and path.is_dir():
        return path / "household.yaml"
    if path.suffix == "":
        return path / "household.yaml"
    return path


def _check_outside_repository(path: Path) -> None:
    """Raise if a path lies inside the repository."""
    if path.resolve().is_relative_to(REPOSITORY_ROOT):
        raise ConfigError(
            f"{path}: configs cannot be written inside the repository {REPOSITORY_ROOT}. "
            "Choose a folder outside it."
        )


def _merge(base: EventHousehold, snapshot: Path) -> EventHousehold:
    """Return the household after the snapshot replaces the fields it holds."""
    tables = _read_snapshot(snapshot)
    lines = _budget_lines(tables["budget_lines.csv"])
    housing = _housing_line(lines)
    today = _today(tables["today.csv"])
    people = tables["people.csv"]
    if not people:
        raise SnapshotError("people.csv: missing required snapshot field Name.")
    start_month = _required(today, "As of")
    check_start_month(start_month, "today.csv")
    start = Calendar(CalendarMonth(*parse_start_month(start_month, "today.csv")))
    more = tables.get("more.csv", [])
    spending = _apply_more_spending(_spending(base, lines, start), more)
    mortgage, rent = _housing(base, today, housing, more, start)
    household = replace(
        base.household,
        country=_country(_required(today, "Country")),
        members=_members(base, people, today, tables["income.csv"], more, start_month),
        starting_balances=replace(
            base.household.starting_balances,
            cash_gbp=_amount(today, "Emergency cash (£)"),
            isa_gbp=_amount(today, "Invested savings (£)"),
        ),
        spending=spending,
        savings_pots=_pots(base, lines),
        estate_charge=_estate_charge(base.household.estate_charge, lines),
        mortgage=mortgage,
        rent=rent,
        emergency_fund=_emergency_fund(base.household.emergency_fund, more, start),
    )
    merged = replace(base, start_month=start_month, household=household)
    return event_household_from_mapping(event_household_to_mapping(merged), SCHEMA, str(snapshot))


def _read_snapshot(folder: Path) -> dict[str, list[dict[str, str]]]:
    """Read the snapshot tables and refuse a Budget-only folder."""
    if not folder.is_dir():
        raise SnapshotError(f"{folder}: snapshot folder not found.")
    missing = [name for name in ("today.csv", "income.csv") if not (folder / name).is_file()]
    if missing:
        names = " and ".join(missing)
        raise SnapshotError(
            f"{folder}: {names} must be present before a snapshot can replace a starting setup."
        )
    tables: dict[str, list[dict[str, str]]] = {}
    for name, headers in TABLES.items():
        path = folder / name
        if name == "more.csv" and not path.is_file():
            continue
        if not path.is_file():
            raise SnapshotError(f"{folder}: missing snapshot table {name}.")
        tables[name] = _read_table(path, headers)
    return tables


def _read_table(path: Path, headers: Sequence[str]) -> list[dict[str, str]]:
    """Return one CSV table after checking its headers."""
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or tuple(reader.fieldnames) != tuple(headers):
            found = ", ".join(reader.fieldnames or ())
            expected = ", ".join(headers)
            raise SnapshotError(f"{path.name}: expected headers {expected}; found {found}.")
        return [{key: (row.get(key) or "").strip() for key in headers} for row in reader]


def _today(rows: Sequence[Mapping[str, str]]) -> dict[str, str]:
    """Return Today as a field-to-value mapping."""
    values: dict[str, str] = {}
    for row in rows:
        field = row["Field"]
        if not field:
            raise SnapshotError("today.csv: missing required snapshot field Field.")
        if field in values:
            raise SnapshotError(f"today.csv: {field} is listed more than once.")
        values[field] = row["Value"]
    return values


def _budget_lines(rows: Sequence[Mapping[str, str]]) -> list[dict[str, str]]:
    """Return Budget lines after checking each type and monthly amount."""
    lines = []
    for i, row in enumerate(rows, start=2):
        name = row["Name"]
        line_type = row["Type"]
        if not name:
            raise SnapshotError(f"budget_lines.csv row {i}: missing required snapshot field Name.")
        if not line_type:
            raise SnapshotError(
                f"budget_lines.csv row {i}: missing required snapshot field Type. "
                "The reader does not infer a type from the name."
            )
        if line_type not in LINE_TYPES:
            raise SnapshotError(
                f"budget_lines.csv row {i}: type '{line_type}' is outside the approved list."
            )
        monthly = row["Monthly (£)"]
        if not monthly:
            raise SnapshotError(
                f"budget_lines.csv row {i}: missing required snapshot field Monthly (£)."
            )
        if "mismatch" in monthly.lower():
            raise SnapshotError(
                f"budget_lines.csv row {i}: Monthly (£) is a mismatch and is not a snapshot value."
            )
        _number(monthly, f"budget_lines.csv row {i} Monthly (£)")
        lines.append(dict(row))
    return lines


def _housing_line(lines: Sequence[Mapping[str, str]]) -> dict[str, str]:
    """Return the single housing payment line."""
    housing = [dict(line) for line in lines if line["Type"] in HOUSING_TYPES]
    if not housing:
        raise SnapshotError(
            "budget_lines.csv: missing required snapshot field Rent or Mortgage payment."
        )
    if len(housing) > 1:
        raise SnapshotError("budget_lines.csv: a generic month has one housing type.")
    return housing[0]


def _members(
    base: EventHousehold,
    people: Sequence[Mapping[str, str]],
    today: Mapping[str, str],
    income: Sequence[Mapping[str, str]],
    more: Sequence[Mapping[str, str]],
    start_month: str,
) -> tuple[MemberConfig, ...]:
    """Merge people, pensions, and the Income rows the snapshot holds."""
    existing = list(base.household.members)
    merged: list[MemberConfig] = []
    used: set[str] = set()
    for row in people:
        name = row["Name"]
        if not name:
            raise SnapshotError("people.csv: missing required snapshot field Name.")
        match = _match_member(existing, row["Id"], name)
        member_id = _stable_id(row["Id"], match.id if match else None, name, used)
        used.add(member_id)
        job = None if match is None else match.current_job
        income_row = _income_row(income, row["Id"] or member_id, name)
        if income_row is not None:
            job = _job(job, income_row, more, member_id, name, start_month)
        elif job is not None:
            job = replace(job, config=replace(job.config, member=member_id))
        merged.append(
            MemberConfig(
                id=member_id,
                name=name,
                pension_gbp=_pension(today, row, name),
                pension_mix=None if match is None else match.pension_mix,
                current_job=job,
            )
        )
    listed_ids = {member.id for member in merged}
    listed_names = {member.name for member in merged}
    merged.extend(
        member
        for member in existing
        if member.id not in listed_ids and member.name not in listed_names
    )
    ids = [member.id for member in merged]
    if len(set(ids)) != len(ids):
        raise SnapshotError("people.csv: member ids must be unique.")
    return tuple(merged)


def _match_member(
    members: Sequence[MemberConfig], member_id: str, name: str
) -> MemberConfig | None:
    """Return the household member kept for this display name or id."""
    by_name = next((member for member in members if member.name == name), None)
    if by_name is not None:
        return by_name
    if member_id:
        return next((member for member in members if member.id == member_id), None)
    return None


def _stable_id(sheet_id: str, existing_id: str | None, name: str, used: set[str]) -> str:
    """Keep an existing id when the display name matches, otherwise use or derive one."""
    if existing_id:
        return existing_id
    if sheet_id:
        return sheet_id
    slug = _SLUG.sub("_", name.strip().lower()).strip("_")
    if not slug:
        raise SnapshotError(f"Cannot derive an id from '{name}'.")
    candidate = slug
    suffix = 2
    while candidate in used:
        candidate = f"{slug}_{suffix}"
        suffix += 1
    return candidate


def _pension(today: Mapping[str, str], row: Mapping[str, str], name: str) -> float:
    """Return one person's pension from Today, checking the people table copy."""
    field = f"Pension, {name} (£)"
    pension = _amount(today, field)
    copied = row["Pension (£)"]
    if copied and _number(copied, f"people.csv Pension (£) for {name}") != pension:
        raise SnapshotError(f"people.csv: Pension (£) for {name} does not match Today.")
    return pension


def _income_row(
    income: Sequence[Mapping[str, str]], member_id: str, name: str
) -> Mapping[str, str] | None:
    """Return the Income row for one person, if the snapshot has one."""
    matches = [
        row for row in income if (row["Id"] and row["Id"] == member_id) or row["Person"] == name
    ]
    if len(matches) > 1:
        raise SnapshotError(f"income.csv: {name} is listed more than once.")
    return matches[0] if matches else None


def _job(
    current: CurrentJob | None,
    row: Mapping[str, str],
    more: Sequence[Mapping[str, str]],
    member_id: str,
    name: str,
    start_month: str,
) -> CurrentJob:
    """Merge the Income fields the sheet holds into a current job."""
    salary = _required_number(row, "Yearly salary before tax (£)", f"income.csv {name}")
    settings = _job_settings(current, more, member_id, name)
    settings["member"] = member_id
    settings["base_salary_gbp"] = salary
    if row["Pension from pay (%)"]:
        settings["employee_pension_pct"] = _percent(
            row["Pension from pay (%)"], f"income.csv {name} Pension from pay (%)"
        )
    if row["Employer pension (%)"]:
        settings["employer_pension_pct"] = _percent(
            row["Employer pension (%)"], f"income.csv {name} Employer pension (%)"
        )
    settings.update(_bonus(row, salary, name, start_month, settings))
    settings.update(_more_job(more, name))
    end = None if current is None else current.end
    return CurrentJob(JobConfig(**settings), end)


def _job_settings(
    current: CurrentJob | None, more: Sequence[Mapping[str, str]], member_id: str, name: str
) -> dict[str, Any]:
    """Return the current job settings, or a new job filled from More."""
    if current is not None:
        return {field.name: getattr(current.config, field.name) for field in fields(current.config)}
    values = _more_job(more, name)
    if "pay_rules" not in values:
        raise SnapshotError(
            f"income.csv: {name} has no current job, and more.csv is missing Pay rules."
        )
    if values["pay_rules"] == "flat_salary" and "bonus_net_share" not in values:
        raise SnapshotError(
            f"more.csv: missing required snapshot field Bonus kept after tax for {name}."
        )
    blank: dict[str, Any] = {field.name: None for field in fields(JobConfig)}
    blank.update(
        member=member_id,
        pay_rules=values["pay_rules"],
        bonus_net_share=values.get("bonus_net_share", 0.0),
        amount_basis="start_month",
    )
    return blank


def _bonus(
    row: Mapping[str, str],
    salary: float,
    name: str,
    start_month: str,
    settings: Mapping[str, Any],
) -> dict[str, Any]:
    """Return the bonus settings the Income row holds."""
    percent = row["Bonus (%)"]
    amount = row["Bonus amount (£)"]
    paid = row["Bonus paid in"]
    if percent and amount:
        raise SnapshotError(f"income.csv: {name} has both Bonus (%) and Bonus amount (£).")
    updates: dict[str, Any] = {}
    if percent:
        updates["bonus_target_pct"] = _percent(percent, f"income.csv {name} Bonus (%)")
    elif amount:
        if salary <= 0:
            raise SnapshotError(
                f"income.csv: {name} Bonus amount (£) needs a yearly salary above 0."
            )
        updates["bonus_target_pct"] = (
            _number(amount, f"income.csv {name} Bonus amount (£)") / salary
        )
    if paid:
        updates["bonus_month_of_year"] = _bonus_month(
            paid, start_month, f"income.csv {name} Bonus paid in"
        )
    elif updates.get("bonus_target_pct") and settings.get("bonus_month_of_year") is None:
        raise SnapshotError(
            f"income.csv: missing required snapshot field Bonus paid in for {name}."
        )
    return updates


def _more_job(more: Sequence[Mapping[str, str]], name: str) -> dict[str, Any]:
    """Return the More job settings filled for one person."""
    filled = {row["Field"]: row["Value"] for row in more if row["Person"] == name}
    updates: dict[str, Any] = {}
    mapping = {
        "Salary growth": ("salary_growth_mean", "percent"),
        "Salary growth variation": ("salary_growth_std", "percent"),
        "Largest bonus": ("bonus_max_pct", "percent"),
        "Bonus variation": ("bonus_std", "percent"),
        "Salary sacrifice": ("salary_sacrifice", "switch"),
        "Fully paid parental leave": ("paid_parental_leave_weeks", "int"),
        "Total grant": ("rsu_total_usd", "number"),
        "Vesting period": ("rsu_vest_years", "int"),
        "Time before first vesting": ("rsu_cliff_months", "int"),
        "Bonus kept after tax": ("bonus_net_share", "percent"),
    }
    for label, (key, kind) in mapping.items():
        if filled.get(label):
            updates[key] = _typed(filled[label], kind, f"more.csv {label} for {name}")
    if filled.get("Pay rules"):
        rule = PAY_RULES.get(filled["Pay rules"])
        if rule is None:
            raise SnapshotError(f"more.csv: Pay rules for {name} is not a known choice.")
        updates["pay_rules"] = rule
    return updates


def _spending(
    base: EventHousehold, lines: Sequence[Mapping[str, str]], start: Calendar
) -> SpendingConfig:
    """Merge spending totals and named Goal and Set-aside items."""
    totals = {"Everyday costs": 0.0, "Bill": 0.0, "Can cut": 0.0}
    items: list[SpendingItem] = []
    used: set[str] = set()
    existing = list(base.household.spending.items)
    for line in lines:
        if line["Type"] in totals:
            totals[line["Type"]] += _number(line["Monthly (£)"], f"{line['Name']} Monthly (£)")
        elif line["Type"] in ("Goal", "Set-aside"):
            items.append(_item(existing, line, used, start))
            used.add(items[-1].id)
    return replace(
        base.household.spending,
        living_monthly_gbp=totals["Everyday costs"],
        fixed_bills_monthly_gbp=totals["Bill"],
        discretionary_monthly_gbp=totals["Can cut"],
        items=tuple(items),
    )


def _item(
    existing: Sequence[SpendingItem],
    line: Mapping[str, str],
    used: set[str],
    start: Calendar,
) -> SpendingItem:
    """Return one named spending item from a Goal or Set-aside line."""
    match = _match_named(existing, line["Id"], line["Name"])
    item_id = _stable_id(line["Id"], match.id if match else None, line["Name"], used)
    monthly = _number(line["Monthly (£)"], f"{line['Name']} Monthly (£)")
    end = None if match is None else match.end
    if line["Due month"]:
        end = _due_end(line["Due month"], start, line["Name"])
    if match is None:
        return SpendingItem(item_id, line["Name"], monthly, NEW_ITEM_GROWTH, end)
    return replace(match, id=item_id, name=line["Name"], monthly_gbp=monthly, end=end)


def _due_end(due: str, start: Calendar, name: str) -> int | None:
    """Return the first month a due-month item is no longer spent."""
    if not due:
        return None
    year, month = parse_start_month(due, f"{name} Due month")
    end = start.offset_of(CalendarMonth(year, month))
    if end <= 0:
        raise SnapshotError(
            f"budget_lines.csv: Due month for {name} must be after the as-of month."
        )
    return end


def _pots(base: EventHousehold, lines: Sequence[Mapping[str, str]]) -> tuple[SavingsPot, ...]:
    """Merge Pocket lines into savings pots."""
    pots: list[SavingsPot] = []
    used: set[str] = set()
    existing = list(base.household.savings_pots)
    for line in lines:
        if line["Type"] != "Pocket":
            continue
        match = _match_named(existing, line["Id"], line["Name"])
        pot_id = _stable_id(line["Id"], match.id if match else None, line["Name"], used)
        used.add(pot_id)
        monthly = _number(line["Monthly (£)"], f"{line['Name']} Monthly (£)")
        if line["Target (£)"]:
            target = _number(line["Target (£)"], f"{line['Name']} Target (£)")
        elif match is not None:
            target = match.target_gbp
        else:
            raise SnapshotError(
                f"budget_lines.csv: new Pocket '{line['Name']}' is missing required "
                "snapshot field Target (£)."
            )
        if match is None:
            pots.append(SavingsPot(pot_id, line["Name"], monthly, target))
        else:
            pots.append(
                replace(match, id=pot_id, name=line["Name"], monthly_gbp=monthly, target_gbp=target)
            )
    return tuple(pots)


def _match_named(items: Sequence[Any], item_id: str, name: str) -> Any | None:
    """Return the spending item or pot kept for this name or id."""
    by_name = next((item for item in items if item.name == name), None)
    if by_name is not None:
        return by_name
    if item_id:
        return next((item for item in items if item.id == item_id), None)
    return None


def _estate_charge(
    current: EstateChargeSettings, lines: Sequence[Mapping[str, str]]
) -> EstateChargeSettings:
    """Copy an Estate charge line onto the monthly amount and leave the rest unchanged."""
    charges = [line for line in lines if line["Type"] == "Estate charge"]
    if not charges:
        return current
    amount = sum(_number(line["Monthly (£)"], f"{line['Name']} Monthly (£)") for line in charges)
    return replace(current, initial_monthly_gbp=amount)


def _housing(
    base: EventHousehold,
    today: Mapping[str, str],
    housing: Mapping[str, str],
    more: Sequence[Mapping[str, str]],
    start: Calendar,
) -> tuple[LoanConfig | None, RentConfig | None]:
    """Return the rent or the mortgage the snapshot holds."""
    if housing["Type"] == "Rent":
        _refuse_rent_loan_fields(today)
        return None, _rent(housing)
    return _mortgage(base.household.mortgage, today, housing, more, start), None


def _rent(housing: Mapping[str, str]) -> RentConfig:
    """Write the Budget rent amount. The reader does not copy it into a mortgage payment."""
    return RentConfig(_number(housing["Monthly (£)"], "Rent Monthly (£)"))


def _refuse_rent_loan_fields(today: Mapping[str, str]) -> None:
    """Raise if a Rent snapshot also carries mortgage loan fields."""
    carried = [field for field in MORTGAGE_TODAY_FIELDS if field in today]
    if carried:
        names = ", ".join(carried)
        raise SnapshotError(
            f"today.csv: a Rent snapshot cannot carry mortgage loan fields. Found {names}."
        )


def _mortgage(
    current: LoanConfig | None,
    today: Mapping[str, str],
    housing: Mapping[str, str],
    more: Sequence[Mapping[str, str]],
    start: Calendar,
) -> LoanConfig:
    """Write the Budget payment and the Today loan fields into the mortgage."""
    missing = [field for field in LOAN_FIELDS if field not in today or today[field] == ""]
    if missing:
        names = ", ".join(missing)
        raise SnapshotError(
            "today.csv: a Mortgage payment snapshot needs loan balance, rate, and term "
            f"before a run. Missing required snapshot field {names}."
        )
    payment = _number(housing["Monthly (£)"], "Mortgage payment Monthly (£)")
    if today.get("Monthly payment (£)"):
        shown = _number(today["Monthly payment (£)"], "today.csv Monthly payment (£)")
        if shown != payment:
            raise SnapshotError(
                "today.csv: Monthly payment (£) does not match the Mortgage payment line."
            )
    loan = {
        "purchase_price_gbp": _number(today["Purchase price (£)"], "today.csv Purchase price (£)"),
        "current_balance_gbp": _number(
            today["Outstanding balance (£)"], "today.csv Outstanding balance (£)"
        ),
        "initial_rate": _percent(today["Interest rate (%)"], "today.csv Interest rate (%)"),
        "remaining_months": _integer(
            today["Remaining term (months)"], "today.csv Remaining term (months)"
        ),
        "monthly_payment_gbp": payment,
    }
    mortgage = LoanConfig(**loan) if current is None else replace(current, **loan)
    return replace(mortgage, remortgage=_remortgage(mortgage.remortgage, more, start))


def _remortgage(
    current: RemortgageConfig | None, more: Sequence[Mapping[str, str]], start: Calendar
) -> RemortgageConfig | None:
    """Merge filled remortgage settings from More."""
    filled = {row["Field"]: row["Value"] for row in more if row["Person"] == ""}
    switch = filled.get("Remortgage this home", "")
    if switch:
        if not _switch(switch, "more.csv Remortgage this home"):
            return None
        if current is None:
            current = _new_remortgage(filled, start)
    if current is None:
        return None
    updates: dict[str, Any] = {}
    if filled.get("Monthly saving toward the remortgage paydown"):
        updates["ltv_pot_monthly_gbp"] = _number(
            filled["Monthly saving toward the remortgage paydown"],
            "more.csv Monthly saving toward the remortgage paydown",
        )
    if filled.get("Current fixed rate ends"):
        updates["fixed_until"] = _month_offset(
            filled["Current fixed rate ends"], start, "more.csv Current fixed rate ends"
        )
    if filled.get("Target loan-to-value"):
        updates["target_ltv"] = _percent(
            filled["Target loan-to-value"], "more.csv Target loan-to-value"
        )
    if filled.get("Later fixed rates last"):
        updates["interval_months"] = _integer(
            filled["Later fixed rates last"], "more.csv Later fixed rates last"
        )
    if filled.get("Lump-sum paydown"):
        mode = LTV_MODES.get(filled["Lump-sum paydown"])
        if mode is None:
            raise SnapshotError("more.csv: Lump-sum paydown is not a known choice.")
        updates["ltv_mode"] = mode
    if filled.get("Paydown limit"):
        updates["lump_trigger_gbp"] = _number(filled["Paydown limit"], "more.csv Paydown limit")
    return replace(current, **updates)


def _new_remortgage(filled: Mapping[str, str], start: Calendar) -> RemortgageConfig:
    """Build remortgage settings when More turns remortgaging on."""
    needed = (
        "Monthly saving toward the remortgage paydown",
        "Current fixed rate ends",
        "Target loan-to-value",
        "Later fixed rates last",
        "Lump-sum paydown",
        "Paydown limit",
    )
    missing = [field for field in needed if not filled.get(field)]
    if missing:
        raise SnapshotError(f"more.csv: missing required snapshot field {missing[0]}.")
    mode = LTV_MODES.get(filled["Lump-sum paydown"])
    if mode is None:
        raise SnapshotError("more.csv: Lump-sum paydown is not a known choice.")
    return RemortgageConfig(
        fixed_until=_month_offset(
            filled["Current fixed rate ends"], start, "more.csv Current fixed rate ends"
        ),
        ltv_pot_monthly_gbp=_number(
            filled["Monthly saving toward the remortgage paydown"],
            "more.csv Monthly saving toward the remortgage paydown",
        ),
        target_ltv=_percent(filled["Target loan-to-value"], "more.csv Target loan-to-value"),
        interval_months=_integer(
            filled["Later fixed rates last"], "more.csv Later fixed rates last"
        ),
        ltv_mode=mode,
        lump_trigger_gbp=_number(filled["Paydown limit"], "more.csv Paydown limit"),
    )


def _apply_more_spending(
    spending: SpendingConfig, more: Sequence[Mapping[str, str]]
) -> SpendingConfig:
    """Merge filled living-cost and surprise-cost settings from More."""
    filled = {row["Field"]: row["Value"] for row in more if row["Person"] == ""}
    updates: dict[str, Any] = {}
    if filled.get("Lowest living costs"):
        updates["living_floor_monthly_gbp"] = _number(
            filled["Lowest living costs"], "more.csv Lowest living costs"
        )
    if filled.get("Monthly variation in living costs"):
        updates["living_noise_std_gbp"] = _number(
            filled["Monthly variation in living costs"],
            "more.csv Monthly variation in living costs",
        )
    if filled.get("Yearly chance of an unexpected cost"):
        updates["shock_annual_probability"] = _percent(
            filled["Yearly chance of an unexpected cost"],
            "more.csv Yearly chance of an unexpected cost",
        )
    if filled.get("Smallest one-off cost"):
        updates["shock_min_gbp"] = _number(
            filled["Smallest one-off cost"], "more.csv Smallest one-off cost"
        )
    if filled.get("Largest one-off cost"):
        updates["shock_max_gbp"] = _number(
            filled["Largest one-off cost"], "more.csv Largest one-off cost"
        )
    return replace(spending, **updates) if updates else spending


def _emergency_fund(
    current: EmergencyFundConfig, more: Sequence[Mapping[str, str]], start: Calendar
) -> EmergencyFundConfig:
    """Merge filled emergency-fund settings from More."""
    filled = {row["Field"]: row["Value"] for row in more if row["Person"] == ""}
    updates: dict[str, Any] = {}
    if filled.get("Emergency fund target"):
        updates["initial_target_gbp"] = _number(
            filled["Emergency fund target"], "more.csv Emergency fund target"
        )
    if filled.get("Later target"):
        updates["later_target_gbp"] = _number(filled["Later target"], "more.csv Later target")
    if filled.get("Later target from"):
        updates["switch_month"] = _month_offset(
            filled["Later target from"], start, "more.csv Later target from"
        )
    if filled.get("Warn when cash falls below"):
        updates["cash_stress_threshold_gbp"] = _number(
            filled["Warn when cash falls below"], "more.csv Warn when cash falls below"
        )
    return replace(current, **updates) if updates else current


def _country(name: str) -> str:
    """Map a sheet country name to the registry key."""
    for key, display in COUNTRY_NAMES.items():
        if name in (key, display):
            return key
    known = ", ".join(COUNTRY_NAMES.values())
    raise SnapshotError(f"today.csv: Country '{name}' is unknown; use {known}.")


def _required(values: Mapping[str, str], field: str) -> str:
    """Return a required Today value."""
    if field not in values or values[field] == "":
        raise SnapshotError(f"today.csv: missing required snapshot field {field}.")
    return values[field]


def _amount(values: Mapping[str, str], field: str) -> float:
    """Return a required Today amount."""
    return _number(_required(values, field), f"today.csv {field}")


def _required_number(row: Mapping[str, str], field: str, where: str) -> float:
    """Return a required numeric cell."""
    if not row[field]:
        raise SnapshotError(f"{where}: missing required snapshot field {field}.")
    return _number(row[field], f"{where} {field}")


def _number(value: str, where: str) -> float:
    """Return a finite number from a snapshot cell."""
    try:
        number = float(value)
    except ValueError as error:
        raise SnapshotError(f"{where} must be a finite number.") from error
    if not math.isfinite(number):
        raise SnapshotError(f"{where} must be a finite number.")
    return number


def _integer(value: str, where: str) -> int:
    """Return an integer from a snapshot cell."""
    number = _number(value, where)
    if not number.is_integer():
        raise SnapshotError(f"{where} must be an integer.")
    return int(number)


def _percent(value: str, where: str) -> float:
    """Return a sheet percent as the decimal rate the household file uses."""
    return _number(value, where) / 100.0


def _switch(value: str, where: str) -> bool:
    """Return an On or Off cell."""
    lowered = value.strip().lower()
    if lowered in {"on", "true", "yes"}:
        return True
    if lowered in {"off", "false", "no"}:
        return False
    raise SnapshotError(f"{where} must be On or Off.")


def _typed(value: str, kind: str, where: str) -> Any:
    """Convert a More cell of the given kind."""
    if kind == "percent":
        return _percent(value, where)
    if kind == "switch":
        return _switch(value, where)
    if kind == "int":
        return _integer(value, where)
    return _number(value, where)


def _bonus_month(value: str, start_month: str, where: str) -> int:
    """Return the simulation-year month offset for a bonus paid-in cell."""
    start = CalendarMonth(*parse_start_month(start_month, "today.csv"))
    month = _MONTH_NAMES.get(value.strip().lower())
    if month is None and value.isdigit():
        month = int(value)
    if month is None or not 1 <= month <= 12:
        try:
            month = parse_start_month(value, where)[1]
        except ConfigError as error:
            raise SnapshotError(f"{where} must be a calendar month.") from error
    return (month - start.month) % 12


def _month_offset(value: str, start: Calendar, where: str) -> int:
    """Return the simulation offset of a YYYY-MM month."""
    year, month = parse_start_month(value, where)
    return start.offset_of(CalendarMonth(year, month))


def main(argv: list[str] | None = None) -> None:
    """Merge a snapshot into a household file outside the repository."""
    parser = argparse.ArgumentParser(prog=READ_COMMAND, description=main.__doc__)
    parser.add_argument("snapshot", type=Path, help="Folder of exported snapshot CSV tables.")
    parser.add_argument(
        "destination",
        type=Path,
        help="Household YAML file or folder outside the repository.",
    )
    parser.add_argument(
        "--household",
        type=Path,
        default=None,
        help=(
            "Existing household file. Without one, jobs come only from the snapshot and the "
            "file starts with one scenario and no life events."
        ),
    )
    args = parser.parse_args(argv)
    try:
        written = merge_snapshot(args.snapshot, args.destination, args.household)
    except (SnapshotError, ConfigError, OSError, yaml.YAMLError) as error:
        print(error, file=sys.stderr)
        raise SystemExit(1) from error
    print(f"Wrote {written}")


if __name__ == "__main__":
    main()
