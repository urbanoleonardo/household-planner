"""Tests for converting earlier household configs."""

import copy
from dataclasses import replace
from typing import Any

import pytest
import yaml

from household_planner import config, jurisdictions
from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    ConfigSet,
    EventSchema,
    event_household_from_mapping,
    load_market_priors,
    market_priors_from_mapping,
)
from household_planner.config_io import (
    event_household_to_mapping,
    market_priors_to_mapping,
    write_config_set,
)
from household_planner.config_migration import (
    CONVERT_COMMAND,
    convert_config_folder,
    main,
    migrate_household,
    migrate_market,
)
from household_planner.engine import run_simulation
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, Timing
from household_planner.events.scenario import resolve_scenarios
from household_planner.jurisdictions.uk import UKJurisdiction
from tests.example_fixture import EARLIER_EXAMPLE
from tests.synthetic_fits import synthetic_fits

SCHEMA = EventSchema(EventConfig, Timing, REGISTRY.config_types())
MARKET = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")


def _example() -> dict[str, Any]:
    """Return the example household file as a plain mapping."""
    return yaml.safe_load((EARLIER_EXAMPLE).read_text("utf-8"))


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
    items = raw["spending"].pop("items")
    pots = raw.pop("savings_pots")
    remortgage = raw["mortgage"].pop("remortgage")
    home = next(i for i, event in enumerate(raw["shared_events"]) if event["type"] == "new_home")
    planned = raw["shared_events"][home]
    checks = (*planned["config"]["earlier_checks"], planned["timing"]["start"])
    raw["shared_events"][home] = {
        "id": planned["id"],
        "type": "housing",
        "name": planned["name"],
        "timing": {"start": 0, "end": None},
        "config": {
            "remortgage": {
                "offset_months": remortgage["fixed_until"],
                "ltv_pot_monthly_gbp": remortgage["ltv_pot_monthly_gbp"],
                "target_ltv": remortgage["target_ltv"],
                "interval_months": remortgage["interval_months"],
                "ltv_mode": remortgage["ltv_mode"],
                "lump_trigger_gbp": remortgage["lump_trigger_gbp"],
            },
            "goal": {
                "price_gbp": planned["config"]["price_gbp"],
                "contingency_gbp": planned["config"]["contingency_gbp"],
                "max_monthly_mortgage_gbp": planned["config"]["max_monthly_mortgage_gbp"],
                "mortgage_term_months": planned["config"]["mortgage_term_months"],
                "move_fees_gbp": planned["config"]["move_fees_gbp"],
                "report_offsets_months": list(checks),
            },
        },
    }
    goals = [
        {
            "id": item["id"],
            "type": "spending_goal",
            "name": item["name"],
            "timing": {"start": 0, "end": item.get("end")},
            "config": {
                "kind": "outflow",
                "monthly_gbp": item["monthly_gbp"],
                "target_gbp": 0.0,
                **(
                    {}
                    if item["growth"] == {"mode": "fixed", "rate": 0.0}
                    else {"growth": item["growth"]}
                ),
            },
        }
        for item in items
    ]
    goals += [
        {
            "id": pot["id"],
            "type": "spending_goal",
            "name": pot["name"],
            "timing": {"start": pot.get("start") or 0, "end": pot.get("end")},
            "config": {
                "kind": "reserve",
                "monthly_gbp": pot["monthly_gbp"],
                "target_gbp": pot["target_gbp"],
                **({} if pot.get("growth") is None else {"growth": pot["growth"]}),
            },
        }
        for pot in pots
    ]
    raw["shared_events"][home:home] = goals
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
    home = next(event for event in loaded.shared_events if event.type == "new_home")
    assert home.config.amount_basis == "start_month"
    expected_home = next(event for event in expected.shared_events if event.type == "new_home")
    expected = replace(
        expected,
        shared_events=tuple(
            replace(event, config=replace(event.config, amount_basis="start_month"))
            if event.id == expected_home.id
            else event
            for event in expected.shared_events
        ),
    )
    assert loaded == expected
    assert event_household_to_mapping(loaded) == migrated


