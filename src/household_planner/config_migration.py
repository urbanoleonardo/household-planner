"""Conversion of household and market configs written in an earlier format.

Usage: `uv run python -m household_planner.config_migration SOURCE DESTINATION`
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, fields, is_dataclass, replace
from pathlib import Path
from typing import Any

import yaml

from household_planner import jurisdictions
from household_planner.config import (
    ConfigError,
    ConfigSet,
    CurrentJob,
    EventHousehold,
    EventScenario,
    EventSchema,
    GrowthSetting,
    Override,
    RemortgageConfig,
    SavingsPot,
    SpendingItem,
    event_household_from_mapping,
    located_error,
    market_priors_from_mapping,
)
from household_planner.config_io import (
    REPOSITORY_ROOT,
    event_household_to_mapping,
    market_priors_to_mapping,
    value_to_plain,
    write_config_set,
)
from household_planner.events import REGISTRY
from household_planner.events.base import (
    EventConfig,
    Month,
    ResolvedEvent,
    Timing,
    TimingReference,
)
from household_planner.events.child import ChildConfig, IncomeCap, ParentalLeave
from household_planner.events.housing import NewHomeConfig
from household_planner.events.job import JobConfig
from household_planner.events.scenario import ResolvedScenario, resolve_scenarios
from household_planner.events.timing import ResolvedEvents, TimingError, resolve_timing

CONVERT_COMMAND = "python -m household_planner.config_migration"
"""The command that converts an earlier config folder to the current format."""

_COUNTRY = "country"
_JOB = "job"
_CHILD = "child"
_GOAL = "spending_goal"
_HOUSING = "housing"
_NEW_HOME = "new_home"
_RATE = "usd_to_gbp"
_FLAT = GrowthSetting("fixed", 0.0)
_TIMING_ERROR = re.compile(
    r"scenario '.*?', event '(?P<event>.*?)', (?P<key>[^:]+): (?P<problem>.*)", re.DOTALL
)


@dataclass(frozen=True)
class _LegacyCountry:
    """Settings of the removed `country` event."""

    jurisdiction: str


@dataclass(frozen=True)
class _LegacyIncomeCap:
    """The income cap of a `job` event in the earlier format."""

    enabled: bool
    cap_gbp: float
    end: Month | None


@dataclass(frozen=True)
class _LegacyChild:
    """Settings of a `child` event in the earlier format."""

    parental_leave: tuple[ParentalLeave, ...]
    childcare_start_age_months: int
    childcare_end_age_months: int
    childcare_early_monthly_gbp: float
    childcare_late_monthly_gbp: float
    childcare_fee_change_age_months: int
    childcare_support_monthly_gbp: float
    after_childcare_monthly_gbp: float
    savings_start_age_months: int
    savings_monthly_gbp: float
    growth: GrowthSetting | None = None


@dataclass(frozen=True)
class _LegacyJob:
    """Settings of a `job` event in the earlier format."""

    member: str
    base_salary_gbp: float
    salary_growth_mean: float
    salary_growth_std: float
    bonus_target_pct: float
    bonus_std: float
    bonus_max_pct: float
    bonus_month_of_year: int
    employee_pension_pct: float
    employer_pension_pct: float
    salary_sacrifice: bool
    paid_parental_leave_weeks: int
    rsu_total_usd: float
    rsu_vest_years: int
    rsu_cliff_months: int
    usd_to_gbp: float
    income_cap: _LegacyIncomeCap
    pay_rules: str
    bonus_net_share: float
    growth: GrowthSetting | None = None
    bonus_variation: bool | None = None
    rsu_index: str | None = None
    rsu_company_std: float | None = None


@dataclass(frozen=True)
class _LegacySpendingGoal:
    """Settings of a `spending_goal` event in the earlier format."""

    kind: str
    monthly_gbp: float
    target_gbp: float
    growth: GrowthSetting | None = None


@dataclass(frozen=True)
class _LegacyRemortgage:
    """Remortgage settings of a `housing` event in the earlier format."""

    offset_months: int
    ltv_pot_monthly_gbp: float
    target_ltv: float
    interval_months: int
    ltv_mode: str
    lump_trigger_gbp: float


@dataclass(frozen=True)
class _LegacyHousingGoal:
    """House-budget settings of a `housing` event in the earlier format."""

    contingency_gbp: float
    max_monthly_mortgage_gbp: float
    mortgage_term_months: int
    move_fees_gbp: float
    report_offsets_months: tuple[int, ...]
    price_gbp: float | None = None


@dataclass(frozen=True)
class _LegacyHousing:
    """Settings of a `housing` event in the earlier format."""

    remortgage: _LegacyRemortgage
    goal: _LegacyHousingGoal


def migrate_household(raw: object, where: str = "household") -> dict[str, Any]:
    """Convert an earlier household mapping to the current format.

    Each scenario's single `country` event becomes the household's `country`, with an override
    for any scenario that uses a different one. Months that referred to that event become the
    months they resolved to. Jobs drop their own `usd_to_gbp`, which `migrate_market` moves to
    the market assumptions. Shared jobs that start at month 0 become their members' current
    jobs, and scenario changes to them become overrides. Each job's income cap moves to the
    child its end refers to, or else to the scenario's earliest child. Shared spending goals
    become spending items and savings pots. A housing event's remortgage moves onto the current
    home, and its budget becomes a New home.

    Args:
        raw: The mapping of an earlier household file. It is left unchanged.
        where: Name of the input used in error messages.

    Returns:
        A new mapping in the current format.

    Raises:
        ConfigError: If the input is invalid or cannot be represented in the current format.
    """
    config = _load_legacy(raw, where)
    for scenario in config.scenarios:
        for i, override in enumerate(scenario.overrides):
            if override.key.split(".")[0] == _COUNTRY:
                raise located_error(
                    where,
                    f"overrides[{i}].key",
                    "does not name a scalar household value.",
                    scenario.name,
                )
    moved = _move_housing(_move_country(config, where), where)
    _job_rate(config, where)
    capped = _move_income_caps(moved, where)
    moved_goals = _move_spending_goals(_move_current_jobs(_convert_jobs(capped), where), where)
    migrated = event_household_to_mapping(moved_goals)
    current = EventSchema(EventConfig, Timing, REGISTRY.config_types())
    resolve_scenarios(event_household_from_mapping(migrated, current, where), where)
    return migrated


def migrate_market(
    raw: object,
    household: object,
    usd_to_gbp: float | None = None,
    where: str = "market",
    household_where: str = "household",
) -> dict[str, Any]:
    """Convert an earlier market mapping to the current format.

    The market assumptions gain the `usd_to_gbp` that the earlier household's jobs shared.

    Args:
        raw: The mapping of an earlier market file. It is left unchanged.
        household: The mapping of the earlier household file used with it. It is left unchanged.
        usd_to_gbp: Pounds per US dollar, needed when the household has no jobs.
        where: Name of the market input used in error messages.
        household_where: Name of the household input used in error messages.

    Returns:
        A new mapping in the current format.

    Raises:
        ConfigError: If an input is invalid, jobs use different rates, or no rate is known.
    """
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: expected a mapping of config keys.")
    if _RATE in raw:
        raise located_error(where, _RATE, "is already in the current format.")
    rate = _job_rate(_load_legacy(household, household_where), household_where)
    if rate is None:
        if usd_to_gbp is None:
            raise located_error(where, _RATE, "must be supplied when the household has no jobs.")
        rate = usd_to_gbp
    elif usd_to_gbp is not None and usd_to_gbp != rate:
        raise located_error(where, _RATE, f"differs from the {rate} that the jobs use.")
    return market_priors_to_mapping(market_priors_from_mapping(raw | {_RATE: rate}, where))


def _load_legacy(raw: object, where: str) -> EventHousehold:
    """Load an earlier household mapping with the earlier event settings."""
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: expected a mapping of config keys.")
    if _COUNTRY in raw:
        raise located_error(where, _COUNTRY, "is already in the current format.")
    configs = dict(REGISTRY.config_types()) | {
        _COUNTRY: _LegacyCountry,
        _JOB: _LegacyJob,
        _CHILD: _LegacyChild,
        _GOAL: _LegacySpendingGoal,
        _HOUSING: _LegacyHousing,
    }
    legacy = EventSchema(EventConfig, Timing, configs)
    placeholder = next(iter(jurisdictions.JURISDICTIONS))
    members = raw.get("members")
    for i, member in enumerate(members if isinstance(members, list) else ()):
        if isinstance(member, dict) and "current_job" in member:
            raise located_error(where, f"members[{i}].current_job", "unknown key.")
    spending = raw.get("spending")
    if isinstance(spending, dict) and "items" in spending:
        raise located_error(where, "spending.items", "unknown key.")
    if "savings_pots" in raw:
        raise located_error(where, "savings_pots", "unknown key.")
    mortgage = raw.get("mortgage")
    if isinstance(mortgage, dict) and "remortgage" in mortgage:
        raise located_error(where, "mortgage.remortgage", "unknown key.")
    filled = raw | {_COUNTRY: placeholder, "savings_pots": []}
    if isinstance(spending, dict):
        filled["spending"] = spending | {"items": []}
    return event_household_from_mapping(filled, legacy, where)


def _job_rate(config: EventHousehold, where: str) -> float | None:
    """Return the exchange rate every earlier job uses, or `None` without jobs."""
    key = f"config.{_RATE}"
    scenarios = resolve_scenarios(config, where)
    found: list[tuple[str | None, str, float]] = []
    for event in config.shared_events:
        if event.type == _JOB:
            user = next((s.name for s in scenarios if any(e is event for e in s.events)), None)
            found.append((user, event.id, event.config.usd_to_gbp))
    for scenario in config.scenarios:
        found += [
            (scenario.name, event.id, event.config.usd_to_gbp)
            for event in scenario.events
            if event.type == _JOB
        ]
    if not found:
        return None
    first_scenario, first_id, rate = found[0]
    for scenario, event_id, value in found:
        if value <= 0:
            raise located_error(where, key, "must be above 0.", scenario, event_id)
        if value != rate:
            other = f"event '{first_id}'"
            if first_scenario is not None:
                other = f"scenario '{first_scenario}', {other}"
            problem = f"is {value}, but {other} uses {rate}; jobs must share one rate."
            raise located_error(where, key, problem, scenario, event_id)
    return rate


def _child(event: EventConfig[Any], caps: tuple[IncomeCap, ...] = ()) -> EventConfig[Any]:
    """Return a child event with the current settings and the given income caps."""
    if event.type != _CHILD:
        return event
    values = {f.name: getattr(event.config, f.name) for f in fields(_LegacyChild)}
    return replace(event, config=ChildConfig(**values, income_caps=caps))


def _move_income_caps(config: EventHousehold, where: str) -> EventHousehold:
    """Move each job's income cap onto a child of the same scenario."""
    resolved = resolve_scenarios(config, where)
    rewritten = [_scenario_caps(scenario, where) for scenario in resolved]
    shared = [_child(event) for event in config.shared_events]
    scenarios = [
        replace(scenario, events=tuple(events[e.id] for e in scenario.events))
        for scenario, events in zip(config.scenarios, rewritten, strict=True)
    ]
    shared_events, scenarios = _settle_shared(
        config, shared, scenarios, rewritten, resolved, where, lambda event: False
    )
    return replace(config, shared_events=shared_events, scenarios=tuple(scenarios))


