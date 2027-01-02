"""Loading and resolution of event-based scenarios."""

from __future__ import annotations

import re
from dataclasses import dataclass, fields, is_dataclass, replace
from pathlib import Path
from typing import Any, cast, get_type_hints

from household_planner.calendar import Calendar, CalendarMonth, SimulationPeriod, local_month
from household_planner.config import (
    CURRENT_MONTH,
    DEFAULT_SIMULATION_MONTHS,
    ConfigError,
    CurrentJob,
    EventHousehold,
    EventScenario,
    EventSchema,
    LoanConfig,
    MemberConfig,
    Override,
    RemortgageConfig,
    RentConfig,
    SavingsPot,
    SpendingItem,
    StartingHousehold,
    check_simulation_months,
    check_start_month,
    check_starting_household,
    load_event_household,
    load_value,
    located_error,
    parse_start_month,
)
from household_planner.events import REGISTRY, PrimitiveRegistry
from household_planner.events.base import (
    EventConfig,
    JobPause,
    Month,
    ScenarioView,
    Timing,
    TimingReference,
)
from household_planner.events.timeline import resolve_scenario

_SCALARS = (float, int, bool, str)
_EVENT_ERROR = re.compile(r"scenario '(?P<scenario>.*?)', event '(?P<event>.*?)', (?P<key>[^:]+): ")


@dataclass(frozen=True)
class ResolvedScenario:
    """A scenario ready to simulate.

    Attributes:
        name: Name of the scenario.
        household: The starting household with the scenario's overrides applied.
        events: The scenario's events in order.
        calendar: Mapping from simulation months to calendar months.
        simulation_months: Number of months to simulate.
        job_pause: The job paused at the start of the run, if any.
    """

    name: str
    household: StartingHousehold
    events: tuple[EventConfig[Any], ...]
    calendar: Calendar
    simulation_months: int = DEFAULT_SIMULATION_MONTHS
    job_pause: JobPause | None = None

    @property
    def period(self) -> SimulationPeriod:
        """The months the scenario simulates."""
        return SimulationPeriod(self.calendar.start, self.simulation_months)

    @property
    def members(self) -> tuple[str, ...]:
        """Ids of the household's members, in order."""
        return tuple(member.id for member in self.household.members)

    def view(self, horizon: int, registry: PrimitiveRegistry = REGISTRY) -> ScenarioView:
        """Resolve and validate the scenario's current jobs and events for a horizon."""
        current = current_jobs(self.household)
        starting = frozenset(event.id for event in current)
        try:
            view = resolve_scenario(
                (*current, *self.events),
                horizon,
                self.name,
                self.members,
                registry,
                starting,
                self.household.spending.items,
                self.household.savings_pots,
            )
        except ConfigError as error:
            match = _EVENT_ERROR.match(str(error))
            if match is None or error.key is not None:
                if error.event_id in starting and error.key is not None:
                    raise _current_job_error(error, error.event_id, error.key) from error
                raise
            located = ConfigError(str(error), match["scenario"], match["event"], match["key"])
            if match["event"] in starting:
                raise _current_job_error(located, match["event"], match["key"]) from error
            raise located from error
        return view if self.job_pause is None else replace(view, job_pause=self.job_pause)


def current_jobs(household: StartingHousehold) -> tuple[EventConfig[Any], ...]:
    """Return the members' current jobs as `job` events that start at month 0."""
    return tuple(
        EventConfig(
            f"members.{member.id}.current_job",
            "job",
            f"{member.name}'s current job",
            Timing(0, member.current_job.end),
            member.current_job.config,
        )
        for member in household.members
        if member.current_job is not None
    )


def _current_job_error(error: ConfigError, event_id: str, key: str) -> ConfigError:
    """Locate an error in a current job on its household key."""
    _, _, problem = str(error).partition(f"{key}: ")
    field = key.removeprefix("config.").removeprefix("timing.")
    return located_error("household", f"{event_id}.{field}", problem, error.scenario)


def _set_scalar(section: Any, name: str, value: object, key: str, where: str, scenario: str) -> Any:
    """Return a copy of a section with one scalar field replaced."""
    hints = get_type_hints(type(section))
    field_type = hints.get(name)
    if name not in {f.name for f in fields(section)} or field_type not in _SCALARS:
        raise located_error(where, key, "does not name a scalar household value.", scenario)
    return replace(section, **{name: load_value(field_type, value, key, where, scenario)})