def test_converted_config_matches_with_saved_fits() -> None:
    """Check that a converted config gives the same results with saved fits."""
    fits = synthetic_fits()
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
    _shared(raw, "child_1")["timing"] = {"start": _ref("start", 2), "end": _ref("end", -100)}
    job = raw["scenarios"][0]["events"][0]
    job["config"]["income_cap"]["end"] = _ref("start", 30)

    migrated = migrate_household(raw)

    assert _shared(migrated, "child_1")["timing"] == {"start": 2, "end": 20}
    assert _shared(migrated, "child_1")["config"]["income_caps"][0]["end"] == 30
    assert _shared(migrated, "home")["timing"] == {"start": 108, "end": None}


def test_shared_reference_that_differs_by_scenario_is_copied() -> None:
    """Check that a shared event keeps each scenario's resolved month."""
    raw = _earlier()
    _shared(raw, "country")["timing"]["end"] = 120
    gifts = next(item for item in raw["shared_events"] if item["id"] == "gifts")
    gifts["timing"]["end"] = _ref("end")
    raw["scenarios"][1]["events"].append(_country(end=150))

    migrated = migrate_household(raw)
    scenarios = resolve_scenarios(event_household_from_mapping(migrated, SCHEMA))

    ends = [
        next(item.end for item in s.household.spending.items if item.id == "gifts")
        for s in scenarios
    ]
    assert ends == [120, 150, 120, 120]


def test_country_event_replacing_a_shared_event_leaves_it_out() -> None:
    """Check that a shared event replaced by a country event stays out of that scenario."""
    raw = _earlier()
    scenario = raw["scenarios"][1]
    scenario["remove_events"] = ["country"]
    scenario["events"].append(_country("home"))

    migrated = migrate_household(raw)
    first, second, *_ = resolve_scenarios(event_household_from_mapping(migrated, SCHEMA))

    assert migrated["scenarios"][1]["remove_events"] == ["home"]
    assert "home" in {event.id for event in first.events}
    assert "home" not in {event.id for event in second.events}


def test_unused_shared_event_keeps_its_resolved_month() -> None:
    """Check that a shared event no scenario uses can be restored after conversion."""
    raw = _earlier()
    for scenario in raw["scenarios"]:
        scenario["remove_events"] = ["home"]

    migrated = migrate_household(raw)
    migrated["scenarios"][0]["remove_events"] = []
    restored, *_ = resolve_scenarios(event_household_from_mapping(migrated, SCHEMA))

    home = next(event for event in restored.view(120).events if event.id == "home")
    assert home.timing.start == 108