def _scenario_caps(scenario: ResolvedScenario, where: str) -> dict[str, EventConfig[Any]]:
    """Return a scenario's events with its income caps held by its children."""
    name = scenario.name
    timing = _timing(scenario.events, scenario.simulation_months, name, where)
    done = {event.id: event for event in timing.events}
    children = sorted(
        (event for event in timing.events if event.type == _CHILD), key=lambda e: e.timing.start
    )
    caps: dict[str, list[IncomeCap]] = {child.id: [] for child in children}
    for event in scenario.events:
        if event.type != _JOB or not event.config.income_cap.enabled:
            continue
        cap = event.config.income_cap
        if event.config.pay_rules == "flat_salary":
            raise located_error(
                where, "config.income_cap.enabled", "must be false for flat_salary.", name, event.id
            )
        if not children:
            raise located_error(
                where, "config.income_cap", "needs a child event to hold it.", name, event.id
            )
        job = done[event.id].timing
        end, end_month = event.timing.end, job.end
        if cap.end is not None:
            try:
                cap_end = timing.resolve_month(cap.end, event.id, "config.income_cap.end")
            except TimingError as error:
                raise _located(error, where, name) from error
            if end_month is None or cap_end <= end_month:
                end, end_month = cap.end, cap_end
        if end_month is not None and end_month <= job.start:
            continue
        target = cap.end.event if isinstance(cap.end, TimingReference) else None
        child_id = target if target in caps else children[0].id
        caps[child_id].append(IncomeCap(event.config.member, cap.cap_gbp, event.timing.start, end))
    return {event.id: _child(event, tuple(caps.get(event.id, ()))) for event in scenario.events}


