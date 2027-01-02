"""Compare an entered household with statements, payslips, and published rules."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from household_planner.config import (
    ConfigError,
    EventSchema,
    Holding,
    LoanConfig,
    StartingHousehold,
    load_event_household,
)
from household_planner.config_io import REPOSITORY_ROOT
from household_planner.evaluation.whole_engine import CheckResult, Scorecard
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, Timing
from household_planner.investments import DEFAULT_ISA_MIX, DEFAULT_PENSION_MIX
from household_planner.jurisdictions import load_jurisdiction
from household_planner.tax_and_mortgage import mortgage_closing_balance

PENNY = 0.005
NET_PAY_BAND = 0.02
SPENDING_BAND = 0.10
MORTGAGE_BAND = 0.001
TAX_BAND_GBP = 1.0
CHILDCARE_BAND = 0.25
RECORDS_NAME = "household-check.yaml"
SCORECARD_NAME = "household-check-scorecard.md"
UNSPECIFIED_VERSION = "unspecified"
RECORD_KEYS = frozenset(
    {
        "data_version",
        "statements",
        "payslips",
        "spending_12m_gbp",
        "mortgage_balance_after_12m_gbp",
        "holdings",
        "home",
        "childcare",
    }
)

# GOV.UK personal-allowance examples, with employee NI at the 2026 to 2027 rates.
# Stamp duty is the GOV.UK residential example for a £295,000 home.
PUBLISHED_TAX = (
    ("Income Tax on £20,000", 20_000.0, 1_486.0),
    ("Income Tax on £30,000", 30_000.0, 3_486.0),
    ("Income Tax on £70,000", 70_000.0, 15_432.0),
)
PUBLISHED_NI = (
    ("National Insurance on £20,000", 20_000.0, 594.40),
    ("National Insurance on £30,000", 30_000.0, 1_394.40),
    ("National Insurance on £70,000", 70_000.0, 3_410.60),
)
PUBLISHED_SDLT = ("Stamp duty on £295,000", 295_000.0, 4_750.0)
PUBLISHED_PENSION_ALLOWANCE = 60_000.0


@dataclass(frozen=True)
class HouseholdRecords:
    """Comparison figures for one household. Real figures stay outside the repository.

    A record group left as `None` was not given, and its check is skipped.
    """

    data_version: str = UNSPECIFIED_VERSION
    statements: Mapping[str, Any] | None = None
    payslips: tuple[Mapping[str, Any], ...] | None = None
    spending_12m_gbp: float | None = None
    mortgage_balance_after_12m_gbp: float | None = None
    holdings: Mapping[str, Any] | None = None
    home: Mapping[str, Any] | None = None
    childcare: Mapping[str, Any] | None = None


def household_file(folder: Path) -> Path:
    """Return the household YAML in `folder`."""
    return _one_file(folder, "household")


def load_household(folder: str | Path) -> StartingHousehold:
    """Load the starting household from a config folder."""
    path = household_file(Path(folder).expanduser())
    schema = EventSchema(EventConfig, Timing, REGISTRY.config_types())
    return load_event_household(path, schema).household


def load_events(folder: str | Path) -> tuple[Any, ...]:
    """Return shared events and every scenario event from the household file."""
    path = household_file(Path(folder).expanduser())
    schema = EventSchema(EventConfig, Timing, REGISTRY.config_types())
    loaded = load_event_household(path, schema)
    events = list(loaded.shared_events)
    for scenario in loaded.scenarios:
        events.extend(scenario.events)
    return tuple(events)


def load_records(folder: str | Path) -> HouseholdRecords:
    """Load `household-check.yaml` from `folder`. Every key is optional."""
    path = Path(folder).expanduser() / RECORDS_NAME
    if not path.is_file():
        raise ConfigError(f"{path}: household check records not found.", key=RECORDS_NAME)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: records must be a mapping.", key=RECORDS_NAME)
    unknown = sorted(str(key) for key in raw if key not in RECORD_KEYS)
    if unknown:
        raise ConfigError(
            f"{path}: unknown records {', '.join(unknown)}. "
            f"Known records: {', '.join(sorted(RECORD_KEYS))}.",
            key=RECORDS_NAME,
        )
    version = raw.get("data_version")
    payslips = raw.get("payslips")
    try:
        return HouseholdRecords(
            data_version=UNSPECIFIED_VERSION if version is None else str(version),
            statements=_optional_mapping(raw.get("statements")),
            payslips=None if payslips is None else tuple(dict(item) for item in payslips),
            spending_12m_gbp=_optional_float(raw.get("spending_12m_gbp")),
            mortgage_balance_after_12m_gbp=_optional_float(
                raw.get("mortgage_balance_after_12m_gbp")
            ),
            holdings=_optional_mapping(raw.get("holdings")),
            home=_optional_mapping(raw.get("home")),
            childcare=_optional_mapping(raw.get("childcare")),
        )
    except (TypeError, ValueError) as error:
        raise ConfigError(f"{path}: records are malformed.", key=RECORDS_NAME) from error


def _optional_mapping(value: Any) -> dict[str, Any] | None:
    return None if value is None else dict(value)


def _optional_float(value: Any) -> float | None:
    return None if value is None else float(value)


def _skipped(name: str, key: str, threshold: str, records: HouseholdRecords) -> CheckResult:
    """Return the row for a check whose record group was not given."""
    return CheckResult(name, f"{key} not given", threshold, "skip", records.data_version)


def check_household(folder: str | Path) -> Scorecard:
    """Run the household checks for a config folder and its records."""
    folder = Path(folder).expanduser()
    household = load_household(folder)
    records = load_records(folder)
    events = load_events(folder)
    checks = [
        _balances(household, records),
        _net_pay(household, records),
        _spending(household, records),
        _mortgage(household, records),
        _holdings(household, records),
        _home(household, records),
        _rules(household, records),
        _childcare(events, records),
    ]
    return Scorecard(
        checks=tuple(checks),
        notes=(
            "A pass shows the run starts from the household as recorded.",
            "It does not show that a later wealth range will match that household.",
        ),
        engine="household-check",
        paths=0,
        seed=0,
        months=0,
    )


def format_household_scorecard(scorecard: Scorecard) -> str:
    """Return the household-check scorecard as Markdown."""
    lines = [
        "# Household-check scorecard",
        "",
        "Each check compares the entered household with its records or with a published rule.",
        "",
        "| Check | Value | Threshold | Status | Data version |",
        "| --- | --- | --- | --- | --- |",
    ]
    for check in scorecard.checks:
        lines.append(
            f"| {check.name} | {check.value} | {check.threshold} | {check.status} | "
            f"{check.data_version} |"
        )
    if scorecard.notes:
        lines.extend(["", "## Notes", ""])
        lines.extend(f"- {note}" for note in scorecard.notes)
    lines.append("")
    return "\n".join(lines)


def output_path(folder: Path, requested: Path | None) -> Path | None:
    """Return where a household scorecard may be written.

    A folder outside the repository keeps its scorecard outside the repository. A folder
    inside the repository is printed only, unless `--out` names a path outside it.
    """
    folder = folder.expanduser().resolve()
    private = not folder.is_relative_to(REPOSITORY_ROOT)
    if requested is None:
        if not private:
            return None
        requested = folder / SCORECARD_NAME
    destination = requested.expanduser().resolve()
    if destination.is_relative_to(REPOSITORY_ROOT):
        raise ConfigError(
            f"{destination}: a household scorecard cannot be written inside the repository.",
            key="out",
        )
    return destination


def _one_file(folder: Path, kind: str) -> Path:
    candidates = [folder / f"{kind}.yaml", folder / f"example_{kind}.yaml"]
    found = [path for path in candidates if path.exists()]
    if len(found) > 1:
        raise ConfigError(f"{folder}: keep only one of {kind}.yaml and example_{kind}.yaml.")
    if not found:
        raise ConfigError(f"{folder}: no {kind}.yaml or example_{kind}.yaml file.")
    return found[0]


def _balances(household: StartingHousehold, records: HouseholdRecords) -> CheckResult:
    statements = records.statements
    if statements is None:
        return _skipped("Starting balances", "statements", "Exact to the penny", records)
    rows = [
        ("cash", household.starting_balances.cash_gbp, statements.get("cash_gbp")),
        ("ISA", household.starting_balances.isa_gbp, statements.get("isa_gbp")),
        ("other savings", 0.0, statements.get("other_savings_gbp")),
    ]
    pensions = statements.get("pensions_gbp") or {}
    for member in household.members:
        rows.append((f"pension {member.id}", member.pension_gbp, pensions.get(member.id)))
    if household.mortgage is not None:
        rows.append(
            ("home", household.mortgage.purchase_price_gbp, statements.get("home_value_gbp"))
        )
        rows.append(
            (
                "mortgage",
                household.mortgage.current_balance_gbp,
                statements.get("mortgage_balance_gbp"),
            )
        )
    misses = []
    for name, entered, stated in rows:
        if stated is None or abs(entered - float(stated)) > PENNY:
            misses.append(name)
    status = "pass" if not misses else "miss"
    value = "exact match" if not misses else "miss: " + ", ".join(misses)
    return CheckResult(
        "Starting balances",
        value,
        "Exact to the penny",
        status,
        records.data_version,
    )


def _net_pay(household: StartingHousehold, records: HouseholdRecords) -> CheckResult:
    if records.payslips is None:
        return _skipped("Net pay", "payslips", "Within 2%", records)
    payslips = {str(item["member"]): item for item in records.payslips}
    jurisdiction = load_jurisdiction(household.country)
    parts = []
    misses = []
    jobs = [member for member in household.members if member.current_job is not None]
    if not jobs:
        return CheckResult(
            "Net pay",
            "no current job",
            "Within 2%",
            "skip",
            records.data_version,
        )
    for member in jobs:
        job = member.current_job
        if job is None:
            continue
        slip = payslips.get(member.id)
        modeled = _monthly_net(job.config, jurisdiction)
        if slip is None:
            misses.append(member.id)
            parts.append(f"{member.id} has no payslip")
            continue
        stated = float(slip["monthly_net_gbp"])
        gap = _relative_gap(modeled, stated)
        parts.append(f"{member.id} modeled £{modeled:.2f}, payslip £{stated:.2f}")
        if gap > NET_PAY_BAND:
            misses.append(member.id)
    status = "pass" if not misses else "miss"
    value = "; ".join(parts)
    if misses:
        value = "miss: " + ", ".join(misses) + "; " + value
    return CheckResult("Net pay", value, "Within 2%", status, records.data_version)


def _spending(household: StartingHousehold, records: HouseholdRecords) -> CheckResult:
    stated = records.spending_12m_gbp
    if stated is None:
        return _skipped("Spending", "spending_12m_gbp", "Within 10% over 12 months", records)
    modeled = _modeled_spending(household)
    gap = _relative_gap(modeled, stated)
    status = "pass" if gap <= SPENDING_BAND else "miss"
    value = f"modeled £{modeled:.2f}, recorded £{stated:.2f}, gap {gap:.2%}"
    return CheckResult(
        "Spending",
        value,
        "Within 10% over 12 months",
        status,
        records.data_version,
    )


def _mortgage(household: StartingHousehold, records: HouseholdRecords) -> CheckResult:
    loan = household.mortgage
    if loan is None:
        return CheckResult(
            "Mortgage",
            "no mortgage",
            "Within 0.10% after 12 months",
            "skip",
            records.data_version,
        )
    if records.mortgage_balance_after_12m_gbp is None:
        return _skipped(
            "Mortgage",
            "mortgage_balance_after_12m_gbp",
            "Within 0.10% after 12 months",
            records,
        )
    if loan.remortgage is not None and loan.remortgage.fixed_until <= 12:
        return CheckResult(
            "Mortgage",
            "miss: remortgage inside the 12-month window",
            "Within 0.10% after 12 months",
            "miss",
            records.data_version,
        )
    modeled = _balance_after(loan, 12)
    stated = records.mortgage_balance_after_12m_gbp
    gap = _relative_gap(modeled, stated)
    status = "pass" if gap <= MORTGAGE_BAND else "miss"
    value = f"modeled £{modeled:.2f}, lender £{stated:.2f}, gap {gap:.2%}"
    return CheckResult(
        "Mortgage",
        value,
        "Within 0.10% after 12 months",
        status,
        records.data_version,
    )


def _holdings(household: StartingHousehold, records: HouseholdRecords) -> CheckResult:
    if records.holdings is None:
        return _skipped("Holdings", "holdings", "Same mix, fee, and hedge", records)
    expected_isa = _mix_from_records(records.holdings.get("isa"), DEFAULT_ISA_MIX)
    entered_isa = household.starting_balances.isa_mix or DEFAULT_ISA_MIX
    misses = []
    if _mix_key(entered_isa) != _mix_key(expected_isa):
        misses.append("ISA")
    pensions = records.holdings.get("pensions") or {}
    for member in household.members:
        entered = member.pension_mix or DEFAULT_PENSION_MIX
        expected = _mix_from_records(pensions.get(member.id), DEFAULT_PENSION_MIX)
        if _mix_key(entered) != _mix_key(expected):
            misses.append(f"pension {member.id}")
    status = "pass" if not misses else "miss"
    value = "same mix, fee, and hedge" if not misses else "miss: " + ", ".join(misses)
    return CheckResult(
        "Holdings",
        value,
        "Same mix, fee, and hedge",
        status,
        records.data_version,
    )


def _home(household: StartingHousehold, records: HouseholdRecords) -> CheckResult:
    if household.mortgage is None:
        return CheckResult(
            "Home",
            "no owned home",
            "Gap is reported",
            "skip",
            records.data_version,
        )
    if records.home is None:
        return _skipped("Home", "home", "Gap is reported", records)
    entered = household.mortgage.purchase_price_gbp
    area = household.mortgage.area or "K02000001"
    kind = household.mortgage.property_type or "all"
    parts = [f"entered £{entered:.2f}", f"area {area}", f"property {kind}"]
    valuation = records.home.get("valuation_gbp")
    index = records.home.get("local_index_gbp")
    if valuation is not None:
        gap = float(valuation) - entered
        parts.append(f"valuation gap £{gap:.2f}")
    if index is not None:
        gap = float(index) - entered
        parts.append(f"local index gap £{gap:.2f}")
    if valuation is None and index is None:
        parts.append("no valuation or local index")
    return CheckResult(
        "Home",
        "; ".join(parts),
        "Gap is reported",
        "reported",
        records.data_version,
    )


def _rules(household: StartingHousehold, records: HouseholdRecords) -> CheckResult:
    jurisdiction = load_jurisdiction(household.country)
    misses = []
    parts = []
    published_ni = {gross: amount for _name, gross, amount in PUBLISHED_NI}
    for name, gross, expected_tax in PUBLISHED_TAX:
        expected_net = gross - expected_tax - published_ni[gross]
        modeled_net = _annual_net(jurisdiction, gross)
        parts.append(f"{name}: net £{modeled_net:.2f}")
        if abs(modeled_net - expected_net) > TAX_BAND_GBP:
            misses.append(name)
    sdlt_name, price, expected_sdlt = PUBLISHED_SDLT
    modeled_sdlt = jurisdiction.property_transaction_tax(price)
    parts.append(f"{sdlt_name}: £{modeled_sdlt:.2f}")
    if abs(modeled_sdlt - expected_sdlt) > TAX_BAND_GBP:
        misses.append(sdlt_name)
    allowance = jurisdiction.annual_pension_allowance
    parts.append(f"pension annual allowance: £{allowance:.2f}")
    if abs(allowance - PUBLISHED_PENSION_ALLOWANCE) > TAX_BAND_GBP:
        misses.append("pension annual allowance")
    payslips = {str(item["member"]): item for item in records.payslips or ()}
    for member in household.members:
        if member.current_job is None:
            continue
        slip = payslips.get(member.id)
        if slip is None:
            continue
        modeled_deductions, modeled_pension = _pay_parts(member.current_job.config, jurisdiction)
        stated_tax = slip.get("annual_tax_gbp")
        stated_ni = slip.get("annual_ni_gbp")
        if stated_tax is not None and stated_ni is not None:
            stated = float(stated_tax) + float(stated_ni)
            if abs(modeled_deductions - stated) > TAX_BAND_GBP:
                misses.append(f"{member.id} payslip tax and National Insurance")
        if (
            "annual_pension_gbp" in slip
            and abs(modeled_pension - float(slip["annual_pension_gbp"])) > TAX_BAND_GBP
        ):
            misses.append(f"{member.id} payslip pension")
    status = "pass" if not misses else "miss"
    value = "; ".join(parts)
    if misses:
        value = "miss: " + ", ".join(misses) + "; " + value
    return CheckResult(
        "Tax, NI, pension, and stamp duty",
        value,
        "Within £1 on the published examples",
        status,
        "GOV.UK 2026 to 2027",
    )


def _childcare(events: Sequence[Any], records: HouseholdRecords) -> CheckResult:
    children = [event.config for event in events if getattr(event, "type", None) == "child"]
    if not children:
        return CheckResult(
            "Childcare",
            "no childcare",
            "Within 25%, or backed by a local quote",
            "skip",
            records.data_version,
        )
    if records.childcare is None:
        return _skipped("Childcare", "childcare", "Within 25%, or backed by a local quote", records)
    if records.childcare.get("local_quote"):
        return CheckResult(
            "Childcare",
            "backed by a local quote",
            "Within 25%, or backed by a local quote",
            "pass",
            records.data_version,
        )
    early = float(records.childcare["early_benchmark_monthly_gbp"])
    late = float(records.childcare["late_benchmark_monthly_gbp"])
    misses = []
    parts = []
    for child in children:
        early_gap = _relative_gap(child.childcare_early_monthly_gbp, early)
        late_gap = _relative_gap(child.childcare_late_monthly_gbp, late)
        parts.append(f"early gap {early_gap:.2%}, late gap {late_gap:.2%}")
        if early_gap > CHILDCARE_BAND or late_gap > CHILDCARE_BAND:
            misses.append("fees")
    status = "pass" if not misses else "miss"
    value = "; ".join(parts)
    if misses:
        value = "miss: " + value
    return CheckResult(
        "Childcare",
        value,
        "Within 25%, or backed by a local quote",
        status,
        records.data_version,
    )


def _monthly_net(config: Any, jurisdiction: Any) -> float:
    net, _contribution = jurisdiction.net_pay(
        np.array([float(config.base_salary_gbp)]),
        emp_pension_pct=float(config.employee_pension_pct or 0.0),
        salary_sacrifice=bool(config.salary_sacrifice),
    )
    return float(net[0]) / 12.0


def _annual_net(jurisdiction: Any, gross: float) -> float:
    net, _contribution = jurisdiction.net_pay(np.array([gross]))
    return float(net[0])


def _pay_parts(config: Any, jurisdiction: Any) -> tuple[float, float]:
    gross = float(config.base_salary_gbp)
    pension_pct = float(config.employee_pension_pct or 0.0)
    net, contribution = jurisdiction.net_pay(
        np.array([gross]),
        emp_pension_pct=pension_pct,
        salary_sacrifice=bool(config.salary_sacrifice),
    )
    contribution = float(contribution[0])
    deductions = gross - contribution - float(net[0])
    return deductions, contribution


def _modeled_spending(household: StartingHousehold) -> float:
    spending = household.spending
    monthly = (
        spending.living_monthly_gbp
        + spending.fixed_bills_monthly_gbp
        + spending.discretionary_monthly_gbp
    )
    total = monthly * 12.0
    for item in spending.items:
        months = 12 if item.end is None else max(0, min(12, item.end))
        total += item.monthly_gbp * months
    if household.mortgage is not None:
        total += household.mortgage.monthly_payment_gbp * 12.0
    if household.rent is not None:
        total += household.rent.monthly_gbp * 12.0
    return total


def _balance_after(loan: LoanConfig, months: int) -> float:
    balance = np.array([loan.current_balance_gbp])
    rate = np.array([loan.initial_rate])
    payment = np.array([loan.monthly_payment_gbp])
    for _ in range(months):
        balance = mortgage_closing_balance(balance, rate, payment)
    return float(balance[0])


def _relative_gap(modeled: float, stated: float) -> float:
    if stated == 0.0:
        return 0.0 if modeled == 0.0 else 1.0
    return abs(modeled - stated) / abs(stated)


def _mix_from_records(raw: Any, default: tuple[Holding, ...]) -> tuple[Holding, ...]:
    if not raw:
        return default
    return tuple(
        Holding(
            str(item["index"]),
            float(item["weight"]),
            float(item.get("annual_fee", 0.0)),
            bool(item.get("hedged", False)),
        )
        for item in raw
    )


def _mix_key(mix: Sequence[Holding]) -> tuple[tuple[str, float, float, bool], ...]:
    return tuple(
        sorted(
            (holding.index, holding.weight, holding.annual_fee, holding.hedged) for holding in mix
        )
    )