def _apply_override(
    household: StartingHousehold, override: Override, index: int, where: str, scenario: str
) -> StartingHousehold:
    """Apply one override to the starting household."""
    key = f"overrides[{index}].key"
    parts = override.key.split(".")
    if parts[0] == "country":
        if len(parts) != 1:
            raise located_error(where, key, "use country.", scenario)
        country = load_value(str, override.value, f"overrides[{index}].value", where, scenario)
        return replace(household, country=country)
    if parts[0] == "spending" and parts[1:2] == ["items"]:
        items = _override_goals(
            household.spending.items, parts[2:], override.value, index, where, scenario, "item"
        )
        return replace(household, spending=replace(household.spending, items=items))
    if parts[0] == "savings_pots":
        pots = _override_goals(
            household.savings_pots, parts[1:], override.value, index, where, scenario, "pot"
        )
        return replace(household, savings_pots=pots)
    if parts[0] == "members" and parts[2:3] == ["current_job"]:
        member = next((m for m in household.members if m.id == parts[1]), None)
        if member is None:
            raise located_error(where, key, f"unknown member '{parts[1]}'.", scenario)
        job = _override_current_job(member, parts[3:], override.value, index, where, scenario)
        members = tuple(
            replace(m, current_job=job) if m is member else m for m in household.members
        )
        return replace(household, members=members)
    if parts[0] == "mortgage":
        if household.mortgage is None:
            raise located_error(where, key, "a rent household has no mortgage.", scenario)
        mortgage = _override_mortgage(
            household.mortgage, parts[1:], override.value, index, where, scenario
        )
        return replace(household, mortgage=mortgage)
    if parts[0] == "rent":
        return replace(
            household,
            rent=_override_rent(household.rent, parts[1:], override.value, index, where, scenario),
        )
    if parts[0] == "members":
        if len(parts) != 3 or parts[2] != "pension_gbp":
            raise located_error(
                where, key, "use members.<id>.pension_gbp or members.<id>.current_job.", scenario
            )
        if parts[1] not in {member.id for member in household.members}:
            raise located_error(where, key, f"unknown member '{parts[1]}'.", scenario)
        members: tuple[MemberConfig, ...] = tuple(
            _set_scalar(member, "pension_gbp", override.value, key, where, scenario)
            if member.id == parts[1]
            else member
            for member in household.members
        )
        return replace(household, members=members)
    if len(parts) != 2 or parts[0] not in {f.name for f in fields(household)}:
        raise located_error(where, key, "does not name a scalar household value.", scenario)
    section = _set_scalar(
        getattr(household, parts[0]), parts[1], override.value, key, where, scenario
    )
    return replace(household, **{parts[0]: section})


def _override_goals(
    entries: tuple[SpendingItem, ...] | tuple[SavingsPot, ...],
    path: list[str],
    value: object,
    index: int,
    where: str,
    scenario: str,
    kind: str,
) -> tuple[SpendingItem, ...] | tuple[SavingsPot, ...]:
    """Return spending items or savings pots with one override applied."""
    key, label = f"overrides[{index}].key", f"overrides[{index}].value"
    if not path:
        raise located_error(where, key, f"use a {kind} id.", scenario)
    found = next((entry for entry in entries if entry.id == path[0]), None)
    if found is None:
        raise located_error(where, key, f"unknown {kind} '{path[0]}'.", scenario)
    rest = path[1:]
    if not rest:
        if value is not None:
            raise located_error(where, label, f"must be null to remove the {kind}.", scenario)
        kept = tuple(entry for entry in entries if entry.id != path[0])
        return cast(tuple[SpendingItem, ...] | tuple[SavingsPot, ...], kept)
    if rest[0] == "id":
        raise located_error(where, key, f"cannot change the id of a {kind}.", scenario)
    changed = _override_path(found, rest, value, key, label, where, scenario)
    updated = tuple(changed if entry.id == path[0] else entry for entry in entries)
    return cast(tuple[SpendingItem, ...] | tuple[SavingsPot, ...], updated)


def _override_rent(
    rent: RentConfig | None,
    path: list[str],
    value: object,
    index: int,
    where: str,
    scenario: str,
) -> RentConfig:
    """Return the rent with one override applied."""
    key = f"overrides[{index}].key"
    if rent is None:
        raise located_error(where, key, "a mortgage household has no rent.", scenario)
    if path != ["monthly_gbp"]:
        raise located_error(where, key, "use rent.monthly_gbp.", scenario)
    return _set_scalar(rent, "monthly_gbp", value, key, where, scenario)


def _override_mortgage(
    mortgage: LoanConfig, path: list[str], value: object, index: int, where: str, scenario: str
) -> LoanConfig:
    """Return the current home with one override applied."""
    key, label = f"overrides[{index}].key", f"overrides[{index}].value"
    if not path:
        raise located_error(where, key, "use a mortgage field.", scenario)
    if path[0] != "remortgage":
        if len(path) != 1:
            raise located_error(where, key, "does not name a household value.", scenario)
        return _set_scalar(mortgage, path[0], value, key, where, scenario)
    rest = path[1:]
    remortgage = mortgage.remortgage
    if not rest:
        if value is None:
            return replace(mortgage, remortgage=None)
        if not isinstance(value, dict):
            raise located_error(where, label, "must be a mapping or null.", scenario)
        loaded = load_value(RemortgageConfig, value, label, where, scenario)
        return replace(mortgage, remortgage=loaded)
    if remortgage is None:
        raise located_error(where, key, "the current home has no remortgage.", scenario)
    return replace(
        mortgage, remortgage=_override_path(remortgage, rest, value, key, label, where, scenario)
    )