def _convert_jobs(config: EventHousehold) -> EventHousehold:
    """Return a household whose jobs use the current settings."""

    def convert(events: tuple[EventConfig[Any], ...]) -> tuple[EventConfig[Any], ...]:
        return tuple(
            replace(
                event,
                config=JobConfig(
                    **{
                        f.name: getattr(event.config, f.name)
                        for f in fields(JobConfig)
                        if hasattr(event.config, f.name)
                    }
                ),
            )
            if event.type == _JOB
            else event
            for event in events
        )

    return replace(
        config,
        shared_events=convert(config.shared_events),
        scenarios=tuple(replace(s, events=convert(s.events)) for s in config.scenarios),
    )


def _timing(
    events: tuple[EventConfig[Any], ...], horizon: int, name: str, where: str
) -> ResolvedEvents:
    """Resolve the timing of earlier events and locate any error."""
    try:
        return _resolve(events, horizon, name)
    except TimingError as error:
        located = _located(error, where, name)
        if located is error:
            raise
        raise located from error


def _move_current_jobs(config: EventHousehold, where: str) -> EventHousehold:
    """Move shared jobs that start at month 0 into their members' current jobs."""
    horizon = config.simulation_months
    resolved = resolve_scenarios(config, where)
    timings = [_timing(s.events, horizon, s.name, where) for s in resolved]
    for scenario, timing in zip(resolved, timings, strict=True):
        _check_job_overlaps(timing, where, scenario.name)

    moved = _starting_jobs(config, resolved, timings, where)
    if not moved:
        return config
    ids = {event.id for event in moved}

    rewritten: list[dict[str, EventConfig[Any]]] = []
    for scenario, timing in zip(resolved, timings, strict=True):
        gone = [event.id for event in scenario.events if event.id in ids]
        events = {}
        for event in scenario.events:
            for job_id in gone:
                event = _fixed(event, timing, job_id, where, scenario.name)
            events[event.id] = event
        rewritten.append(events)

    def is_moved(event: EventConfig[Any]) -> bool:
        return event.id in ids

    bases: dict[str, CurrentJob] = {}
    for event in moved:
        users = [
            i
            for i, scenario in enumerate(config.scenarios)
            if event.id in rewritten[i] and event.id not in {e.id for e in scenario.events}
        ]
        if users:
            base = rewritten[users[0]][event.id]
        else:
            base = _unused_shared(config, event, resolved, where, is_moved)
        bases[event.id] = CurrentJob(base.config, base.timing.end)

    by_member = {event.config.member: bases[event.id] for event in moved}
    members = tuple(
        replace(member, current_job=by_member.get(member.id)) for member in config.household.members
    )
    scenarios = []
    for scenario, events, timing in zip(config.scenarios, rewritten, timings, strict=True):
        starts = {done.id: done.timing.start for done in timing.events}
        own = [events[event.id] for event in scenario.events]
        overrides = list(scenario.overrides)
        for job in moved:
            if "." in job.config.member:
                raise located_error(
                    where,
                    "members",
                    f"member id '{job.config.member}' cannot contain a dot.",
                    scenario.name,
                    job.id,
                )
            key = f"members.{job.config.member}.current_job"
            version = events.get(job.id)
            if version is None:
                overrides.append(Override(key, None))
            elif (
                version.type == _JOB
                and version.config.member == job.config.member
                and starts[job.id] == 0
            ):
                own = [event for event in own if event.id != job.id]
                changed = CurrentJob(version.config, version.timing.end)
                overrides += _differences(bases[job.id], changed, key)
            else:
                overrides.append(Override(key, None))
        scenarios.append(
            replace(
                scenario,
                events=tuple(own),
                remove_events=tuple(i for i in scenario.remove_events if i not in ids),
                overrides=tuple(overrides),
            )
        )
    shared = [event for event in config.shared_events if event.id not in ids]
    shared_events, scenarios = _settle_shared(
        config, shared, scenarios, rewritten, resolved, where, is_moved
    )
    return replace(
        config,
        household=replace(config.household, members=members),
        shared_events=shared_events,
        scenarios=tuple(scenarios),
    )


