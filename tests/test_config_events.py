"""Tests for the event-based household format."""

import ast
import copy
from pathlib import Path
from typing import Any

import pytest
import yaml

from household_planner import config
from household_planner.config import ConfigError
from household_planner.events.base import Timing, TimingReference
from household_planner.events.job import JobConfig
from household_planner.events.scenario import ResolvedScenario, load_scenarios

JOB = {
    "member": "primary",
    "base_salary_gbp": 60000.0,
    "salary_growth_mean": 0.03,
    "salary_growth_std": 0.01,
    "bonus_target_pct": 0.05,
    "bonus_std": 0.02,
    "bonus_max_pct": 0.1,
    "bonus_month_of_year": 3,
    "employee_pension_pct": 0.05,
    "employer_pension_pct": 0.05,
    "salary_sacrifice": True,
    "paid_parental_leave_weeks": 10,
    "rsu_total_usd": 0.0,
    "rsu_vest_years": 4,
    "rsu_cliff_months": 12,
    "pay_rules": "full",
    "bonus_net_share": 0.0,
}
CHILD = {
    "parental_leave": [{"member": "primary", "months": 6, "unpaid_monthly_pay_gbp": 700.0}],
    "childcare_start_age_months": 12,
    "childcare_end_age_months": 48,
    "childcare_early_monthly_gbp": 900.0,
    "childcare_late_monthly_gbp": 1000.0,
    "childcare_fee_change_age_months": 24,
    "childcare_support_monthly_gbp": 100.0,
    "income_caps": [
        {
            "member": "primary",
            "cap_gbp": 50000.0,
            "start": 0,
            "end": {"event": "child_1", "milestone": "childcare_end", "offset_months": 0},
        }
    ],
    "after_childcare_monthly_gbp": 100.0,
    "savings_start_age_months": 0,
    "savings_monthly_gbp": 50.0,
}


def _event(
    event_id: str, kind: str, settings: dict[str, Any], start: Any = 0, end: Any = None
) -> dict[str, Any]:
    """Return a raw event."""
    return {
        "id": event_id,
        "type": kind,
        "name": event_id.title(),
        "timing": {"start": start, "end": end},
        "config": copy.deepcopy(settings),
    }


def _item(item_id: str, monthly: float, end: Any = None) -> dict[str, Any]:
    """Return a raw spending item."""
    item = {
        "id": item_id,
        "name": item_id.title(),
        "monthly_gbp": monthly,
        "growth": {"mode": "fixed", "rate": 0.0},
    }
    if end is not None:
        item["end"] = end
    return item


def _raw() -> dict[str, Any]:
    """Return an invented event-based household file."""
    return {
        "start_month": "2030-01",
        "country": "uk",
        "members": [
            {"id": "primary", "name": "Primary", "pension_gbp": 20000.0},
            {"id": "partner", "name": "Partner", "pension_gbp": 10000.0},
        ],
        "starting_balances": {"cash_gbp": 5000.0, "isa_gbp": 2000.0},
        "spending": {
            "living_monthly_gbp": 1000.0,
            "living_floor_monthly_gbp": 600.0,
            "living_noise_std_gbp": 50.0,
            "fixed_bills_monthly_gbp": 700.0,
            "discretionary_monthly_gbp": 200.0,
            "shock_annual_probability": 0.1,
            "shock_min_gbp": 500.0,
            "shock_max_gbp": 1500.0,
            "items": [_item("holiday", 100.0, end=12), _item("gifts", 50.0)],
        },
        "emergency_fund": {
            "initial_target_gbp": 10000.0,
            "later_target_gbp": 12000.0,
            "switch_month": 48,
            "cash_stress_threshold_gbp": 2000.0,
        },
        "estate_charge": {
            "initial_monthly_gbp": 100.0,
            "index_type": "rpi",
            "fixed_annual_pct": 0.02,
            "annual_reset_month": 3,
        },
        "mortgage": {
            "purchase_price_gbp": 300000.0,
            "current_balance_gbp": 200000.0,
            "initial_rate": 0.04,
            "remaining_months": 240,
            "monthly_payment_gbp": 1200.0,
        },
        "savings_pots": [],
        "shared_events": [
            _event("child_1", "child", CHILD, start=6),
        ],
        "scenarios": [
            {
                "name": "Base",
                "events": [_event("primary_job", "job", JOB)],
                "remove_events": [],
                "overrides": [],
            }
        ],
    }


def _load(tmp_path: Path, raw: dict[str, Any]) -> tuple[ResolvedScenario, ...]:
    """Write a raw household file and load its scenarios."""
    path = tmp_path / "household.yaml"
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    return load_scenarios(path)


def _error(tmp_path: Path, raw: dict[str, Any]) -> ConfigError:
    """Return the error raised while loading a raw household file."""
    with pytest.raises(ConfigError) as caught:
        _load(tmp_path, raw)
    return caught.value


