"""Tests for converting earlier household configs."""

import copy
from datetime import date
from typing import Any

import numpy as np
import pytest
import yaml

from household_planner import config, jurisdictions, macro
from household_planner.calendar import CalendarMonth
from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    EventSchema,
    event_household_from_mapping,
    load_market_priors,
    market_priors_from_mapping,
)
from household_planner.config_io import event_household_to_mapping, market_priors_to_mapping
from household_planner.config_migration import migrate_household, migrate_market
from household_planner.engine import run_simulation
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, Timing
from household_planner.events.scenario import resolve_scenarios
from household_planner.fits import DataSource, SavedFit
from household_planner.jurisdictions.uk import UKJurisdiction

SCHEMA = EventSchema(EventConfig, Timing, REGISTRY.config_types())
MARKET = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")


def _example() -> dict[str, Any]:
    """Return the example household file as a plain mapping."""
    return yaml.safe_load((DEFAULT_CONFIG_FOLDER / "example_household.yaml").read_text("utf-8"))


def _country(event_id: str = "country", start: Any = 0, end: Any = None, key: str = "uk") -> Any:
    """Return a raw `country` event of the earlier format."""
    return {
        "id": event_id,
        "type": "country",
        "name": "Country",
        "timing": {"start": start, "end": end},
        "config": {"jurisdiction": key},
    }


def _earlier() -> dict[str, Any]:
    """Return the example household in the earlier format."""
    raw = _example()
    del raw["country"]
    raw["shared_events"].insert(0, _country())
    for member in raw["members"]:
        job = member.pop("current_job", None)
        if job is not None:
            end = job.pop("end", None)
            raw["shared_events"].insert(
                1,
                {
                    "id": f"{member['id']}_job",
                    "type": "job",
                    "name": member["name"],
                    "timing": {"start": 0, "end": end},
                    "config": job,
                },
            )
    (cap,) = _shared(raw, "child_1")["config"].pop("income_caps")
    for scenario in raw["scenarios"]:
        uncapped = [e for e in scenario["events"] if e["type"] == "child"]
        scenario["events"] = [e for e in scenario["events"] if e["type"] != "child"]
        for event in scenario["events"]:
            if event["type"] == "job":
                event["config"]["income_cap"] = {
                    "enabled": not uncapped,
                    "cap_gbp": cap["cap_gbp"],
                    "end": copy.deepcopy(cap["end"]),
                }
    for event in _events(raw):
        if event["type"] == "job":
            event["config"]["usd_to_gbp"] = MARKET.usd_to_gbp
            event["config"].setdefault(
                "income_cap", {"enabled": False, "cap_gbp": 0.0, "end": None}
            )
    return raw