def _restored_starts(
    event: EventConfig[Any], resolved: tuple[ResolvedScenario, ...], horizon: int
) -> dict[str, int]:
    """Return the start of an unused shared job in each scenario where it can be restored."""
    starts = {}
    for scenario in resolved:
        events = (*(e for e in scenario.events if e.id != event.id), event)
        try:
            timing = _resolve(events, horizon, scenario.name)
        except TimingError:
            continue
        starts[scenario.name] = timing.events[-1].timing.start
    return starts


def _starting_jobs(
    config: EventHousehold,
    resolved: tuple[ResolvedScenario, ...],
    timings: list[ResolvedEvents],
    where: str,
) -> list[EventConfig[Any]]:
    """Return the shared jobs that start at month 0."""
    members = {member.id for member in config.household.members}
    found: dict[str, EventConfig[Any]] = {}
    for event in config.shared_events:
        if event.type != _JOB:
            continue
        starts = {
            scenario.name: done.timing.start
            for scenario, timing in zip(config.scenarios, timings, strict=True)
            for done in timing.events
            if done.id == event.id and event.id not in {e.id for e in scenario.events}
        }
        if not starts:
            start = event.timing.start
            if isinstance(start, TimingReference):
                starts = _restored_starts(event, resolved, config.simulation_months)
            else:
                starts = {"shared_events": start}
        if 0 not in starts.values():
            continue
        name = next(iter(starts))
        if any(start != 0 for start in starts.values()):
            other = next(n for n, start in starts.items() if start != 0)
            raise located_error(
                where, "timing.start", "starts at month 0 in only some scenarios.", other, event.id
            )
        member = event.config.member
        if member not in members:
            raise located_error(
                where, "config.member", f"unknown member '{member}'.", name, event.id
            )
        if member in found:
            raise located_error(
                where,
                "config.member",
                f"event '{found[member].id}' is already this member's current job.",
                name,
                event.id,
            )
        found[member] = event
    return list(found.values())


def _check_job_overlaps(timing: ResolvedEvents, where: str, scenario: str) -> None:
    """Refuse earlier jobs of one member that overlap."""
    jobs = sorted(
        (event for event in timing.events if event.type == _JOB), key=lambda e: e.timing.start
    )
    last: dict[str, ResolvedEvent[Any]] = {}
    for job in jobs:
        before = last.get(job.config.member)
        if before is not None and (
            before.timing.end is None or before.timing.end > job.timing.start
        ):
            raise located_error(where, "timing", f"overlaps event '{before.id}'.", scenario, job.id)
        last[job.config.member] = job


def _fixed(
    event: EventConfig[Any], timing: ResolvedEvents, removed: str, where: str, scenario: str
) -> EventConfig[Any]:
    """Return an event with its references to a removed event fixed."""
    try:
        return _fix_references(event, _fixer(timing, removed, event.id))
    except TimingError as error:
        located = _located(error, where, scenario)
        if located is error:
            raise
        raise located from error


def _differences(base: CurrentJob, changed: CurrentJob, key: str) -> list[Override]:
    """Return the overrides that turn one current job into another."""
    found = _field_differences(base.config, changed.config, key)
    if base.end != changed.end:
        found.append(Override(f"{key}.end", value_to_plain(changed.end)))
    return found


def _field_differences(base: Any, changed: Any, key: str) -> list[Override]:
    """Return overrides for the fields that differ between two config sections."""
    found: list[Override] = []
    for f in fields(base):
        old, new = getattr(base, f.name), getattr(changed, f.name)
        if old == new:
            continue
        path = f"{key}.{f.name}"
        if is_dataclass(old) and type(old) is type(new) and not isinstance(old, TimingReference):
            found += _field_differences(old, new, path)
        else:
            found.append(Override(path, value_to_plain(new)))
    return found


def _is_goal(event: EventConfig[Any]) -> bool:
    """Return whether an earlier event is a `spending_goal` event."""
    return event.type == _GOAL


def _move_spending_goals(config: EventHousehold, where: str) -> EventHousehold:
    """Move shared spending goals into spending items and savings pots."""
    resolved = resolve_scenarios(config, where)
    shared_goals = [event for event in config.shared_events if event.type == _GOAL]
    shared_ids = {event.id for event in shared_goals}
    rewritten: list[dict[str, EventConfig[Any]]] = []
    versions: list[dict[str, EventConfig[Any]]] = []
    for scenario in resolved:
        timing = _timing(scenario.events, scenario.simulation_months, scenario.name, where)
        kept = {}
        goals = {}
        for event in scenario.events:
            if event.type != _GOAL:
                fixed = event
                for goal_id in (e.id for e in scenario.events if e.type == _GOAL):
                    fixed = _fixed(fixed, timing, goal_id, where, scenario.name)
                kept[event.id] = fixed
                continue
            if event.id not in shared_ids:
                raise located_error(
                    where,
                    "type",
                    "exists only in this scenario.",
                    scenario.name,
                    event.id,
                )
            done = next(item for item in timing.events if item.id == event.id)
            _check_legacy_goal(event, done.timing.start, where, scenario.name)
            goals[event.id] = replace(event, timing=Timing(done.timing.start, done.timing.end))
        rewritten.append(kept)
        versions.append(goals)

    bases: dict[str, EventConfig[Any]] = {}
    for event in shared_goals:
        users = [i for i, goals in enumerate(versions) if event.id in goals]
        if users:
            bases[event.id] = versions[users[0]][event.id]
        else:
            timing = _timing(
                (*config.shared_events,), config.simulation_months, "shared_events", where
            )
            done = next(item for item in timing.events if item.id == event.id)
            _check_legacy_goal(event, done.timing.start, where, "shared_events")
            bases[event.id] = replace(event, timing=Timing(done.timing.start, done.timing.end))

    items = tuple(
        _item(bases[event.id]) for event in shared_goals if bases[event.id].config.kind == "outflow"
    )
    pots = tuple(
        _pot(bases[event.id]) for event in shared_goals if bases[event.id].config.kind == "reserve"
    )
    scenarios = []
    for scenario, events, goals in zip(config.scenarios, rewritten, versions, strict=True):
        own = [events[event.id] for event in scenario.events if event.id in events]
        overrides = list(scenario.overrides)
        for goal in shared_goals:
            base = bases[goal.id]
            version = goals.get(goal.id)
            key = (
                f"spending.items.{goal.id}"
                if base.config.kind == "outflow"
                else f"savings_pots.{goal.id}"
            )
            if version is None:
                overrides.append(Override(key, None))
            elif version.config.kind != base.config.kind:
                raise located_error(
                    where, "config.kind", "changes kind in this scenario.", scenario.name, goal.id
                )
            else:
                overrides += _goal_differences(base, version, key)
        scenarios.append(
            replace(
                scenario,
                events=tuple(own),
                remove_events=tuple(i for i in scenario.remove_events if i not in shared_ids),
                overrides=tuple(overrides),
            )
        )
    shared = [event for event in config.shared_events if event.type != _GOAL]
    shared_events, scenarios = _settle_shared(
        config, shared, scenarios, rewritten, resolved, where, _is_goal
    )
    household = replace(
        config.household,
        spending=replace(config.household.spending, items=items),
        savings_pots=pots,
    )
    return replace(
        config, household=household, shared_events=shared_events, scenarios=tuple(scenarios)
    )