def _override_current_job(
    member: MemberConfig, path: list[str], value: object, index: int, where: str, scenario: str
) -> CurrentJob | None:
    """Return a member's current job with one override applied."""
    key, label = f"overrides[{index}].key", f"overrides[{index}].value"
    job = member.current_job
    if job is None:
        raise located_error(where, key, f"member '{member.id}' has no current job.", scenario)
    if not path:
        if value is not None:
            raise located_error(where, label, "must be null to remove the current job.", scenario)
        return None
    if path == ["end"]:
        return replace(job, end=load_value(Month | None, value, label, where, scenario))
    if path[0] == "member":
        raise located_error(where, key, "cannot change the member of a current job.", scenario)
    config = _override_path(job.config, path, value, key, label, where, scenario)
    return replace(job, config=config)


def _override_path(
    section: Any, path: list[str], value: object, key: str, label: str, where: str, scenario: str
) -> Any:
    """Return a copy of a config section with the value at a path replaced."""
    name, rest = path[0], path[1:]
    if not is_dataclass(section) or isinstance(section, type):
        raise located_error(where, key, "does not name a household value.", scenario)
    if name not in {f.name for f in fields(section)}:
        raise located_error(where, key, "does not name a household value.", scenario)
    if rest:
        inner = getattr(section, name)
        if isinstance(inner, TimingReference):
            raise located_error(where, key, "does not name a household value.", scenario)
        return replace(
            section, **{name: _override_path(inner, rest, value, key, label, where, scenario)}
        )
    field_type = get_type_hints(type(section))[name]
    return replace(section, **{name: load_value(field_type, value, label, where, scenario)})


def _merge_events(
    shared: tuple[EventConfig[Any], ...], scenario: EventScenario, where: str
) -> tuple[EventConfig[Any], ...]:
    """Combine shared events with a scenario's own events and removals."""
    shared_ids = {event.id for event in shared}
    own = {event.id: event for event in scenario.events}
    for event_id in scenario.remove_events:
        if event_id not in shared_ids:
            raise located_error(
                where, "remove_events", "is not a shared event.", scenario.name, event_id
            )
        if event_id in own:
            raise located_error(
                where, "remove_events", "is also in the scenario's events.", scenario.name, event_id
            )
    removed = set(scenario.remove_events)
    merged = [own.get(event.id, event) for event in shared if event.id not in removed]
    merged.extend(event for event in scenario.events if event.id not in shared_ids)
    return tuple(merged)


def resolve_period(
    config: EventHousehold, where: str = "config", *, current_month: CalendarMonth | None = None
) -> SimulationPeriod:
    """Resolve the simulation period of a household file.

    Args:
        config: The household inputs.
        where: Name of the input used in error messages.
        current_month: The month a current-month start resolves to. Defaults to the local date's month.

    Returns:
        The resolved simulation period.

    Raises:
        ConfigError: If the start or the length is invalid.
    """
    start_month = check_start_month(config.start_month, where)
    months = check_simulation_months(config.simulation_months, where)
    if start_month == CURRENT_MONTH:
        start = local_month() if current_month is None else current_month
    else:
        start = CalendarMonth(*parse_start_month(start_month, where))
    return SimulationPeriod(start, months)


def resolve_scenarios(
    config: EventHousehold, where: str = "config", *, current_month: CalendarMonth | None = None
) -> tuple[ResolvedScenario, ...]:
    """Resolve every scenario of an event-based household file.

    `current_month` is the month a current-month start resolves to. Defaults to the local date's month.
    """
    period = resolve_period(config, where, current_month=current_month)
    calendar = Calendar(period.start)
    resolved = []
    for scenario in config.scenarios:
        household = config.household
        for i, override in enumerate(scenario.overrides):
            household = _apply_override(household, override, i, where, scenario.name)
        check_starting_household(household, where, scenario.name)
        events = _merge_events(config.shared_events, scenario, where)
        resolved.append(ResolvedScenario(scenario.name, household, events, calendar, period.months))
    return tuple(resolved)


def load_scenarios(
    path: str | Path,
    registry: PrimitiveRegistry = REGISTRY,
    *,
    current_month: CalendarMonth | None = None,
) -> tuple[ResolvedScenario, ...]:
    """Load an event-based household file and resolve its scenarios.

    Args:
        path: Path to the YAML file, inside or outside the repository.
        registry: The primitives whose event types the file may use.
        current_month: The month a current-month start resolves to. Defaults to the local date's month.

    Returns:
        The resolved scenarios in file order.

    Raises:
        ConfigError: If the file or a scenario is invalid.
    """
    schema = EventSchema(EventConfig, Timing, registry.config_types())
    return resolve_scenarios(
        load_event_household(path, schema), str(path), current_month=current_month
    )