def _events(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """Return every event of a raw household."""
    return [*raw["shared_events"], *(e for s in raw["scenarios"] for e in s["events"])]


def _earlier_market() -> dict[str, Any]:
    """Return the example market assumptions in the earlier format."""
    raw = market_priors_to_mapping(MARKET)
    del raw["usd_to_gbp"]
    return raw


def _shared(raw: dict[str, Any], event_id: str) -> dict[str, Any]:
    """Return a shared event of a raw household."""
    return next(event for event in raw["shared_events"] if event["id"] == event_id)


def _ref(milestone: str, offset: int = 0, event: str = "country") -> dict[str, Any]:
    """Return a raw timing reference."""
    return {"event": event, "milestone": milestone, "offset_months": offset}


def test_earlier_example_converts_to_the_current_example() -> None:
    """Check that the earlier example becomes the current one and the input is untouched."""
    raw = _earlier()
    before = copy.deepcopy(raw)

    migrated = migrate_household(raw)

    assert raw == before
    expected = event_household_from_mapping(_example(), SCHEMA)
    loaded = event_household_from_mapping(migrated, SCHEMA)
    assert loaded == expected
    assert event_household_to_mapping(loaded) == migrated


def test_converted_config_matches_with_saved_fits() -> None:
    """Check that a converted config gives the same results with saved fits."""
    source = DataSource(
        "Synthetic", CalendarMonth(2000, 1), CalendarMonth(2020, 1), date(2020, 2, 1), "s", 21
    )
    draws = {name: np.array([v]) for name, v in (("mean", 0.02), ("persistence", 0.4))}
    draws["shock_scale"] = np.array([0.01])
    fits = {
        driver: SavedFit(
            driver, macro.YEARLY_AR1, (source,), 3, None, draws, "limited", (), {driver: 0.02}
        )
        for driver in macro.InflationProcess.drivers
    }
    (current, *_) = resolve_scenarios(event_household_from_mapping(_example(), SCHEMA))
    (converted, *_) = resolve_scenarios(
        event_household_from_mapping(migrate_household(_earlier()), SCHEMA)
    )
    run = {"n_paths": 5, "months": 24, "fits": fits, "monthly": True}

    market = market_priors_from_mapping(migrate_market(_earlier_market(), _earlier()))

    assert run_simulation(converted, market, **run) == run_simulation(current, MARKET, **run)


def test_scenario_country_becomes_an_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that a scenario with its own country gets a country override."""
    monkeypatch.setattr(
        jurisdictions, "JURISDICTIONS", dict(jurisdictions.JURISDICTIONS) | {"zz": UKJurisdiction}
    )
    monkeypatch.setattr(config, "COUNTRIES", (*config.COUNTRIES, "zz"))
    raw = _earlier()
    second = raw["scenarios"][1]
    second["remove_events"] = ["country"]
    second["events"].append(_country("abroad", key="zz"))

    migrated = migrate_household(raw)

    assert migrated["country"] == "uk"
    assert migrated["scenarios"][0]["overrides"] == []
    assert migrated["scenarios"][1]["remove_events"] == []
    assert migrated["scenarios"][1]["overrides"] == [{"key": "country", "value": "zz"}]


def test_references_to_the_country_event_keep_their_month() -> None:
    """Check that timing and config months linked to the country event are fixed in place."""
    raw = _earlier()
    _shared(raw, "country")["timing"]["end"] = 120
    _shared(raw, "holiday")["timing"] = {"start": _ref("start", 2), "end": _ref("end", -100)}
    job = raw["scenarios"][0]["events"][0]
    job["config"]["income_cap"]["end"] = _ref("start", 30)
    _shared(raw, "laptop")["timing"]["end"] = _ref("end", event="holiday")

    migrated = migrate_household(raw)

    assert _shared(migrated, "holiday")["timing"] == {"start": 2, "end": 20}
    assert _shared(migrated, "child_1")["config"]["income_caps"][0]["end"] == 30
    assert _shared(migrated, "laptop")["timing"]["end"] == _ref("end", event="holiday")


def test_shared_reference_that_differs_by_scenario_is_copied() -> None:
    """Check that a shared event keeps each scenario's resolved month."""
    raw = _earlier()
    _shared(raw, "country")["timing"]["end"] = 120
    _shared(raw, "gifts")["timing"]["end"] = _ref("end")
    raw["scenarios"][1]["events"].append(_country(end=150))

    migrated = migrate_household(raw)
    scenarios = resolve_scenarios(event_household_from_mapping(migrated, SCHEMA))

    ends = [next(e.timing.end for e in s.events if e.id == "gifts") for s in scenarios]
    assert ends == [120, 150, 120, 120]


def test_country_event_replacing_a_shared_event_leaves_it_out() -> None:
    """Check that a shared event replaced by a country event stays out of that scenario."""
    raw = _earlier()
    scenario = raw["scenarios"][1]
    scenario["remove_events"] = ["country"]
    scenario["events"].append(_country("holiday"))

    migrated = migrate_household(raw)
    first, second, *_ = resolve_scenarios(event_household_from_mapping(migrated, SCHEMA))

    assert migrated["scenarios"][1]["remove_events"] == ["holiday"]
    assert "holiday" in {event.id for event in first.events}
    assert "holiday" not in {event.id for event in second.events}


def test_unused_shared_event_keeps_its_resolved_month() -> None:
    """Check that a shared event no scenario uses can be restored after conversion."""
    raw = _earlier()
    _shared(raw, "holiday")["timing"]["start"] = _ref("start", 2)
    for scenario in raw["scenarios"]:
        scenario["remove_events"] = ["holiday"]

    migrated = migrate_household(raw)
    migrated["scenarios"][0]["remove_events"] = []
    restored, *_ = resolve_scenarios(event_household_from_mapping(migrated, SCHEMA))

    holiday = next(event for event in restored.view(120).events if event.id == "holiday")
    assert holiday.timing.start == 2


@pytest.mark.parametrize(
    ("events", "event_id", "key"),
    [
        ([_country(end=120), _country("later", start=120)], "later", "type"),
        ([_country(start=1)], "country", "timing.start"),
        ([_country(end=60)], "country", "timing.end"),
        ([_country(key="fr")], "country", "config.jurisdiction"),
        ([_country(start=_ref("start", event="missing"))], "country", "timing.start"),
        ([], "country", "type"),
    ],
)
def test_unconvertible_country_events_are_refused(
    events: list[dict[str, Any]], event_id: str, key: str
) -> None:
    """Check that a refusal names the scenario and the event."""
    raw = _earlier()
    scenario = raw["scenarios"][1]
    if not events:
        scenario["remove_events"] = ["country"]
    scenario["events"] += events

    with pytest.raises(ConfigError) as caught:
        migrate_household(raw)

    error = caught.value
    assert (error.scenario, error.event_id, error.key) == (scenario["name"], event_id, key)


def test_current_format_is_refused() -> None:
    """Check that a config already in the current format is not converted again."""
    with pytest.raises(ConfigError, match="already in the current format"):
        migrate_household(_example())


def test_job_exchange_rate_moves_to_the_market() -> None:
    """Check that the jobs' shared exchange rate becomes a market assumption."""
    raw = _earlier_market()
    before = copy.deepcopy(raw)

    migrated = migrate_market(raw, _earlier())

    assert raw == before
    assert market_priors_from_mapping(migrated) == MARKET
    assert all("usd_to_gbp" not in e["config"] for e in _events(migrate_household(_earlier())))


def test_converted_jobs_keep_their_optional_settings() -> None:
    """Check that conversion keeps growth, bonus, and RSU settings."""
    raw = _earlier()
    settings = {
        "growth": {"mode": "linked", "rate": 0.01, "variation_std": 0.02},
        "bonus_variation": True,
        "rsu_index": "equity_developed",
        "rsu_company_std": 0.2,
    }
    raw["scenarios"][0]["events"][0]["config"] |= settings

    migrated = migrate_household(raw)

    job = migrated["scenarios"][0]["events"][0]["config"]
    assert {key: job[key] for key in settings} == settings


def test_different_exchange_rates_are_refused() -> None:
    """Check that jobs with different exchange rates are refused and named."""
    raw = _earlier()
    scenario = raw["scenarios"][1]
    scenario["events"][0]["config"]["usd_to_gbp"] = 0.7

    for convert in (
        lambda: migrate_household(raw),
        lambda: migrate_market(_earlier_market(), raw),
    ):
        with pytest.raises(ConfigError, match="partner_job") as caught:
            convert()
        error = caught.value
        assert (error.scenario, error.event_id, error.key) == (
            scenario["name"],
            "primary_job",
            "config.usd_to_gbp",
        )


def test_market_without_jobs_needs_a_rate() -> None:
    """Check that a household without jobs needs the exchange rate supplied."""
    raw = _earlier()
    raw["shared_events"] = [e for e in raw["shared_events"] if e["type"] != "job"]
    for scenario in raw["scenarios"]:
        scenario["events"] = [e for e in scenario["events"] if e["type"] != "job"]

    with pytest.raises(ConfigError, match="must be supplied"):
        migrate_market(_earlier_market(), raw)
    assert migrate_market(_earlier_market(), raw, usd_to_gbp=0.75)["usd_to_gbp"] == 0.75


def test_current_market_format_is_refused() -> None:
    """Check that market assumptions already in the current format are not converted again."""
    with pytest.raises(ConfigError, match="already in the current format"):
        migrate_market(market_priors_to_mapping(MARKET), _earlier())


def _current_job(scenario: Any, member: str = "partner") -> Any:
    """Return a member's current job in a resolved scenario."""
    return next(m.current_job for m in scenario.household.members if m.id == member)


def test_shared_job_at_month_0_becomes_the_current_job() -> None:
    """Check that a shared job at month 0 moves and other jobs stay events."""
    raw = _earlier()
    _shared(raw, "partner_job")["timing"]["end"] = 60
    later = copy.deepcopy(_shared(raw, "partner_job"))
    later |= {"id": "later_job", "timing": {"start": 60, "end": None}}
    raw["shared_events"].append(later)

    migrated = migrate_household(raw)

    assert migrated["members"][1]["current_job"]["end"] == 60
    assert "current_job" not in migrated["members"][0]
    ids = [event["id"] for event in migrated["shared_events"]]
    assert "partner_job" not in ids and "later_job" in ids
    assert migrated["scenarios"][0]["events"][0]["id"] == "primary_job"


def test_scenario_changes_to_a_current_job_become_overrides() -> None:
    """Check that changes and removals of a moved job become overrides."""
    raw = _earlier()
    shared = _shared(raw, "partner_job")
    shared["config"] |= {"pay_rules": "full", "rsu_total_usd": 0.0}
    changed = copy.deepcopy(shared)
    changed["config"]["base_salary_gbp"] = 60000.0
    changed["config"]["income_cap"] = {
        "enabled": True,
        "cap_gbp": 50000.0,
        "end": _ref("childcare_end", event="child_1"),
    }
    changed["config"]["growth"] = {"mode": "fixed", "rate": 0.02}
    changed["timing"]["end"] = 48
    raw["scenarios"][1]["events"].append(changed)
    raw["scenarios"][2]["remove_events"] = ["partner_job"]
    later = copy.deepcopy(shared)
    later["timing"]["start"] = 12
    raw["scenarios"][3]["events"].append(later)

    migrated = migrate_household(raw)
    first, second, third, fourth = resolve_scenarios(event_household_from_mapping(migrated, SCHEMA))

    assert migrated["scenarios"][0]["overrides"] == []
    job = _current_job(second)
    assert job.config.base_salary_gbp == 60000.0
    assert job.config.growth.rate == 0.02
    (moved,) = second.view(120).income_caps
    assert (moved.member, moved.cap_gbp, moved.start, moved.end) == ("partner", 50000.0, 0, 48)
    assert job.end == 48
    assert [e.id for e in second.events if e.type == "job"] == ["primary_job"]
    assert _current_job(third) is None
    assert migrated["scenarios"][2]["remove_events"] == []
    assert _current_job(fourth) is None
    assert "partner_job" in {e.id for e in fourth.events}
    for scenario in (first, second, third, fourth):
        scenario.view(120)


def test_references_to_a_moved_job_keep_their_month() -> None:
    """Check that months linked to a moved job are fixed, also in unused shared events."""
    raw = _earlier()
    _shared(raw, "partner_job")["timing"]["end"] = 100
    _shared(raw, "holiday")["timing"]["start"] = _ref("start", 3, "partner_job")
    _shared(raw, "laptop")["timing"]["end"] = _ref("end", -10, "partner_job")
    for scenario in raw["scenarios"]:
        scenario["remove_events"] = ["laptop"]

    migrated = migrate_household(raw)

    assert _shared(migrated, "holiday")["timing"]["start"] == 3
    assert _shared(migrated, "laptop")["timing"]["end"] == 90


def test_unconvertible_jobs_are_refused() -> None:
    """Check that overlapping jobs and jobs starting at month 0 only sometimes are refused."""
    raw = _earlier()
    scenario = raw["scenarios"][1]
    extra = copy.deepcopy(_shared(raw, "partner_job"))
    extra["id"] = "extra"
    scenario["events"].append(extra)
    with pytest.raises(ConfigError) as caught:
        migrate_household(raw)
    assert (caught.value.scenario, caught.value.event_id) == (scenario["name"], "extra")

    raw = _earlier()
    _shared(raw, "partner_job")["timing"]["start"] = _ref("start", event="holiday")
    scenario = raw["scenarios"][1]
    holiday = copy.deepcopy(_shared(raw, "holiday"))
    holiday["timing"]["start"] = 2
    scenario["events"].append(holiday)
    with pytest.raises(ConfigError) as caught:
        migrate_household(raw)
    assert (caught.value.scenario, caught.value.event_id) == (scenario["name"], "partner_job")


@pytest.mark.parametrize("replaced", [False, True])
def test_unused_shared_job_linked_to_a_scenario_event_converts(replaced: bool) -> None:
    """Check that an unused shared job's start resolves in the scenarios that could restore it."""
    raw = _earlier()
    job = _shared(raw, "partner_job")
    job["timing"]["start"] = _ref("start", event="cue")
    cue = copy.deepcopy(_shared(raw, "holiday")) | {"id": "cue"}
    for scenario in raw["scenarios"]:
        scenario["events"].append(copy.deepcopy(cue))
        if replaced:
            own = copy.deepcopy(job)
            own["timing"]["start"] = 0
            scenario["events"].append(own)
        else:
            scenario["remove_events"] = ["partner_job"]

    migrated = migrate_household(raw)

    assert "current_job" in migrated["members"][1]
    for scenario in resolve_scenarios(event_household_from_mapping(migrated, SCHEMA)):
        assert (_current_job(scenario) is not None) == replaced
        scenario.view(120)


def _caps(raw: dict[str, Any], index: int = 0) -> list[tuple[str, str, int, int | None]]:
    """Return the resolved income caps of one scenario of a converted household."""
    scenario = resolve_scenarios(event_household_from_mapping(raw, SCHEMA))[index]
    return [(c.event_id, c.member, c.start, c.end) for c in scenario.view(120).income_caps]


def test_income_cap_moves_to_the_child_its_end_refers_to() -> None:
    """Check that a cap goes to its referenced child, or else to the earliest child."""
    raw = _earlier()
    scenario = raw["scenarios"][0]
    second = copy.deepcopy(_shared(raw, "child_1"))
    second |= {"id": "child_2", "timing": {"start": 40, "end": None}}
    scenario["events"].append(second)
    job = scenario["events"][0]
    job["config"]["income_cap"]["end"] = _ref("childcare_end", event="child_2")

    assert _caps(migrate_household(raw)) == [("child_2", "primary", 0, 100)]

    job["config"]["income_cap"]["end"] = 50
    assert _caps(migrate_household(raw)) == [("child_1", "primary", 0, 50)]


@pytest.mark.parametrize(
    ("timing", "end", "expected"),
    [
        ({"start": 6, "end": None}, None, [(6, None)]),
        ({"start": 6, "end": 30}, None, [(6, 30)]),
        ({"start": 6, "end": 30}, 40, [(6, 30)]),
        ({"start": 6, "end": 30}, 20, [(6, 20)]),
        ({"start": 6, "end": None}, 6, []),
    ],
)
def test_converted_income_caps_cover_the_same_months(
    timing: dict[str, Any], end: int | None, expected: list[tuple[int, int | None]]
) -> None:
    """Check that a converted cap stays within its earlier job's months."""
    raw = _earlier()
    job = raw["scenarios"][0]["events"][0]
    job["timing"] = timing
    job["config"]["income_cap"]["end"] = end

    assert [(start, stop) for _, _, start, stop in _caps(migrate_household(raw))] == expected


def test_income_cap_without_a_child_is_refused() -> None:
    """Check that a cap in a scenario without a child is refused and named."""
    raw = _earlier()
    scenario = raw["scenarios"][0]
    scenario["remove_events"] = ["child_1"]

    with pytest.raises(ConfigError) as caught:
        migrate_household(raw)

    error = caught.value
    assert (error.scenario, error.event_id, error.key) == (
        scenario["name"],
        "primary_job",
        "config.income_cap",
    )