def _check_legacy_goal(event: EventConfig[Any], start: int, where: str, scenario: str) -> None:
    """Refuse an earlier spending goal the current format cannot represent."""
    if event.config.kind not in ("outflow", "reserve"):
        raise located_error(where, "config.kind", "must be outflow or reserve.", scenario, event.id)
    if event.config.kind == "outflow" and start != 0:
        raise located_error(where, "timing.start", "must be month 0.", scenario, event.id)
    if event.config.kind == "outflow" and event.config.target_gbp != 0.0:
        raise located_error(
            where, "config.target_gbp", "must be 0 for an outflow.", scenario, event.id
        )


def _month(value: object) -> int | None:
    """Return a resolved month, or `None` when the goal has no end."""
    if value is None or isinstance(value, int):
        return value
    raise TypeError(f"Expected a resolved month, got {type(value).__name__}.")


def _item(event: EventConfig[Any]) -> SpendingItem:
    """Return the spending item for an earlier outflow goal."""
    growth = event.config.growth if event.config.growth is not None else _FLAT
    return SpendingItem(
        event.id, event.name, event.config.monthly_gbp, growth, _month(event.timing.end)
    )


def _pot(event: EventConfig[Any]) -> SavingsPot:
    """Return the savings pot for an earlier reserve goal."""
    start = _month(event.timing.start)
    return SavingsPot(
        event.id,
        event.name,
        event.config.monthly_gbp,
        event.config.target_gbp,
        None if start == 0 else start,
        _month(event.timing.end),
        event.config.growth,
    )


def _goal_differences(
    base: EventConfig[Any], changed: EventConfig[Any], key: str
) -> list[Override]:
    """Return the overrides that turn one converted goal into another."""
    if base.config.kind == "outflow":
        old, new = _item(base), _item(changed)
    else:
        old, new = _pot(base), _pot(changed)
    found = _field_differences(old, new, key)
    return [override for override in found if not override.key.endswith(".id")]


def _is_housing(event: EventConfig[Any]) -> bool:
    """Return whether an earlier event is a `housing` event."""
    return event.type == _HOUSING


def _move_housing(config: EventHousehold, where: str) -> EventHousehold:
    """Move housing remortgaging onto the current home and budgets onto New home."""
    resolved = resolve_scenarios(config, where)
    shared_homes = [event for event in config.shared_events if event.type == _HOUSING]
    if len(shared_homes) > 1:
        raise located_error(
            where, "type", "only one housing event is allowed.", "shared_events", shared_homes[1].id
        )
    rewritten: list[dict[str, EventConfig[Any]]] = []
    remortgages: list[RemortgageConfig | None] = []
    homes: list[EventConfig[Any] | None] = []
    for scenario in resolved:
        timing = _timing(scenario.events, scenario.simulation_months, scenario.name, where)
        found = [event for event in scenario.events if event.type == _HOUSING]
        if len(found) > 1:
            raise located_error(
                where, "type", "only one housing event is allowed.", scenario.name, found[1].id
            )
        converted_home = None
        remortgage = None
        if found:
            event = found[0]
            done = next(item for item in timing.events if item.id == event.id)
            _check_legacy_housing(event, done.timing.start, done.timing.end, where, scenario.name)
            remortgage = _converted_remortgage(event, done.timing.start)
            converted_home = _new_home(event, done.timing.start)
        kept = {}
        for event in scenario.events:
            if event.type == _HOUSING:
                continue
            fixed = event
            for home in found:
                fixed = _fixed(fixed, timing, home.id, where, scenario.name)
            kept[event.id] = fixed
        if converted_home is not None:
            kept[converted_home.id] = converted_home
        rewritten.append(kept)
        remortgages.append(remortgage)
        homes.append(converted_home)

    shared_remortgage = None
    shared_new = None
    if shared_homes:
        users = [
            i for i, home in enumerate(homes) if home is not None and home.id == shared_homes[0].id
        ]
        if users:
            shared_remortgage = remortgages[users[0]]
            shared_new = homes[users[0]]
        else:
            timing = _timing(
                (*config.shared_events,), config.simulation_months, "shared_events", where
            )
            event = shared_homes[0]
            done = next(item for item in timing.events if item.id == event.id)
            _check_legacy_housing(event, done.timing.start, done.timing.end, where, "shared_events")
            shared_remortgage = _converted_remortgage(event, done.timing.start)
            shared_new = _new_home(event, done.timing.start)

    scenarios = []
    for scenario, events, remortgage, home in zip(
        config.scenarios, rewritten, remortgages, homes, strict=True
    ):
        own = []
        for event in scenario.events:
            converted = events[event.id]
            if shared_new is not None and converted.id == shared_new.id and converted == shared_new:
                continue
            own.append(converted)
        if (
            home is not None
            and home.id not in {event.id for event in own}
            and (shared_new is None or home != shared_new)
        ):
            own.append(home)
        overrides = list(scenario.overrides)
        if remortgage != shared_remortgage:
            if remortgage is None:
                overrides.append(Override("mortgage.remortgage", None))
            elif shared_remortgage is None:
                overrides.append(Override("mortgage.remortgage", value_to_plain(remortgage)))
            else:
                overrides += _field_differences(
                    shared_remortgage, remortgage, "mortgage.remortgage"
                )
        remove = tuple(i for i in scenario.remove_events if i not in {e.id for e in shared_homes})
        if (
            shared_new is not None
            and home is None
            and shared_new.id not in {event.id for event in own}
        ):
            remove = (*remove, shared_new.id)
        scenarios.append(
            replace(scenario, events=tuple(own), remove_events=remove, overrides=tuple(overrides))
        )

    shared = [event for event in config.shared_events if event.type != _HOUSING]
    if shared_new is not None:
        shared.append(shared_new)
        shared_events, scenarios = _settle_shared(
            config, shared, scenarios, rewritten, resolved, where, _is_housing
        )
    else:
        shared_events = tuple(shared)
    mortgage = config.household.mortgage
    if mortgage is None:
        raise located_error(where, "mortgage", "missing required key.")
    household = replace(config.household, mortgage=replace(mortgage, remortgage=shared_remortgage))
    return replace(
        config, household=household, shared_events=shared_events, scenarios=tuple(scenarios)
    )