def test_loads_events_with_null_and_timing_references(tmp_path: Path) -> None:
    """Check that events load with their own config types, null ends, and references."""
    raw = _raw()
    reference = {"event": "child_1", "milestone": "start", "offset_months": 2}
    raw["shared_events"][0]["timing"]["start"] = 6

    (scenario,) = _load(tmp_path, raw)
    events = {event.id: event for event in scenario.events}

    assert events["primary_job"].timing == Timing(0, None)
    job = events["primary_job"].config
    assert isinstance(job, JobConfig)
    (cap,) = events["child_1"].config.income_caps
    assert cap.end == TimingReference("child_1", "childcare_end", 0)
    assert events["child_1"].config.parental_leave[0].months == 6
    assert scenario.members == ("primary", "partner")
    assert len(scenario.view(120).events) == 2
    assert [item.id for item in scenario.household.spending.items] == ["holiday", "gifts"]
    del reference


def test_scenario_replaces_removes_and_overrides(tmp_path: Path) -> None:
    """Check that a scenario replaces, removes, and adds events and overrides values."""
    raw = _raw()
    raw["scenarios"].append(
        {
            "name": "Changed",
            "events": [],
            "remove_events": [],
            "overrides": [
                {"key": "spending.discretionary_monthly_gbp", "value": 250.0},
                {"key": "members.partner.pension_gbp", "value": 15000},
                {"key": "spending.items.holiday.monthly_gbp", "value": 300.0},
                {"key": "spending.items.gifts", "value": None},
            ],
        }
    )

    base, changed = _load(tmp_path, raw)

    assert [event.id for event in changed.events] == ["child_1"]
    assert changed.household.spending.items[0].monthly_gbp == 300.0
    assert [item.id for item in changed.household.spending.items] == ["holiday"]
    assert changed.household.spending.discretionary_monthly_gbp == 250.0
    assert changed.household.members[1].pension_gbp == 15000.0
    assert base.household.spending.discretionary_monthly_gbp == 200.0
    assert base.household.members[1].pension_gbp == 10000.0


@pytest.mark.parametrize(
    ("change", "key"),
    [
        (lambda e: e["config"].update(base_salary_gbp="high"), "config.base_salary_gbp"),
        (lambda e: e["config"].pop("member"), "config.member"),
        (lambda e: e["config"].update(extra=1), "config.extra"),
        (
            lambda e: e["timing"].update(end={"event": "child_1", "offset_months": 0}),
            "timing.end.milestone",
        ),
        (lambda e: e["timing"].update(start=None), "timing.start"),
        (lambda e: e.update(type="unknown"), "type"),
        (lambda e: e.pop("name"), "name"),
    ],
)
def test_event_errors_record_their_location(tmp_path: Path, change: Any, key: str) -> None:
    """Check that event errors name and record the scenario, event, and key."""
    raw = _raw()
    change(raw["scenarios"][0]["events"][0])

    error = _error(tmp_path, raw)

    assert (error.scenario, error.event_id, error.key) == ("Base", "primary_job", key)
    assert "scenario 'Base', event 'primary_job'" in str(error)


def test_shared_event_errors_record_their_location(tmp_path: Path) -> None:
    """Check that errors in shared events are located too."""
    raw = _raw()
    raw["shared_events"][0]["config"]["parental_leave"][0]["months"] = 1.5

    error = _error(tmp_path, raw)

    assert (error.scenario, error.event_id, error.key) == (
        "shared_events",
        "child_1",
        "config.parental_leave[0].months",
    )


def test_resolution_errors_record_their_location(tmp_path: Path) -> None:
    """Check that errors found when resolving events record their location."""
    raw = _raw()
    raw["scenarios"][0]["events"][0]["config"]["pay_rules"] = "other"
    (scenario,) = _load(tmp_path, raw)

    with pytest.raises(ConfigError) as caught:
        scenario.view(120)

    error = caught.value
    assert (error.scenario, error.event_id, error.key) == (
        "Base",
        "primary_job",
        "config.pay_rules",
    )


@pytest.mark.parametrize(
    ("changes", "key"),
    [
        ({"remove_events": ["missing"]}, "remove_events"),
        ({"overrides": [{"key": "spending.missing", "value": 1.0}]}, "overrides[0].key"),
        ({"overrides": [{"key": "members.other.pension_gbp", "value": 1.0}]}, "overrides[0].key"),
        ({"overrides": [{"key": "members.primary.name", "value": "X"}]}, "overrides[0].key"),
        ({"overrides": [{"key": "mortgage.remaining_months", "value": 1.5}]}, "overrides[0].key"),
        (
            {"overrides": [{"key": "estate_charge.index_type", "value": "x"}]},
            "estate_charge.index_type",
        ),
    ],
)
def test_invalid_scenario_changes_are_rejected(
    tmp_path: Path, changes: dict[str, Any], key: str
) -> None:
    """Check that unknown removals and invalid overrides are rejected."""
    raw = _raw()
    raw["scenarios"][0].update(changes)

    error = _error(tmp_path, raw)

    assert (error.scenario, error.key) == ("Base", key)


def test_config_does_not_import_simulation_code() -> None:
    """Check that `config.py` imports no other household planner module."""
    tree = ast.parse(Path(config.__file__).read_text(encoding="utf-8"))
    modules = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    modules += [
        a.name for node in ast.walk(tree) if isinstance(node, ast.Import) for a in node.names
    ]

    assert not any(module.startswith("household_planner") for module in modules)
