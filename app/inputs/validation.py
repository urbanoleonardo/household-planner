"""Checks inputs before a run and shows each problem where it can be fixed."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, is_dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Any, cast

from nicegui import ui

from app.edits import Path, value_at
from app.inputs import editor, mixes, period
from app.inputs.fields import (
    FieldDef,
    Kind,
    field_def,
    field_names,
    is_visible,
    limit_problem,
    readable,
)
from app.inputs.form import month_label
from app.inputs.household import FORMS, ON_RESET_ALL, EditableForm
from app.inputs.timing import broken_link, event_names
from app.style import box, text
from household_planner.calendar import Calendar, CalendarMonth
from household_planner.config import (
    ConfigError,
    ConfigSet,
    CurrentJob,
    EventHousehold,
    check_market_priors,
    check_starting_household,
)
from household_planner.events.base import EventConfig, TimingReference
from household_planner.events.child import ChildConfig
from household_planner.events.housing import NewHomeConfig
from household_planner.events.job import JobConfig
from household_planner.events.scenario import ResolvedScenario, resolve_scenarios
from household_planner.events.spending_change import SpendingChangeConfig

if TYPE_CHECKING:
    from app.layout import Shell

HOUSEHOLD, MARKET, EVENT, SCENARIO, JOB = "household", "market", "event", "scenario", "job"
PERIOD = "period"
OVERRIDE = "override"

CSS = """
.hp-banner.hp-problems { max-height: 40vh; overflow-y: auto; }
.hp-problem-list { margin: 0; padding-left: 18px; display: flex; flex-direction: column; gap: 2px; }
.hp button.hp-link {
  border: 0; background: none; padding: 2px 0; color: inherit; text-align: left;
  text-decoration: underline; cursor: pointer; font: inherit; overflow-wrap: anywhere;
}
.hp-fix { background: var(--err-soft) !important; color: var(--err) !important; }
@media (max-width: 860px) {
  .hp-banner.hp-problems { font-size: 13px; max-height: 35vh; }
  .hp button.hp-link { min-height: 40px; }
}
"""

_SCENARIO_LABELS = {
    "overrides": "Household overrides",
    "remove_events": "Left-out events",
}
_EVENT_ERROR = re.compile(r"event '(?P<event>.*?)', (?P<key>[^:]+): ")
_MONTH = re.compile(r"\bmonth (-?\d+)\b")
_KEY = re.compile(r"\b[a-z]+(?:_[a-z0-9]+)+\b")
_FOCUS = """
setTimeout(() => {
  const field = document.getElementById('ng-%d');
  if (!field) return;
  for (let d = field.closest('details'); d; d = d.parentElement.closest('details')) d.open = true;
  field.scrollIntoView({block: 'center'});
  field.querySelector('input, .q-field__native, .q-checkbox')?.focus({preventScroll: true});
}, 100)
"""


_FOCUS_NOTE = """
setTimeout(() => {
  const note = document.getElementById('ng-%d');
  if (!note) return;
  const top = document.querySelector('.hp-top')?.offsetHeight || 0;
  window.scrollTo(0, note.getBoundingClientRect().top + window.scrollY - top - 12);
  note.focus({preventScroll: true});
}, 100)
"""


@dataclass(frozen=True)
class Problem:
    """One input problem and where to fix it.

    Attributes:
        scope: Name of the scenario, or `None` for Shared setup.
        area: `HOUSEHOLD`, `MARKET`, `EVENT`, or `SCENARIO`.
        event_id: Id of the event, if any.
        path: Path of the field in its form, if any.
        where: Readable name of the place to fix.
        message: What is wrong.
    """

    scope: str | None
    area: str
    event_id: str | None
    path: Path | None
    where: str
    message: str

    @property
    def location(self) -> tuple[str | None, str, str | None, Path | None]:
        """Identifies the place of the problem."""
        return self.scope, self.area, self.event_id, self.path

    @property
    def summary(self) -> str:
        """Return the line shown in the summary."""
        return f"{self.where}: {self.message}"


def _form_key(scope: str | None, area: str, event_id: str | None) -> str:
    if area == EVENT:
        return f"event.{scope}.{event_id}"
    if area == JOB:
        return f"job.{event_id}"
    if area == OVERRIDE:
        return f"overrides.{scope}"
    return area


def _fields(owner: Any, path: Path = ()) -> Iterable[tuple[Path, FieldDef, Any]]:
    """Yield the fields of a config object that apply."""
    for name in field_names(owner):
        definition = field_def(owner, name)
        if not is_visible(definition, owner):
            continue
        value = getattr(owner, name)
        here = (*path, name)
        if isinstance(value, TimingReference) or value is None:
            yield here, definition, value
        elif is_dataclass(value):
            yield from _fields(value, here)
        elif isinstance(value, tuple):
            for i, item in enumerate(value):
                if is_dataclass(item) and not isinstance(item, TimingReference):
                    yield from _fields(item, (*here, i))
                else:
                    yield (*here, i), definition, item
        else:
            yield here, definition, value


def _applies(root: Any, path: Path) -> bool:
    owner = root
    for key in path:
        if isinstance(key, str) and not is_visible(field_def(owner, key), owner):
            return False
        owner = value_at(owner, (key,))
    return True


def _field_label(root: Any, path: Path) -> str:
    """Return a readable label for a field."""
    owner: Any = root
    parts: list[str] = []
    definition: FieldDef | None = None
    for key in path:
        if isinstance(key, int):
            item = owner[key]
            if is_dataclass(item) and not isinstance(item, TimingReference):
                fallback = f"{parts[-1]} {key + 1}" if parts else f"Entry {key + 1}"
                parts.append(getattr(item, "name", None) or fallback)
            elif definition is not None:
                parts[-1] = definition.item_label(key)
            owner = item
            continue
        definition = field_def(owner, key)
        if not (isinstance(owner, EventConfig) and key in ("config", "timing")) and not (
            isinstance(owner, CurrentJob) and key == "config"
        ):
            parts.append(definition.label)
        owner = getattr(owner, key)
    return " › ".join(parts)


def _limit(definition: FieldDef, value: Any, calendar: Calendar) -> str | None:
    if definition.kind is Kind.TEXT and not definition.readonly and not str(value).strip():
        return "Enter a value."
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    broken = limit_problem(definition, value)
    if broken is None:
        return None
    phrase, limit = broken
    if definition.kind is Kind.MONTH:
        return f"{phrase} {month_label(calendar.month_at(int(limit)))}."
    if definition.kind is Kind.RATE:
        return f"{phrase} {limit * 100:.2f}%."
    return f"{phrase} {limit:g}."


def readable_message(message: str, root: Any, calendar: Calendar, names: dict[str, str]) -> str:
    """Replace raw months, config keys, and event ids in an engine message."""
    message = _MONTH.sub(lambda m: month_label(calendar.month_at(int(m[1]))), message)
    message = re.sub(r"horizon 0 to \d+", "simulation", message)
    for event_id, name in names.items():
        message = message.replace(f"'{event_id}'", f"'{name}'")
    labels: dict[str, str] = {}

    def collect(owner: Any) -> None:
        for name in field_names(owner):
            labels.setdefault(name, field_def(owner, name).label)
            value = getattr(owner, name)
            for item in value if isinstance(value, tuple) else (value,):
                if is_dataclass(item) and not isinstance(item, TimingReference):
                    collect(item)

    collect(root)
    message = _KEY.sub(lambda m: labels.get(m[0], m[0]), message)
    return message[:1].upper() + message[1:]


def _located(error: ConfigError) -> ConfigError:
    """Fill in the event and key of an error that only names them in its message."""
    if error.key is not None:
        return error
    match = _EVENT_ERROR.search(str(error))
    if match is None:
        return error
    return ConfigError(str(error), error.scenario, match["event"], match["key"])


def _detail(error: ConfigError) -> str:
    text_ = str(error)
    if error.key and f"{error.key}: " in text_:
        return text_.split(f"{error.key}: ", 1)[1]
    return text_.rsplit(": ", 1)[-1]


def _path(root: Any, key: str | None) -> Path | None:
    """Return the form path of an engine config key."""
    if not key:
        return None
    path: list[str | int] = []
    owner = root
    parts = re.findall(r"[^.\[\]]+|\[\d+\]", key)
    index = 0
    while index < len(parts):
        part = parts[index]
        index += 1
        if part.startswith("["):
            position = int(part[1:-1])
            if not isinstance(owner, tuple) or position >= len(owner):
                return None
            path.append(position)
            owner = owner[position]
            continue
        if isinstance(owner, tuple):
            ids = [getattr(item, "id", None) for item in owner]
            if part not in ids:
                return None
            position = ids.index(part)
            path.append(position)
            owner = owner[position]
            continue
        if isinstance(owner, CurrentJob) and part == "config":
            path.append(part)
            owner = owner.config
            continue
        if isinstance(owner, CurrentJob) and part != "end":
            path.extend(("config", part))
            owner = getattr(owner.config, part)
            continue
        if part == "current_job":
            current = getattr(owner, "current_job", None)
            if current is None:
                return None
            path.append(part)
            owner = current
            continue
        if not is_dataclass(owner) or part not in field_names(owner):
            if is_dataclass(owner) and hasattr(owner, part):
                path.append(part)
                owner = getattr(owner, part)
                continue
            return None
        path.append(part)
        owner = getattr(owner, part)
    if (
        isinstance(owner, tuple)
        and owner
        and (not is_dataclass(owner[0]) or isinstance(owner[0], TimingReference))
    ):
        path.append(0)
    elif is_dataclass(owner) and not isinstance(owner, TimingReference):
        return None
    return tuple(path)


class _Checker:
    """Gathers the problems of one config set."""

    def __init__(self, config: ConfigSet, current_month: CalendarMonth | None = None) -> None:
        self.config = config
        self.household = config.household
        self.calendar = editor.calendar_of(self.household, current_month)
        self.found: dict[tuple[Any, ...], Problem] = {}
        self.loaded = config.household

    def add(self, problem: Problem) -> None:
        self.found.setdefault(problem.location, problem)

    def field(self, scope: str | None, area: str, root: Any, path: Path, message: str) -> Problem:
        event_id = root.id if area == EVENT else None
        if area == JOB:
            event_id = getattr(root, "member_id", None) or event_id
        return Problem(scope, area, event_id, path, self.where(scope, area, root, path), message)

    def where(self, scope: str | None, area: str, root: Any, path: Path | None) -> str:
        place = scope or "Shared setup"
        if area == EVENT:
            place = f"{place} › {root.name or 'Unnamed event'}"
        elif area == MARKET:
            place = f"{place} › Market assumptions (advanced)"
        elif area == JOB:
            place = f"{place} › {getattr(root, 'title', 'Current job')}"
        if path is None:
            return place
        if isinstance(root, CurrentJob) and path[:1] == ("config",):
            return f"{place} › {_field_label(root.config, path[1:])}"
        return f"{place} › {_field_label(root, path)}"

    def limits(self, scope: str | None, area: str, root: Any) -> None:
        for path, definition, value in _fields(root):
            message = _limit(definition, value, self.calendar)
            if message is not None:
                self.add(self.field(scope, area, root, path, message))

    def engine(
        self,
        scope: str | None,
        area: str,
        root: Any,
        error: ConfigError,
        names_from: str | None = None,
    ) -> None:
        path = _path(root, error.key)
        if path is not None and not _applies(root, path):
            return
        names = _plain_names(self.household, scope if names_from is None else names_from)
        message = readable_message(_detail(error), root, self.calendar, names)
        known = {**event_names(self.loaded, self.household), **names}
        rewritten, path = _plain_fields(error, self.household, root, path, known)
        if rewritten is not None:
            message = rewritten
        if (
            isinstance(root, EventConfig)
            and isinstance(root.config, JobConfig)
            and error.key == "timing.start"
            and "same month" in str(error)
        ):
            member = next(
                (
                    person.name
                    for person in self.household.household.members
                    if person.id == root.config.member
                ),
                root.config.member,
            )
            message = f"{member} already starts a job in this month."
        leave = _LEAVE_OVERLAP.search(str(error))
        if leave is not None:
            other = names.get(leave["other"], leave["other"])
            who = next(
                (
                    person.name
                    for person in self.household.household.members
                    if person.id == leave["member"]
                ),
                leave["member"],
            )
            message = f"Overlaps {other}'s parental leave for {who}."
            path = ("timing", "start")
        if path is None:
            event_id = root.id if area == EVENT else None
            label = self.where(scope, area, root, None)
            if error.key:
                label = f"{label} › {readable(error.key.split('.')[-1])}"
            self.add(Problem(scope, area, event_id, None, label, message))
            return
        self.add(self.field(scope, area, root, path, message))

    def scenario_problem(self, name: str, label: str, message: str) -> None:
        self.add(Problem(name, SCENARIO, None, (label,), f"{name} › {label}", message))


_CYCLE = re.compile(r"timing cycle: (.*)\.$")
_LEAVE_OVERLAP = re.compile(
    r"overlaps event '(?P<other>[^']+)' on resource 'leave:(?P<member>[^']+)'"
)
_CAP_OVERLAP = re.compile(
    r"overlaps (?P<key>config\.income_caps\[\d+\]) of event '(?P<other>[^']+)' for the same member\."
)
_CAP_FLAT = re.compile(r"cannot cap income while event '(?P<job>[^']+)' uses flat_salary\.")
_CAP_INDEX = re.compile(r"config\.income_caps\[(?P<index>\d+)\]")
_CURRENT_JOB_ID = re.compile(r"^members\.(?P<member>[^.]+)\.current_job$")
_CURRENT_JOB = re.compile(r"^members\.(?P<member>[^.]+)\.current_job(?:\.(?P<field>.+))?$")
_OVERRIDE_INDEX = re.compile(r"^overrides\[(\d+)\]")


def _current_job_key(key: str | None) -> re.Match[str] | None:
    return _CURRENT_JOB.match(key or "")


def _failed_override(scenario: Any, error: ConfigError) -> Any:
    """Return the override named by a resolve error, if the key is an override."""
    found = _OVERRIDE_INDEX.match(error.key or "")
    if found is None:
        return None
    index = int(found.group(1))
    if index >= len(scenario.overrides):
        return None
    return scenario.overrides[index]


def _job_title(household: Any, member_id: str, override: bool) -> str:
    member = next((m for m in household.members if m.id == member_id), None)
    name = member.name if member is not None else member_id
    title = f"{name}'s current job"
    return f"{title} override" if override else title


def _job_path(field: str | None) -> Path | None:
    if not field:
        return None
    if field == "end":
        return ("end",)
    return ("config", *field.split("."))


def _current_job_limits(checker: _Checker, household: Any) -> None:
    for member in household.members:
        job = member.current_job
        if job is None:
            continue
        for path, definition, value in _fields(job):
            message = _limit(definition, value, checker.calendar)
            if message is None:
                continue
            where = f"Shared setup › {_job_title(household, member.id, False)}"
            if path[:1] == ("config",):
                where = f"{where} › {_field_label(job.config, path[1:])}"
            elif path:
                where = f"{where} › {_field_label(job, path)}"
            checker.add(Problem(None, JOB, member.id, path, where, message))


def _current_job_problem(
    checker: _Checker, scenario: Any, household: EventHousehold, error: ConfigError
) -> Problem:
    match = _current_job_key(error.key)
    member_id = match["member"] if match is not None else ""
    field = match["field"] if match is not None else None
    override = any(
        item.key.startswith(f"members.{member_id}.current_job") for item in scenario.overrides
    )
    scope = scenario.name if override else None
    path = _job_path(field)
    title = _job_title(household.household, member_id, override)
    place = scope or "Shared setup"
    member = next((m for m in household.household.members if m.id == member_id), None)
    job = member.current_job if member is not None else None
    where = f"{place} › {title}"
    if path and job is not None:
        label_root = job.config if path[:1] == ("config",) else job
        shown = path[1:] if path[:1] == ("config",) else path
        where = f"{where} › {_field_label(label_root, shown)}"
    message = readable_message(_detail(error), job or household.household, checker.calendar, {})
    return Problem(scope, JOB, member_id, path, where, message)


def _override_problem(name: str, target: Any, message: str) -> Problem:
    where = f"{name} › {_SCENARIO_LABELS['overrides']} › {target.label}"
    return Problem(name, OVERRIDE, None, target.path, where, message)


def _override_limits(checker: _Checker, scenario: Any, chosen: dict[str, Any]) -> None:
    for override in scenario.overrides:
        target = chosen.get(override.key)
        message = (
            None if target is None else _limit(target.definition, override.value, checker.calendar)
        )
        if message is not None:
            checker.add(_override_problem(scenario.name, target, message))


def override_message(
    error: ConfigError,
    household: Any,
    target: Any,
    calendar: Calendar,
    names: dict[str, str] | None = None,
) -> str:
    """Describe an engine error caused by an override, naming any other field it concerns."""
    message = readable_message(_detail(error), household, calendar, names or {})
    path = _path(household, error.key)
    if path is None or path == target.path or (error.key or "").startswith("overrides"):
        return message
    other = _field_label(household, path).rsplit(" › ", 1)[-1]
    return f"{other}: {message[:1].lower()}{message[1:]}"


def _override_error(
    checker: _Checker, scenario: Any, chosen: dict[str, Any], error: ConfigError
) -> Problem | None:
    """Place an engine error on the override field that causes it, if the form shows it."""
    from app.inputs import overrides

    if not chosen:
        return None
    household = checker.household
    failed = _failed_override(scenario, error) or overrides.culprit(household, scenario.overrides)
    target = None if failed is None else chosen.get(failed.key)
    if target is None:
        return None
    names = _plain_names(household, scenario.name)
    message = override_message(error, household.household, target, checker.calendar, names)
    return _override_problem(scenario.name, target, message)


def _scope_of(household: EventHousehold, scenario: str, event_id: str) -> str | None:
    """Return where an event of a scenario is stored."""
    own = next(s for s in household.scenarios if s.name == scenario)
    return scenario if any(e.id == event_id for e in own.events) else None


def check(
    config: ConfigSet,
    names: Iterable[str],
    baseline: ConfigSet | None = None,
    current_month: CalendarMonth | None = None,
) -> list[Problem]:
    """Return the problems that stop the named scenarios from running.

    Args:
        config: The inputs to check.
        names: Names of the scenarios to check.
        baseline: Loaded inputs used to merge events while the household is invalid.
        current_month: The month a current-month start resolves to.
    """
    names = set(names)
    checker = _Checker(config, current_month)
    checker.loaded = (baseline or config).household
    fallback = checker.loaded.household
    household = config.household
    checker.limits(None, HOUSEHOLD, household.household)
    _current_job_limits(checker, household.household)
    for path, message in mixes.problems(household.household):
        checker.add(checker.field(None, HOUSEHOLD, household.household, path, message))
    checker.limits(None, MARKET, config.market)
    shared_ok = True
    try:
        check_starting_household(household.household, "household")
    except ConfigError as error:
        shared_ok = False
        checker.engine(None, HOUSEHOLD, household.household, error)
    try:
        check_market_priors(config.market)
    except ConfigError as error:
        checker.engine(None, MARKET, config.market, error)

    from app.inputs import overrides

    seen: set[tuple[str | None, str]] = set()
    for scenario in household.scenarios:
        if scenario.name not in names:
            continue
        chosen = overrides.editable(household.household, scenario.overrides)
        _override_limits(checker, scenario, chosen)
        try:
            if shared_ok:
                (resolved,) = resolve_scenarios(
                    replace(household, scenarios=(scenario,)), current_month=checker.calendar.start
                )
            else:
                events = editor.events_of(replace(household, household=fallback), scenario.name)
                resolved = ResolvedScenario(
                    scenario.name,
                    household.household,
                    events,
                    checker.calendar,
                    household.simulation_months,
                )
        except ConfigError as error:
            placed = _override_error(checker, scenario, chosen, error) if shared_ok else None
            if placed is not None:
                checker.add(placed)
                continue
            key = (error.key or "").split("[")[0].split(".")[0]
            label = _SCENARIO_LABELS.get(key, _SCENARIO_LABELS["overrides"])
            override = _failed_override(scenario, error)
            match = _current_job_key(None if override is None else override.key)
            if match is not None:
                checker.add(
                    _current_job_problem(
                        checker,
                        scenario,
                        household,
                        ConfigError(str(error), scenario.name, None, match.group(0)),
                    )
                )
                continue
            checker.scenario_problem(scenario.name, label, _detail(error))
            continue
        for event in resolved.events:
            scope = _scope_of(household, scenario.name, event.id)
            if (scope, event.id) not in seen:
                seen.add((scope, event.id))
                checker.limits(scope, EVENT, event)
        try:
            resolved.view(resolved.simulation_months)
        except ConfigError as caught:
            error = _located(caught)
            event = next((e for e in resolved.events if e.id == error.event_id), None)
            if event is None:
                placed = _override_error(checker, scenario, chosen, error) if shared_ok else None
                if placed is not None:
                    checker.add(placed)
                    continue
                if _current_job_key(error.key):
                    checker.add(_current_job_problem(checker, scenario, household, error))
                    continue
                checker.scenario_problem(scenario.name, "Life events", _detail(error))
                continue
            scope = _scope_of(household, scenario.name, event.id)
            checker.engine(scope, EVENT, event, error, names_from=scenario.name)
    return list(checker.found.values())


def _plain_names(household: EventHousehold, scenario: str | None = None) -> dict[str, str]:
    """Return event and current-job names for plain problem messages."""
    names = {event.id: event.name for event in editor.known_events(household, scenario)}
    if not names:
        names = {event.id: event.name for event in household.shared_events}
        if scenario is not None:
            chosen = next((item for item in household.scenarios if item.name == scenario), None)
            if chosen is not None:
                for event in chosen.events:
                    names[event.id] = event.name
    for member in household.household.members:
        if member.current_job is not None:
            names[f"members.{member.id}.current_job"] = f"{member.name}'s current job"
    return names


def _member_name(household: EventHousehold, member_id: str) -> str:
    return next(
        (member.name for member in household.household.members if member.id == member_id),
        member_id,
    )


def _plain_fields(
    error: ConfigError,
    household: EventHousehold,
    root: Any,
    path: Path | None,
    names: dict[str, str],
) -> tuple[str | None, Path | None]:
    """Return a plain income-cap or budget-check message, if this error has one."""
    text_ = str(error)
    broken = broken_link(text_, names)
    if broken is not None:
        return broken, path
    cycle = _CYCLE.search(text_)
    if cycle is not None:
        ids = dict.fromkeys(node.rsplit(".", 1)[0] for node in cycle[1].split(" -> "))
        linked = " and ".join(names.get(i, i) for i in ids)
        return f"Circular link between {linked}. Set one of them to a fixed month.", path
    if isinstance(root, EventConfig) and isinstance(root.config, ChildConfig):
        match = _CAP_INDEX.search(error.key or "")
        cap = None
        if match is not None:
            index = int(match["index"])
            if index < len(root.config.income_caps):
                cap = root.config.income_caps[index]
        who = _member_name(household, cap.member) if cap is not None else ""
        overlap = _CAP_OVERLAP.search(text_)
        if overlap is not None:
            other_event = names.get(overlap["other"], overlap["other"])
            other_index = int(overlap["key"].rsplit("[", 1)[1][:-1]) + 1
            if overlap["other"] == root.id:
                return f"Overlaps income cap {other_index} for {who}.", path
            return f"Overlaps {other_event}'s income cap for {who}.", path
        flat = _CAP_FLAT.search(text_)
        if flat is not None:
            job = names.get(flat["job"], flat["job"])
            current = _CURRENT_JOB_ID.match(flat["job"])
            if current is not None:
                job = f"{_member_name(household, current['member'])}'s current job"
            return (
                f"{job} uses flat salary in these months, so an income cap cannot apply.",
                path,
            )
        if cap is not None and "unknown member" in text_:
            return "Choose a person in the household.", path
    if isinstance(root, EventConfig) and isinstance(root.config, NewHomeConfig):
        detail = _detail(error)
        if "must fall before the new home starts" in detail:
            return "Must be before the move.", path
        if detail == "must be unique.":
            return "Must be a different month from the other check.", path
        if "at most two" in detail:
            return "Use at most two earlier checks.", path
    if isinstance(root, EventConfig) and isinstance(root.config, SpendingChangeConfig):
        detail = _detail(error)
        if detail.startswith("unknown spending item") or detail == "must be a non-empty string.":
            return "Choose a spending item.", path
        if "already used by another spending item" in detail:
            return "That name is already used by a spending item.", ("config", "item_name")
        if "already used by a savings pot" in detail:
            return "That name is already used by a savings pot.", ("config", "item_name")
        if "starts before the add" in detail:
            return "Must start after the Spending change that adds this item.", path
        if "same month" in detail and "same item" in detail:
            return "Another Spending change already starts in this month for this item.", path
        if "must be after the start month" in detail:
            return "Must be after the start month.", path
        if detail == "is required for add.":
            return "Enter a name.", path
        if "is not used by action" in detail:
            return "This setting does not apply to the chosen action.", path
    return None, path


def plain_event_error(
    error: ConfigError,
    household: EventHousehold,
    events: tuple[EventConfig[Any], ...],
    calendar: Calendar,
) -> str | None:
    """Return a plain income-cap or budget-check problem, or `None` for other errors."""
    located = _located(error)
    root = next((event for event in events if event.id == located.event_id), None)
    if root is None:
        root = next(
            (
                event
                for event in (
                    *household.shared_events,
                    *(e for s in household.scenarios for e in s.events),
                )
                if event.id == located.event_id
            ),
            None,
        )
    if root is None:
        return None
    names = {**event_names(household), **{event.id: event.name for event in events}}
    for member in household.household.members:
        if member.current_job is not None:
            names[f"members.{member.id}.current_job"] = f"{member.name}'s current job"
    path = _path(root, located.key)
    rewritten, _ = _plain_fields(located, household, root, path, names)
    if rewritten is None:
        return None
    label = _field_label(root, path) if path is not None else readable(located.key or "event")
    return f"{root.name}, {label}: {rewritten}"


def _root(config: ConfigSet, scope: str | None, area: str, event_id: str | None) -> Any:
    """Return the config object a form edits."""
    if area == HOUSEHOLD:
        return config.household.household
    if area == MARKET:
        return config.market
    if area == JOB:
        member = next((m for m in config.household.household.members if m.id == event_id), None)
        return None if member is None else member.current_job
    household = config.household
    events = household.shared_events
    if scope is not None:
        events = next((s.events for s in household.scenarios if s.name == scope), ())
    return next((e for e in events if e.id == event_id), None)


class Validation:
    """Shows input problems for one app session."""

    def __init__(self, shell: Shell) -> None:
        self.shell = shell
        self.showing = False
        self.problems: list[Problem] = []
        self._entries: dict[tuple[str, Path], tuple[str, str]] = {}
        self._flagged: dict[tuple[int, Path], str] = {}
        self._notes: list[ui.element] = []
        self._checked: tuple[Any, ...] | None = None
        self._cached: list[Problem] = []
        self._reset_buttons: list[ui.element] = []
        ON_RESET_ALL[shell] = self._clear
        ui.add_css(CSS)

    def _clear(self) -> None:
        self._entries.clear()
        period.clear(self.shell)

    def _forms(self) -> list[EditableForm]:
        forms = [
            form
            for form in FORMS.get(self.shell, [])
            if form._controls and not next(iter(form._controls.values())).element.is_deleted
        ]
        FORMS[self.shell] = forms
        return forms

    def _entry_problems(self, names: tuple[str, ...]) -> list[Problem]:
        config = self.shell.state.config
        assert config is not None
        checker = _Checker(config, self.shell.state.current_month)
        from app.inputs import overrides

        for (key, path), (_, message) in self._entries.items():
            scope, area, event_id = self._owner(key)
            if scope is not None and scope not in names:
                continue
            if area == OVERRIDE and scope is not None:
                scenario = next(s for s in config.household.scenarios if s.name == scope)
                chosen = overrides.editable(config.household.household, scenario.overrides)
                for target in chosen.values():
                    if target.path == path:
                        checker.add(_override_problem(scope, target, message))
                continue
            root = _root(config, scope, area, event_id)
            if root is None or not _applies(root, path):
                continue
            problem = checker.field(scope, area, root, path, message)
            if area == JOB and event_id is not None:
                member = next(m for m in config.household.household.members if m.id == event_id)
                title = f"{member.name}'s current job"
                label = (
                    _field_label(root.config, path[1:])
                    if path[:1] == ("config",)
                    else _field_label(root, path)
                )
                problem = replace(
                    problem,
                    event_id=event_id,
                    where=f"Shared setup › {title} › {label}",
                )
            checker.add(problem)
        return list(checker.found.values())

    def _owner(self, key: str) -> tuple[str | None, str, str | None]:
        if key in (HOUSEHOLD, MARKET):
            return None, key, None
        if key.startswith("overrides."):
            return key.removeprefix("overrides."), OVERRIDE, None
        if key.startswith("job."):
            return None, JOB, key.removeprefix("job.")
        rest = key.removeprefix("event.")
        for scope in (*self.shell.state.scenario_names, None):
            prefix = f"{scope}."
            if rest.startswith(prefix):
                return scope, EVENT, rest.removeprefix(prefix)
        return None, EVENT, rest

    def _follow_rename(self, form: EditableForm) -> None:
        """Move an override form's entries when its scenario is renamed in place."""
        selected = self.shell.state.selected
        if not form.key.startswith("overrides.") or selected is None:
            return
        old, new = form.key, _form_key(selected, OVERRIDE, None)
        if old == new:
            return
        form.key = new
        for key, path in [slot for slot in self._entries if slot[0] == old]:
            self._entries[(new, path)] = self._entries.pop((key, path))

    def _remember_entries(self) -> None:
        for form in self._forms():
            self._follow_rename(form)
            for path, control in form._controls.items():
                slot = (form.key, path)
                message = form.problems.get(path)
                widget = _entry(control.element)
                if message and widget is not None and message in _ENTRY_MESSAGES:
                    self._entries[slot] = (widget.value or "", message)
                elif (
                    slot in self._entries
                    and widget is not None
                    and (widget.value or "") != self._entries[slot][0]
                ):
                    del self._entries[slot]

    def collect(self, names: tuple[str, ...]) -> list[Problem]:
        """Return every problem that stops a run of the named scenarios."""
        state = self.shell.state
        if state.config is None:
            return []
        self._remember_entries()
        marker = (state.config, names, state.current_month)
        if self._checked != marker:
            self._cached = check(state.config, names, state.baseline, state.current_month)
            self._checked = marker
        found = {problem.location: problem for problem in self._entry_problems(names)}
        for key, message in period.problems(self.shell).items():
            where = f"Shared setup › {period.TITLE} › {period.LABELS[key]}"
            problem = Problem(None, PERIOD, None, (key,), where, message)
            found[problem.location] = problem
        for problem in self._cached:
            found.setdefault(problem.location, problem)
        household = state.config.household.household
        missing = (
            None
            if household.mortgage is None
            else mixes.missing_series(household.mortgage, state.fits)
        )
        if missing is not None:
            checker = _Checker(state.config, state.current_month)
            path = ("mortgage", "area")
            problem = checker.field(None, HOUSEHOLD, household, path, missing)
            found.setdefault(problem.location, problem)
        return list(found.values())

    def attach(self) -> None:
        """Restore unreadable entries after the inputs column is redrawn."""
        for form in self._forms():
            form.on_display = partial(self._displayed, form)
            for control in form._controls.values():
                for widget in control.element.descendants():
                    if isinstance(widget, ui.input):
                        widget.on_value_change(self._entered)
            for (key, path), (entered, _) in list(self._entries.items()):
                control = form._controls.get(path) if key == form.key else None
                widget = _entry(control.element) if control is not None else None
                if widget is not None:
                    widget.set_value(entered)
        self._reset_buttons = [
            element
            for element in self.shell.inputs.descendants()
            if {"reset-all", "editor-reset-all"} & set(getattr(element, "_markers", ()))
        ]

    def _displayed(self, form: EditableForm, path: Path, value: Any) -> None:
        """Drop an unreadable entry once the field's value is set."""
        self._entries.pop((form.key, path), None)
        if form.problems.get(path) in _ENTRY_MESSAGES:
            form._check(form._controls[path], value)

    def _entered(self) -> None:
        if self.showing:
            self.shell.refresh_banner()
            return
        self._remember_entries()
        self._enable_reset()

    def _enable_reset(self) -> None:
        """Let Reset all edits clear unreadable entries."""
        if self._entries or period.problems(self.shell):
            for element in self._reset_buttons:
                if not element.is_deleted:
                    element.props(remove="disabled")

    def refresh(self, names: tuple[str, ...]) -> None:
        """Recheck the inputs and mark the problems in the inputs column."""
        self.problems = self.collect(names)
        if not self.problems:
            self.showing = False
        for form in self._forms():
            form._sync_fits()
        self._mark()
        self._enable_reset()

    def _mark(self) -> None:
        for note in self._notes:
            if not note.is_deleted:
                note.delete()
        self._notes = []
        self._placed: dict[tuple[Any, ...], ui.element] = {}
        by_form: dict[str, list[Problem]] = {}
        for problem in self.problems:
            if problem.area != SCENARIO:
                key = _form_key(problem.scope, problem.area, problem.event_id)
                by_form.setdefault(key, []).append(problem)
        for form in self._forms():
            self._mark_form(form, by_form.get(form.key, []))
        self._mark_places()

    def _mark_form(self, form: EditableForm, problems: list[Problem]) -> None:
        wanted = {p.path: p.message for p in problems if p.path is not None}
        for path, control in form._controls.items():
            slot = (id(form), path)
            previous = self._flagged.pop(slot, None)
            current = form.problems.get(path)
            if previous is not None and current == previous:
                form._flag(control, None)
                current = None
            message = wanted.get(path)
            if message is not None and current is None:
                form._flag(control, message)
                self._flagged[slot] = message
        if form.key.startswith("event."):
            self._mark_editor(form, problems)

    def _mark_editor(self, form: EditableForm, problems: list[Problem]) -> None:
        pane = self.shell.inputs
        holder = next((c for c in pane if "hp-editor" in c.classes), None)
        if holder is None:
            return
        for child in holder:
            if "hp-timeline-error" in child.classes and "hp-related" not in child.classes:
                child.set_visibility(False)
        scope, _, event_id = self._owner(form.key)
        event = form.value
        related = [p for p in problems if p.path is None]
        related += [
            p
            for p in self.problems
            if p.area == EVENT
            and p.event_id != event_id
            and p.scope in (scope, None)
            and _links_to(
                _root(cast(ConfigSet, self.shell.state.config), p.scope, EVENT, p.event_id),
                event.id,
            )
        ]
        for problem in related:
            with holder:
                note = box("hp-timeline-error hp-related")
                with note:
                    _link(problem.summary, partial(self.open, problem))
            note.move(holder, 2)
            self._placed[problem.location] = note
            self._notes.append(note)

    def _mark_places(self) -> None:
        pane = self.shell.inputs
        state = self.shell.state
        scopes = {p.scope or "Shared setup" for p in self.problems}
        events = {p.event_id for p in self.problems if p.scope in (state.selected, None)}
        for element in list(pane.descendants()):
            target = None
            if "hp-pick" in element.classes:
                labels = [c.text for c in element if isinstance(c, ui.label)]
                if labels and labels[0] in scopes:
                    target = element
            elif "hp-event" in element.classes:
                markers = getattr(element, "_markers", ())
                if any(m.removeprefix("event:") in events for m in markers):
                    target = next(iter(element))
            if target is not None:
                with target:
                    self._notes.append(text("Fix", "hp-badge hp-fix", "span"))
        for problem in self.problems:
            if problem.area == SCENARIO and problem.scope == state.selected:
                timeline = next((c for c in pane if "hp-timeline" in c.classes), None)
                if timeline is not None:
                    with timeline:
                        note = text(problem.summary, "hp-timeline-error")
                    note.move(timeline, 1)
                    self._placed[problem.location] = note
                    self._notes.append(note)

    def render_summary(self, banner: ui.element) -> None:
        """Draw the summary of problems in the banner."""
        banner.classes("hp-error hp-problems")
        count = len(self.problems)
        noun = "problem" if count == 1 else "problems"
        text(f"Fix {count} {noun} before running:")
        with box("hp-problem-list", "ul"):
            for index, problem in enumerate(self.problems):
                with box(tag="li"):
                    _link(problem.summary, partial(self.open, problem)).mark(f"problem:{index}")

    def open(self, problem: Problem) -> None:
        """Open the section and field that fix a problem."""
        shell, state = self.shell, self.shell.state
        from app.inputs import EVENTS, SETUP, show_shared_tab

        shell.show("inputs")
        state.selected = problem.scope
        if problem.scope is None:
            show_shared_tab(shell, EVENTS if problem.area == EVENT else SETUP)
        if problem.area == JOB:
            from app.inputs.job import open_job

            open_job(shell, problem.event_id)
        else:
            editor.open_event(shell, problem.event_id)
        if problem.area == PERIOD and problem.path is not None:
            target = period.field_of(shell, str(problem.path[0]))
            if target is not None:
                shell.root.client.run_javascript(_FOCUS % target.id)
                return
        key = _form_key(problem.scope, problem.area, problem.event_id)
        for form in self._forms():
            if form.key == key and problem.path in form._controls:
                control = form._controls[problem.path]
                panel = form._mixes.get(problem.path)
                target = panel.focus_target() if panel is not None else None
                shell.root.client.run_javascript(_FOCUS % (target or control.element).id)
                return
        note = self._placed.get(problem.location)
        if note is not None and not note.is_deleted:
            note.props("tabindex=-1")
            shell.root.client.run_javascript(_FOCUS_NOTE % note.id)
            return
        for child in shell.inputs:
            if "hp-timeline" in child.classes or "hp-editor" in child.classes:
                shell.root.client.run_javascript(_FOCUS_NOTE % child.id)
                return


_ENTRY_MESSAGES = frozenset({"Enter a number.", "Enter a whole number.", "Choose a month."})


def _entry(element: ui.element) -> ui.input | None:
    entries = [e for e in element.descendants() if isinstance(e, ui.input)]
    if len(entries) > 1:
        # A timing control holds a month and an offset, and only one applies at a time.
        return next((e for e in entries if _shown(e, element)), entries[0])
    return entries[0] if entries else None


def _shown(widget: ui.element, root: ui.element) -> bool:
    node: ui.element | None = widget
    while node is not None and node is not root:
        if not node.visible:
            return False
        node = node.parent_slot.parent if node.parent_slot is not None else None
    return True


def _link(label: str, action: Any) -> ui.label:
    return text(label, "hp-link", "button").on("click", action)


def _links_to(event: EventConfig[Any] | None, event_id: str) -> bool:
    """Return whether an event's timing links to another event."""
    if event is None:
        return False
    return any(
        isinstance(value, TimingReference) and value.event == event_id
        for _, _, value in _fields(event)
    )