def _check_legacy_housing(
    event: EventConfig[Any], start: int, end: int | None, where: str, scenario: str
) -> None:
    """Refuse an earlier housing event the current format cannot represent."""
    if start != 0:
        raise located_error(where, "timing.start", "must be month 0.", scenario, event.id)
    if end is not None:
        raise located_error(where, "timing.end", "must be null.", scenario, event.id)
    offsets = event.config.goal.report_offsets_months
    if len(offsets) != 3:
        raise located_error(
            where,
            "config.goal.report_offsets_months",
            "must have three months.",
            scenario,
            event.id,
        )
    months = tuple(start + offset for offset in offsets)
    if any(month < start for month in months) or len(set(months)) != 3:
        raise located_error(
            where,
            "config.goal.report_offsets_months",
            "must be three different months in the event.",
            scenario,
            event.id,
        )
    if months != tuple(sorted(months)):
        raise located_error(
            where,
            "config.goal.report_offsets_months",
            "must be in date order.",
            scenario,
            event.id,
        )


def _converted_remortgage(event: EventConfig[Any], start: int) -> RemortgageConfig:
    """Return the current home's remortgage settings for an earlier housing event."""
    remortgage = event.config.remortgage
    return RemortgageConfig(
        start + remortgage.offset_months,
        remortgage.ltv_pot_monthly_gbp,
        remortgage.target_ltv,
        remortgage.interval_months,
        remortgage.ltv_mode,
        remortgage.lump_trigger_gbp,
    )


def _new_home(event: EventConfig[Any], start: int) -> EventConfig[Any]:
    """Return the New home event for an earlier housing event."""
    goal = event.config.goal
    if goal.price_gbp is None:
        raise located_error(
            "household",
            "config.goal.price_gbp",
            "missing required key.",
            None,
            event.id,
        )
    months = tuple(start + offset for offset in goal.report_offsets_months)
    return EventConfig(
        event.id,
        _NEW_HOME,
        event.name,
        Timing(months[-1], None),
        NewHomeConfig(
            price_gbp=goal.price_gbp,
            contingency_gbp=goal.contingency_gbp,
            max_monthly_mortgage_gbp=goal.max_monthly_mortgage_gbp,
            mortgage_term_months=goal.mortgage_term_months,
            move_fees_gbp=goal.move_fees_gbp,
            earlier_checks=months[:-1],
            amount_basis="start_month",
        ),
    )


def _move_country(config: EventHousehold, where: str) -> EventHousehold:
    """Replace the `country` events with the household's country."""
    countries: list[str] = []
    rewritten: list[dict[str, EventConfig[Any]]] = []
    resolved = resolve_scenarios(config, where)
    for scenario in resolved:
        country, events = _scenario_without_country(scenario, where)
        countries.append(country)
        rewritten.append({event.id: event for event in events})

    shared_ids = {event.id for event in config.shared_events if event.type == _COUNTRY}
    shared = [event for event in config.shared_events if event.type != _COUNTRY]
    kept_ids = {event.id for event in shared}
    scenarios = []
    for scenario, country, events in zip(config.scenarios, countries, rewritten, strict=True):
        own = [events[event.id] for event in scenario.events if event.type != _COUNTRY]
        overrides = scenario.overrides
        if country != countries[0]:
            overrides += (Override(_COUNTRY, country),)
        removed = [i for i in scenario.remove_events if i not in shared_ids]
        # A country event that replaced another shared event still leaves that event out.
        removed += [e.id for e in scenario.events if e.type == _COUNTRY and e.id in kept_ids]
        scenarios.append(
            replace(
                scenario,
                events=tuple(own),
                remove_events=tuple(removed),
                overrides=overrides,
            )
        )
    shared_events, scenarios = _settle_shared(config, shared, scenarios, rewritten, resolved, where)
    return replace(
        config,
        household=replace(config.household, country=countries[0]),
        shared_events=shared_events,
        scenarios=tuple(scenarios),
    )