@pytest.mark.parametrize(
    ("events", "event_id", "key"),
    [
        ([_country(end=120), _country("later", start=120)], "later", "type"),
        ([_country(start=1)], "country", "timing.start"),
        ([_country(end=30)], "country", "timing.end"),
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
    _shared(raw, "child_1")["timing"]["start"] = _ref("start", 3, "partner_job")
    for scenario in raw["scenarios"]:
        scenario["remove_events"] = ["home"]

    migrated = migrate_household(raw)

    assert _shared(migrated, "child_1")["timing"]["start"] == 3
    assert _shared(migrated, "home")["timing"]["end"] is None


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
    _shared(raw, "partner_job")["timing"]["start"] = _ref("start", event="home")
    scenario = raw["scenarios"][1]
    home = copy.deepcopy(_shared(raw, "home"))
    home["timing"]["start"] = 2
    scenario["events"].append(home)
    with pytest.raises(ConfigError) as caught:
        migrate_household(raw)
    assert (caught.value.scenario, caught.value.event_id) == (scenario["name"], "home")
    assert caught.value.key == "timing.start"


@pytest.mark.parametrize("replaced", [False, True])
def test_unused_shared_job_linked_to_a_scenario_event_converts(replaced: bool) -> None:
    """Check that an unused shared job's start resolves in the scenarios that could restore it."""
    raw = _earlier()
    job = _shared(raw, "partner_job")
    job["timing"]["start"] = _ref("start", event="cue")
    cue = copy.deepcopy(_shared(raw, "child_1")) | {
        "id": "cue",
        "timing": {"start": 0, "end": None},
    }
    cue["config"]["parental_leave"] = []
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


def test_shared_goals_become_items_and_pots() -> None:
    """Check that converted goals keep their months, growth, and earlier draw names."""
    raw = _earlier()
    gifts = next(event for event in raw["shared_events"] if event["id"] == "gifts")
    gifts["config"]["growth"] = {"mode": "linked", "rate": 0.01}
    pot = next(event for event in raw["shared_events"] if event["id"] == "savings_pot")
    pot["config"]["growth"] = {"mode": "fixed", "rate": 0.02}
    pot["timing"]["start"] = 3

    migrated = migrate_household(raw)
    loaded = event_household_from_mapping(migrated, SCHEMA)

    holiday = next(item for item in loaded.household.spending.items if item.id == "holiday")
    grown = next(item for item in loaded.household.spending.items if item.id == "gifts")
    saved = loaded.household.savings_pots[0]
    assert holiday.growth.mode == "fixed" and holiday.growth.rate == 0.0
    assert holiday.end == 6
    assert grown.growth.mode == "linked" and grown.growth.rate == 0.01
    assert (saved.start, saved.growth.rate if saved.growth else None) == (3, 0.02)
    assert all(event["type"] != "spending_goal" for event in migrated["shared_events"])


def test_scenario_goal_changes_become_overrides() -> None:
    """Check that a scenario can change or remove a converted item or pot."""
    raw = _earlier()
    holiday = copy.deepcopy(
        next(event for event in raw["shared_events"] if event["id"] == "holiday")
    )
    holiday["config"]["monthly_gbp"] = 200.0
    raw["scenarios"][1]["events"].append(holiday)
    raw["scenarios"][2]["remove_events"] = ["savings_pot"]

    migrated = migrate_household(raw)
    scenarios = resolve_scenarios(event_household_from_mapping(migrated, SCHEMA))

    assert scenarios[1].household.spending.items[0].monthly_gbp == 200.0
    assert scenarios[2].household.savings_pots == ()


@pytest.mark.parametrize(
    ("change", "event_id", "key"),
    [
        (
            lambda raw: next(e for e in raw["shared_events"] if e["id"] == "holiday").update(
                timing={"start": 2, "end": 6}
            ),
            "holiday",
            "timing.start",
        ),
        (
            lambda raw: raw["scenarios"][0]["events"].append(
                {
                    "id": "extra",
                    "type": "spending_goal",
                    "name": "Extra",
                    "timing": {"start": 0, "end": None},
                    "config": {"kind": "outflow", "monthly_gbp": 10.0, "target_gbp": 0.0},
                }
            ),
            "extra",
            "type",
        ),
    ],
)
def test_unconvertible_goals_are_refused(change: Any, event_id: str, key: str) -> None:
    """Check that a late outflow or a scenario-only goal is refused and named."""
    raw = _earlier()
    change(raw)

    with pytest.raises(ConfigError) as caught:
        migrate_household(raw)

    error = caught.value
    assert error.event_id == event_id and error.key == key


@pytest.mark.parametrize("where", ["shared", "replacement", "unused"])
def test_outflow_target_is_refused(where: str) -> None:
    """Check that an earlier outflow with a non-zero target is refused and named."""
    raw = _earlier()
    holiday = next(event for event in raw["shared_events"] if event["id"] == "holiday")
    if where == "shared":
        holiday["config"]["target_gbp"] = 5.0
        scenario = raw["scenarios"][0]["name"]
    elif where == "replacement":
        changed = copy.deepcopy(holiday)
        changed["config"]["target_gbp"] = 5.0
        raw["scenarios"][1]["events"].append(changed)
        scenario = raw["scenarios"][1]["name"]
    else:
        holiday["config"]["target_gbp"] = 5.0
        for item in raw["scenarios"]:
            item["remove_events"] = ["holiday"]
        scenario = "shared_events"

    with pytest.raises(ConfigError) as caught:
        migrate_household(raw)

    error = caught.value
    assert (error.scenario, error.event_id, error.key) == (
        scenario,
        "holiday",
        "config.target_gbp",
    )
    assert "must be 0 for an outflow" in str(error)


@pytest.mark.parametrize(
    ("change", "key"),
    [
        (lambda home: home["timing"].update(start=6), "timing.start"),
        (lambda home: home["timing"].update(end=120), "timing.end"),
    ],
)
def test_unconvertible_housing_is_refused(change: Any, key: str) -> None:
    """Check that a later or ended housing event is refused and named."""
    raw = _earlier()
    home = next(event for event in raw["shared_events"] if event["id"] == "home")
    change(home)

    with pytest.raises(ConfigError) as caught:
        migrate_household(raw)

    error = caught.value
    assert error.event_id == "home" and error.key == key


@pytest.mark.parametrize("where", ["shared", "replacement"])
def test_unsorted_housing_reports_are_refused(where: str) -> None:
    """Check that housing report months out of date order are refused and named."""
    raw = _earlier()
    home = next(event for event in raw["shared_events"] if event["id"] == "home")
    offsets = [108, 72, 84]
    if where == "shared":
        home["config"]["goal"]["report_offsets_months"] = offsets
        scenario = raw["scenarios"][0]["name"]
    else:
        changed = copy.deepcopy(home)
        changed["config"]["goal"]["report_offsets_months"] = offsets
        raw["scenarios"][0]["events"].append(changed)
        scenario = raw["scenarios"][0]["name"]

    with pytest.raises(ConfigError) as caught:
        migrate_household(raw)

    error = caught.value
    assert (error.scenario, error.event_id, error.key) == (
        scenario,
        "home",
        "config.goal.report_offsets_months",
    )
    assert "must be in date order" in str(error)


def _write_earlier(folder: Any) -> None:
    """Write the earlier example household and market files to a folder."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "household.yaml").write_text(yaml.safe_dump(_earlier(), sort_keys=False), "utf-8")
    (folder / "market.yaml").write_text(yaml.safe_dump(_earlier_market(), sort_keys=False), "utf-8")


def test_command_converts_the_earlier_example(tmp_path: Any) -> None:
    """Check that the command writes a validated copy and leaves the source unchanged."""
    source = tmp_path / "earlier"
    destination = tmp_path / "converted"
    _write_earlier(source)
    before = {path.name: path.read_bytes() for path in source.iterdir()}

    household_path, market_path = convert_config_folder(source, destination)

    assert {path.name: path.read_bytes() for path in source.iterdir()} == before
    assert household_path == destination / "household.yaml"
    assert market_path == destination / "market.yaml"
    loaded = event_household_from_mapping(
        yaml.safe_load(household_path.read_text(encoding="utf-8")), SCHEMA
    )
    expected = event_household_from_mapping(_example(), SCHEMA)
    expected = replace(
        expected,
        shared_events=tuple(
            replace(event, config=replace(event.config, amount_basis="start_month"))
            if event.type == "new_home"
            else event
            for event in expected.shared_events
        ),
    )
    assert loaded == expected
    assert market_priors_from_mapping(yaml.safe_load(market_path.read_text(encoding="utf-8"))) == (
        MARKET
    )
    current, *_ = resolve_scenarios(event_household_from_mapping(_example(), SCHEMA))
    converted, *_ = resolve_scenarios(loaded)
    run = {"n_paths": 5, "months": 24, "monthly": True}
    assert run_simulation(converted, MARKET, **run) == run_simulation(current, MARKET, **run)


def test_command_refuses_to_overwrite(tmp_path: Any) -> None:
    """Check that conversion never replaces files that already exist."""
    source = tmp_path / "earlier"
    destination = tmp_path / "converted"
    _write_earlier(source)
    convert_config_folder(source, destination)
    marker = destination / "household.yaml"
    before = marker.read_bytes()

    with pytest.raises(ConfigError, match="already exists"):
        convert_config_folder(source, destination)

    assert marker.read_bytes() == before
    assert (source / "household.yaml").read_text(encoding="utf-8") == yaml.safe_dump(
        _earlier(), sort_keys=False
    )


def test_command_refuses_the_repository(tmp_path: Any) -> None:
    """Check that converted files cannot be written inside the repository."""
    source = tmp_path / "earlier"
    _write_earlier(source)
    with pytest.raises(ConfigError, match="inside the repository"):
        convert_config_folder(source, DEFAULT_CONFIG_FOLDER)


def test_command_main_writes_the_converted_folder(tmp_path: Any) -> None:
    """Check that the module command converts a folder."""
    source = tmp_path / "earlier"
    destination = tmp_path / "converted"
    _write_earlier(source)

    main([str(source), str(destination)])

    assert (destination / "household.yaml").is_file()
    assert (destination / "market.yaml").is_file()
    assert CONVERT_COMMAND.endswith("config_migration")


def _dotted_member(raw: dict[str, Any]) -> None:
    """Give the partner a member id that contains a dot."""
    raw["members"][1]["id"] = "part.ner"
    _shared(raw, "partner_job")["config"]["member"] = "part.ner"


@pytest.mark.parametrize(
    ("setup", "match"),
    [
        ("missing", "config folder not found"),
        ("overwrite", "already exists"),
        ("current", "already in the current format"),
        ("dotted", "part.ner"),
        ("rate", "must be supplied"),
        ("yaml", "invalid YAML"),
    ],
)
def test_command_main_prints_errors_without_a_traceback(
    tmp_path: Any, capsys: pytest.CaptureFixture[str], setup: str, match: str
) -> None:
    """Check that a failed command prints the error and exits with status 1."""
    source = tmp_path / "earlier"
    destination = tmp_path / "converted"
    _write_earlier(source)
    if setup == "missing":
        source = tmp_path / "missing"
    elif setup == "overwrite":
        convert_config_folder(source, destination)
    elif setup == "current":
        write_config_set(
            ConfigSet(event_household_from_mapping(_example(), SCHEMA), MARKET), source
        )
    elif setup == "dotted":
        raw = _earlier()
        _dotted_member(raw)
        (source / "household.yaml").write_text(yaml.safe_dump(raw, sort_keys=False), "utf-8")
    elif setup == "rate":
        raw = _earlier()
        raw["shared_events"] = [event for event in raw["shared_events"] if event["type"] != "job"]
        for scenario in raw["scenarios"]:
            scenario["events"] = [event for event in scenario["events"] if event["type"] != "job"]
        (source / "household.yaml").write_text(yaml.safe_dump(raw, sort_keys=False), "utf-8")
    else:
        (source / "household.yaml").write_text("a: [", encoding="utf-8")

    with pytest.raises(SystemExit) as caught:
        main([str(source), str(destination)])

    captured = capsys.readouterr()
    assert caught.value.code == 1
    assert match in captured.err
    assert "Traceback" not in captured.err
    assert "Traceback" not in captured.out
    if setup == "yaml":
        assert str(source / "household.yaml") in captured.err


def test_member_id_with_a_dot_is_refused() -> None:
    """Check that a current job for a dotted member id is refused and named."""
    raw = _earlier()
    raw["members"][1]["id"] = "part.ner"
    _shared(raw, "partner_job")["config"]["member"] = "part.ner"
    changed = copy.deepcopy(_shared(raw, "partner_job"))
    changed["config"]["base_salary_gbp"] = 60000.0
    raw["scenarios"][1]["events"].append(changed)

    with pytest.raises(ConfigError, match="part.ner") as caught:
        migrate_household(raw)

    assert "dot" in str(caught.value)


def test_housing_replaced_by_another_type_stays_out() -> None:
    """Check that a scenario replacement of housing keeps the shared New home out."""
    raw = _earlier()
    event = copy.deepcopy(_shared(raw, "child_1"))
    event["id"] = "home"
    event["config"]["parental_leave"] = []
    raw["scenarios"][1]["events"].append(event)

    migrated = migrate_household(raw)
    first, second, *_ = resolve_scenarios(event_household_from_mapping(migrated, SCHEMA))

    assert "home" in {item.id for item in first.events}
    assert next(item for item in second.events if item.id == "home").type == "child"
    assert second.household.mortgage.remortgage is None
    first.view(120)
    second.view(120)


def test_unused_shared_job_linked_to_one_scenario_converts() -> None:
    """Check that an unused shared job can start from an event that one scenario holds."""
    raw = _earlier()
    job = _shared(raw, "partner_job")
    job["timing"]["start"] = _ref("start", event="cue")
    cue = copy.deepcopy(_shared(raw, "child_1")) | {
        "id": "cue",
        "timing": {"start": 0, "end": None},
    }
    cue["config"]["parental_leave"] = []
    raw["scenarios"][0]["events"].append(cue)
    for scenario in raw["scenarios"]:
        scenario["remove_events"] = ["partner_job"]

    migrated = migrate_household(raw)

    assert "current_job" in migrated["members"][1]
    for scenario in resolve_scenarios(event_household_from_mapping(migrated, SCHEMA)):
        assert _current_job(scenario) is None
        scenario.view(120)