def _is_country(event: EventConfig[Any]) -> bool:
    """Return whether an earlier event is a `country` event."""
    return event.type == _COUNTRY


def _settle_shared(
    config: EventHousehold,
    shared: list[EventConfig[Any]],
    scenarios: list[EventScenario],
    rewritten: list[dict[str, EventConfig[Any]]],
    resolved: tuple[ResolvedScenario, ...],
    where: str,
    is_removed: Callable[[EventConfig[Any]], bool] = _is_country,
) -> tuple[tuple[EventConfig[Any], ...], list[EventScenario]]:
    """Store each shared event's rewritten timing, copying it into scenarios that differ."""
    settled = []
    scenarios = list(scenarios)
    for event in shared:
        users = [
            i
            for i, scenario in enumerate(scenarios)
            if event.id in rewritten[i] and event.id not in {e.id for e in scenario.events}
        ]
        if users:
            kept = rewritten[users[0]][event.id]
        else:
            kept = _unused_shared(config, event, resolved, where, is_removed)
        settled.append(kept)
        for i in users:
            version = rewritten[i][event.id]
            if version != kept:
                scenarios[i] = replace(scenarios[i], events=(*scenarios[i].events, version))
    return tuple(settled), scenarios


def _unused_shared(
    config: EventHousehold,
    event: EventConfig[Any],
    resolved: tuple[ResolvedScenario, ...],
    where: str,
    is_removed: Callable[[EventConfig[Any]], bool] = _is_country,
) -> EventConfig[Any]:
    """Rewrite a shared event that no scenario inherits, so restoring it still works."""
    targets: set[str] = set()

    def collect(reference: TimingReference, key: str) -> TimingReference:
        targets.add(reference.event)
        return reference

    _fix_references(event, collect)
    contexts = [("shared_events", config.shared_events)]
    contexts += [(s.name, (*(e for e in s.events if e.id != event.id), event)) for s in resolved]
    failure: ConfigError | None = None
    for name, events in contexts:
        removed = [e.id for e in events if is_removed(e) and e.id in targets]
        if not removed:
            continue
        try:
            timing = _resolve(events, config.simulation_months, name)
            fixed = event
            for country_id in removed:
                fixed = _fix_references(fixed, _fixer(timing, country_id, event.id))
        except TimingError as error:
            failure = failure or _located(error, where, name)
            continue
        event = fixed
        targets.difference_update(removed)
    leftover = {e.id for _, events in contexts for e in events if is_removed(e) and e.id in targets}
    if leftover and failure is not None:
        raise failure
    return event


def _resolve(events: tuple[EventConfig[Any], ...], horizon: int, name: str) -> ResolvedEvents:
    """Resolve the timing of earlier events."""
    return resolve_timing(
        events,
        horizon,
        name,
        lambda e: (
            {}
            if e.type in (_COUNTRY, _GOAL)
            else (
                {"remortgage": e.config.remortgage.offset_months}
                if e.type == _HOUSING
                else REGISTRY.get(e.type).milestones(e)
            )
        ),
    )


def _located(error: TimingError, where: str, name: str) -> ConfigError:
    """Turn a timing error into a located config error."""
    match = _TIMING_ERROR.match(str(error))
    if match is None:
        return error
    return located_error(where, match["key"], match["problem"], name, match["event"])


def _scenario_without_country(
    scenario: ResolvedScenario, where: str
) -> tuple[str, tuple[EventConfig[Any], ...]]:
    """Return a scenario's country and its other events with timing kept."""
    name = scenario.name
    countries = [event for event in scenario.events if event.type == _COUNTRY]
    if not countries:
        raise located_error(where, "type", "no country event to convert.", name, _COUNTRY)
    if len(countries) > 1:
        ids = ", ".join(f"'{event.id}'" for event in countries)
        raise located_error(
            where,
            "type",
            f"cannot convert more than one country event ({ids}).",
            name,
            countries[1].id,
        )
    (event,) = countries
    key = event.config.jurisdiction
    if key not in jurisdictions.JURISDICTIONS:
        known = ", ".join(jurisdictions.JURISDICTIONS)
        raise located_error(
            where,
            "config.jurisdiction",
            f"unknown jurisdiction '{key}'; use {known}.",
            name,
            event.id,
        )

    horizon = scenario.simulation_months
    try:
        timing = _resolve(scenario.events, horizon, name)
        resolved = next(done for done in timing.events if done.id == event.id)
        _check_coverage(resolved, horizon, where, name)
        kept = tuple(
            _fix_references(other, _fixer(timing, event.id, other.id))
            for other in scenario.events
            if other.type != _COUNTRY
        )
    except TimingError as error:
        located = _located(error, where, name)
        if located is error:
            raise
        raise located from error
    return key, kept


def _check_coverage(event: ResolvedEvent[Any], horizon: int, where: str, scenario: str) -> None:
    """Refuse a country event that does not cover the whole simulation."""
    problem = "country event must cover the whole simulation."
    if event.timing.start != 0:
        raise located_error(where, "timing.start", problem, scenario, event.id)
    if event.timing.end is not None and event.timing.end < horizon:
        raise located_error(where, "timing.end", problem, scenario, event.id)


def _fixer(
    timing: ResolvedEvents, removed: str, event_id: str
) -> Callable[[TimingReference, str], int | TimingReference]:
    """Return a function that turns references to a removed event into months."""

    def fix(reference: TimingReference, key: str) -> int | TimingReference:
        if reference.event != removed:
            return reference
        return timing.resolve_month(reference, event_id, key)

    return fix


def _fix_references(
    value: Any, fix: Callable[[TimingReference, str], int | TimingReference], key: str = ""
) -> Any:
    """Return a copy of a config value with each timing reference passed through `fix`."""
    if isinstance(value, TimingReference):
        return fix(value, key)
    if is_dataclass(value) and not isinstance(value, type):
        prefix = f"{key}." if key else ""
        changes = {
            f.name: _fix_references(getattr(value, f.name), fix, f"{prefix}{f.name}")
            for f in fields(value)
        }
        return replace(value, **changes)
    if isinstance(value, tuple):
        return tuple(_fix_references(item, fix, f"{key}[{i}]") for i, item in enumerate(value))
    return value


def _folder_file(folder: Path, kind: str) -> Path:
    """Return the `<kind>.yaml` or `example_<kind>.yaml` file in a folder."""
    candidates = [folder / f"{kind}.yaml", folder / f"example_{kind}.yaml"]
    found = [path for path in candidates if path.exists()]
    if len(found) > 1:
        raise ConfigError(f"{folder}: keep only one of {kind}.yaml and example_{kind}.yaml.")
    if not found:
        raise ConfigError(f"{folder}: no {kind}.yaml or example_{kind}.yaml file.")
    return found[0]


def _read_mapping(path: Path) -> dict[Any, Any]:
    """Read a YAML file whose top level is a mapping."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise ConfigError(f"{path}: {error.strerror or error}.") from error
    except UnicodeDecodeError as error:
        raise ConfigError(f"{path}: expected UTF-8 text.") from error
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise ConfigError(f"{path}: invalid YAML.") from error
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: expected a mapping of config keys.")
    return raw


def is_earlier_folder(folder: str | Path) -> bool:
    """Return whether a config folder holds household or market files in the earlier format."""
    folder = Path(folder).expanduser()
    try:
        household = _read_mapping(_folder_file(folder, "household"))
        market = _read_mapping(_folder_file(folder, "market"))
    except (ConfigError, OSError, UnicodeDecodeError, yaml.YAMLError):
        return False
    return _COUNTRY not in household or _RATE not in market


def earlier_config_error(folder: str | Path) -> ConfigError:
    """Return the error raised when an earlier config folder is loaded directly."""
    folder = Path(folder).expanduser()
    return ConfigError(
        f"{folder}: this config is in an earlier format. Convert it with "
        f"`{CONVERT_COMMAND} SOURCE DESTINATION`, writing to a new folder outside the repository."
    )


def convert_config_set(folder: str | Path, usd_to_gbp: float | None = None) -> ConfigSet:
    """Convert an earlier config folder to a validated config set without writing files.

    Args:
        folder: A folder holding the earlier household and market files.
        usd_to_gbp: Pounds per US dollar, needed when the household has no jobs.

    Returns:
        The converted household and market inputs.

    Raises:
        ConfigError: If the folder is missing, a file is invalid, or conversion cannot finish.
    """
    folder = Path(folder).expanduser()
    if not folder.is_dir():
        raise ConfigError(f"{folder}: config folder not found.")
    household_path = _folder_file(folder, "household")
    market_path = _folder_file(folder, "market")
    household = _read_mapping(household_path)
    market = _read_mapping(market_path)
    schema = EventSchema(EventConfig, Timing, REGISTRY.config_types())
    converted = ConfigSet(
        event_household_from_mapping(
            migrate_household(household, str(household_path)), schema, str(household_path)
        ),
        market_priors_from_mapping(
            migrate_market(
                market,
                household,
                usd_to_gbp,
                str(market_path),
                str(household_path),
            ),
            str(market_path),
        ),
    )
    resolve_scenarios(converted.household)
    return converted


def convert_config_folder(
    source: str | Path, destination: str | Path, usd_to_gbp: float | None = None
) -> tuple[Path, Path]:
    """Convert an earlier config folder into a new folder outside the repository.

    The source files are left unchanged. Converted files are loaded and validated before they
    are written. Existing destination files are not replaced.

    Args:
        source: A folder holding the earlier household and market files.
        destination: A folder outside the repository that will receive the converted files.
        usd_to_gbp: Pounds per US dollar, needed when the household has no jobs.

    Returns:
        The paths of the written household and market files.

    Raises:
        ConfigError: If an input is invalid, conversion cannot finish, or a destination file
            already exists.
    """
    source = Path(source).expanduser()
    destination = Path(destination).expanduser()
    if destination.resolve() == source.resolve():
        raise ConfigError(f"{destination}: destination must be a different folder from the source.")
    if destination.resolve().is_relative_to(REPOSITORY_ROOT):
        raise ConfigError(
            f"{destination}: configs cannot be written inside the repository {REPOSITORY_ROOT}. "
            "Choose a folder outside it."
        )
    converted = convert_config_set(source, usd_to_gbp)
    return write_config_set(converted, destination, overwrite=False)


def main(argv: list[str] | None = None) -> None:
    """Convert an earlier config folder and write the current format to a new folder."""
    parser = argparse.ArgumentParser(prog=CONVERT_COMMAND, description=main.__doc__)
    parser.add_argument("source", type=Path, help="Earlier config folder.")
    parser.add_argument(
        "destination", type=Path, help="New folder outside the repository for the converted files."
    )
    parser.add_argument(
        "--usd-to-gbp",
        type=float,
        default=None,
        help="Pounds per US dollar, needed when the household has no jobs.",
    )
    args = parser.parse_args(argv)
    try:
        household, market = convert_config_folder(args.source, args.destination, args.usd_to_gbp)
    except (ConfigError, yaml.YAMLError, OSError, UnicodeDecodeError) as error:
        print(error, file=sys.stderr)
        raise SystemExit(1) from error
    print(f"Wrote {household} and {market}")


if __name__ == "__main__":
    main()
