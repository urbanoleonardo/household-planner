"""The control that sets an event's timing to a fixed month, a link, or until the end."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from nicegui import ui

from app.edits import Path, replace_at, value_at
from app.inputs.fields import END_FIELDS, MILESTONE_LABELS, readable
from app.inputs.form import month_label
from app.style import box, text
from household_planner.calendar import MONTHS_PER_YEAR, Calendar
from household_planner.config import ConfigError, EventHousehold
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, Month, Timing, TimingReference
from household_planner.events.child import IncomeCap
from household_planner.events.housing import NewHomeConfig
from household_planner.events.timing import resolve_timing

FIXED, LINKED, OPEN = "fixed", "linked", "open"
MODES = {FIXED: "Fixed month", LINKED: "Linked to an event", OPEN: "Until the end"}
_DIRECTIONS = {1: "after", -1: "before"}
_LINKED_FIELDS = END_FIELDS | {
    (Timing, "start"),
    (IncomeCap, "start"),
    (NewHomeConfig, "earlier_checks"),
}
_CYCLE = re.compile(r"timing cycle: (?P<chain>.*)\.$")
_BROKEN = re.compile(
    r"refers to (?:unknown event|the open-ended end of|unknown milestone '(?P<milestone>[^']*)' of)"
    r" '(?P<event>.*)'\.$"
)
_SELECT = "outlined dense options-dense"

CSS = """
.hp-timing { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.hp-timing-row, .hp-timing-link {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 190px), 1fr));
  gap: 8px; align-items: end; min-width: 0;
}
.hp-timing-link { grid-column: 1 / -1; }
.hp-timing-part { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.hp-timing-part > .hp-muted { font-size: 12px; }
.hp-timing-offset { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 8px; align-items: start; }
.hp-timing-result { font-size: 13px; font-weight: 600; overflow-wrap: anywhere; }
.hp-timing-result:empty { display: none; }
"""

Events = tuple[EventConfig[Any], ...]


def is_timing(root: Any, path: Path) -> bool:
    """Return whether a field of an event accepts a linked month."""
    if path and isinstance(path[-1], int):
        path = path[:-1]
    elif isinstance(value_at(root, path), tuple):
        return False
    if len(path) < 2 or not isinstance(path[-1], str):
        return False
    return (type(value_at(root, path[:-1])), path[-1]) in _LINKED_FIELDS


def milestone_label(name: str) -> str:
    """Return the label of a milestone."""
    return MILESTONE_LABELS.get(name, readable(name))


def event_names(*configs: EventHousehold) -> dict[str, str]:
    """Return the name of every event in some inputs. Later inputs win."""
    return {
        event.id: event.name
        for config in configs
        for event in (*config.shared_events, *(e for s in config.scenarios for e in s.events))
    }


def broken_link(message: str, names: Mapping[str, str]) -> str | None:
    """Explain in plain words why a link has no month, if `message` is such an error."""
    found = _BROKEN.search(message)
    if found is None:
        return None
    name = names.get(found["event"])
    if "unknown event" in found[0]:
        gone = f"{name} is no longer here" if name else "The linked event no longer exists"
        return f"{gone}. Choose another event or a fixed month."
    name = name or "The linked event"
    if found["milestone"] is not None:
        label = milestone_label(found["milestone"]).lower()
        return f"{name} has no '{label}' milestone. Choose another milestone or a fixed month."
    return f"{name} now runs until the end. Choose another milestone or a fixed month."


def describe_link(value: TimingReference, names: Mapping[str, str]) -> str:
    """Describe a linked timing with the linked event's name."""
    target = names.get(value.event, "a deleted event")
    offset = value.offset_months
    when = ""
    if offset:
        unit = "month" if abs(offset) == 1 else "months"
        when = f"{abs(offset)} {unit} {'after' if offset > 0 else 'before'} "
    return f"{when}{target}, {milestone_label(value.milestone).lower()}"


def _offsets(event: EventConfig[Any]) -> Mapping[str, int]:
    return REGISTRY.get(event.type).milestones(event) if event.type in REGISTRY else {}


def milestones_of(event: EventConfig[Any]) -> list[str]:
    """Return the milestones of an event that a link can use."""
    ends = [] if event.timing.end is None else ["end"]
    return ["start", *ends, *_offsets(event)]


def resolve_link(events: Events, value: Month | None, horizon: int) -> int | None:
    """Resolve one timing value with the engine, ignoring unrelated timing problems.

    Returns:
        The month, or `None` if the value is open or cannot be resolved.
    """
    if value is None or isinstance(value, int):
        return value
    by_id = {event.id: event for event in events}
    needed: dict[str, set[str]] = {}
    link: Month | None = value
    while isinstance(link, TimingReference):
        target = by_id.get(link.event)
        if target is None or link.milestone not in milestones_of(target):
            return None
        end = "end" if link.milestone == "end" else "start"
        seen = needed.setdefault(target.id, set())
        if end in seen:
            return None
        seen.add(end)
        link = getattr(target.timing, end)
    chain = []
    for event_id, ends in needed.items():
        event = by_id[event_id]
        start = event.timing.start if "start" in ends else 0
        stop = event.timing.end if "end" in ends else None
        chain.append(replace(event, timing=Timing(start, stop)))
    try:
        resolved = resolve_timing(chain, horizon, "", _offsets)
        return resolved.resolve_month(value, "", "")
    except ConfigError:
        return None


def cycle_through(
    events: Events, event: EventConfig[Any], path: Path, value: Month | None, horizon: int
) -> list[str] | None:
    """Return the names of the events in a cycle that a new timing value would close."""
    if path[0] != "timing" or not isinstance(value, TimingReference):
        return None
    changed = replace_at(event, path, value)
    # The engine resolves the first event's timing before it checks any range.
    pool = (changed, *(e for e in events if e.id != event.id))
    try:
        resolve_timing(pool, horizon, "", _offsets)
    except ConfigError as error:
        found = _CYCLE.search(str(error))
        if found is None:
            return None
        nodes = [node.rsplit(".", 1) for node in found["chain"].split(" -> ")]
        if [event.id, path[1]] not in nodes:
            return None
        names = {e.id: e.name for e in pool}
        return list(dict.fromkeys(names.get(i, i) for i, _ in nodes))
    return None


@dataclass(frozen=True)
class TimingContext:
    """What a timing control needs from the editor that holds it.

    Attributes:
        calendar: The calendar of the simulation.
        horizon: Number of simulated months.
        event: Returns the event being edited.
        events: Returns the events of the view, including the one being edited.
        elsewhere: Returns other scenarios' event lists that a shared edit also reaches.
        fallback: Returns the fixed month to offer when the value has none.
        enter: Applies a typed fixed month.
        apply: Stores a new value.
        flag: Shows or clears a problem with typed text.
        names: Names of events that may be missing from the view.
    """

    calendar: Calendar
    horizon: int
    event: Callable[[], EventConfig[Any]]
    events: Callable[[], Events]
    elsewhere: Callable[[], list[tuple[str, Events]]]
    fallback: Callable[[Path], int]
    enter: Callable[[Path, str], None]
    apply: Callable[[Path, Month | None], None]
    flag: Callable[[Path, str], None]
    names: Mapping[str, str] = field(default_factory=dict)

    def month(self, value: Month | None) -> int | None:
        """Return the resolved month of a value in this view."""
        return resolve_link(self.events(), value, self.horizon)

    def refusal(self, path: Path, value: Month | None) -> str | None:
        """Explain why a value would make a circular link, or return `None`."""
        if path[0] != "timing" or not isinstance(value, TimingReference):
            return None
        event = self.event()
        views: list[tuple[str | None, Events]] = [(None, self.events()), *self.elsewhere()]
        for where, events in views:
            names = cycle_through(events, event, path, value, self.horizon)
            if names is None:
                continue
            others = [name for name in names if name != event.name] or names
            place = "" if where is None else f" in {where}"
            verb = "depends" if len(others) == 1 else "depend"
            return (
                f"That would make a circular link{place}: {' and '.join(others)} already "
                f"{verb} on this timing. Choose another event or a fixed month."
            )
        return None


def _mode(value: Month | None) -> str:
    if value is None:
        return OPEN
    return LINKED if isinstance(value, TimingReference) else FIXED


class TimingControl:
    """One control for a fixed month, a link to an event's milestone, or an open end."""

    def __init__(
        self, context: TimingContext, path: Path, label: str, value: Month | None, is_end: bool
    ) -> None:
        self._context = context
        self._path = path
        self._is_end = is_end
        self._value = value
        self._syncing = False
        self._shown: tuple[str | None, set[str]] = (None, set())
        key = ".".join(map(str, path))
        modes = dict(MODES) if is_end else {FIXED: MODES[FIXED], LINKED: MODES[LINKED]}
        ui.add_css(CSS)
        self.element = box("hp-timing")
        with self.element:
            with box("hp-timing-row"):
                self._mode = self._select(modes, self._choose_mode, f"mode:{key}", label)
                self._month = ui.input().props("outlined dense type=month")
                self._month.props["aria-label"] = f"{label}, month"
                self._month.mark(f"month:{key}")
                self._month.on_value_change(lambda e: self._enter_month(e.value or ""))
                self._link = box("hp-timing-link")
                with self._link:
                    with box("hp-timing-part"):
                        text("Event", "hp-muted")
                        self._target = self._select(
                            {}, self._choose_target, f"link-event:{key}", f"{label}, event"
                        )
                    with box("hp-timing-part"):
                        text("Milestone", "hp-muted")
                        self._milestone = self._select(
                            {},
                            self._choose_milestone,
                            f"link-milestone:{key}",
                            f"{label}, milestone",
                        )
                    with box("hp-timing-part"):
                        text("Months before or after", "hp-muted")
                        with box("hp-timing-offset"):
                            self._offset = ui.input().props("outlined dense inputmode=numeric")
                            self._offset.props["aria-label"] = f"{label}, offset in months"
                            self._offset.mark(f"offset:{key}")
                            self._offset.on_value_change(
                                lambda e: self._enter_offset(e.value or "")
                            )
                            self._direction = self._select(
                                _DIRECTIONS,
                                self._choose_direction,
                                f"direction:{key}",
                                f"{label}, before or after",
                            )
            self._result = text("", "hp-timing-result").mark(f"resolved:{key}")
            self._refused = text("", "hp-problem").props("role=alert").mark(f"refused:{key}")
        self.show(value)

    def _select(
        self, options: Mapping[Any, str], choose: Callable[[Any], None], marker: str, label: str
    ) -> ui.select:
        def changed(e: Any) -> None:
            if not self._syncing and e.value is not None:
                choose(e.value)

        widget = ui.select(dict(options), on_change=changed).props(_SELECT).mark(marker)
        widget.props["aria-label"] = label
        return widget

    def show(self, value: Month | None) -> None:
        """Show a stored value in the control."""
        self._value = value
        mode = _mode(value)
        self._syncing = True
        try:
            self._mode.set_value(mode)
            self._month.set_visibility(mode == FIXED)
            self._link.set_visibility(mode == LINKED)
            if isinstance(value, int):
                self._month.set_value(str(self._context.calendar.month_at(value)))
            elif isinstance(value, TimingReference):
                self._show_link(value)
        finally:
            self._syncing = False
        self._refused.set_text("")
        self.refresh()

    def _show_link(self, value: TimingReference) -> None:
        targets = {e.id: e.name for e in self._targets()}
        target = next((e for e in self._context.events() if e.id == value.event), None)
        if value.event not in targets:
            known = self._context.names.get(value.event)
            missing = f"{known} (missing)" if known else "Deleted event"
            targets[value.event] = target.name if target else missing
        self._target.set_options(targets, value=value.event)
        names = milestones_of(target) if target else []
        options = {name: milestone_label(name) for name in names}
        options.setdefault(value.milestone, milestone_label(value.milestone))
        self._milestone.set_options(options, value=value.milestone)
        self._shown = (target.name if target else None, set(options))
        self._offset.set_value(str(abs(value.offset_months)))
        if value.offset_months or self._direction.value is None:
            self._direction.set_value(-1 if value.offset_months < 0 else 1)

    def refresh(self) -> None:
        """Update the resolved month after any timing changes."""
        value = self._value
        if not isinstance(value, TimingReference):
            self._result.set_text("")
            return
        target = next((e for e in self._context.events() if e.id == value.event), None)
        if target is not None and self._shown != (
            target.name,
            {*milestones_of(target), value.milestone},
        ):
            self._syncing = True
            try:
                self._show_link(value)
            finally:
                self._syncing = False
        month = self._context.month(value)
        if month is None:
            # A broken link has its own explanation beside the field.
            direct = target is None or value.milestone not in milestones_of(target)
            self._result.set_text("" if direct else "This link has no month yet.")
        else:
            self._result.set_text(f"Falls in {month_label(self._context.calendar.month_at(month))}")

    def _targets(self) -> list[EventConfig[Any]]:
        own = self._context.event().id
        events = [e for e in self._context.events() if e.type in REGISTRY]
        if self._path[0] == "timing":
            return [e for e in events if e.id != own]
        return sorted(events, key=lambda e: e.id != own)

    def _fixed(self) -> int:
        month = self._context.month(self._value)
        return self._context.fallback(self._path) if month is None else month

    def _fits(self, month: int) -> bool:
        """Return whether a month suits this field beside the timing around it."""
        event, path = self._context.event(), self._path
        if month < 0:
            return False
        if path[1] == "earlier_checks":
            start = self._context.month(event.timing.start)
            return start is None or month < start
        owner = event.timing if path[1] == "item_end" else value_at(event, path[:-1])
        if self._is_end:
            start = self._context.month(owner.start)
            return start is None or month > start
        end = self._context.month(owner.end)
        return end is None or month < end

    def _first_link(self) -> TimingReference | None:
        """Return the nearest usable milestone, or keep the current month if none suits."""
        wanted = self._fixed()
        events = self._context.events()
        found: list[tuple[int, str, str]] = []
        for target in self._targets():
            for name in milestones_of(target):
                link = TimingReference(target.id, name, 0)
                base = resolve_link(events, link, self._context.horizon)
                if base is not None and self._context.refusal(self._path, link) is None:
                    found.append((base, target.id, name))
        found.sort(key=lambda item: abs(item[0] - wanted))
        for base, event_id, name in found:
            if self._fits(base):
                return TimingReference(event_id, name, 0)
        if not found:
            return None
        base, event_id, name = found[0]
        return TimingReference(event_id, name, wanted - base)

    def refuse(self, message: str) -> None:
        """Keep the stored value and explain why a change was refused."""
        self.show(self._value)
        self._refused.set_text(message)

    def _commit(self, value: Month | None) -> None:
        problem = self._context.refusal(self._path, value)
        if problem is not None:
            self.refuse(problem)
            return
        self.show(value)
        self._context.apply(self._path, value)

    def _choose_mode(self, mode: str) -> None:
        if mode == OPEN:
            self._commit(None)
        elif mode == FIXED:
            self._commit(self._fixed())
        else:
            link = self._first_link()
            if link is not None:
                self._commit(link)
            elif self._targets():
                self.refuse(
                    "No event can be linked here. The others already depend on this timing "
                    "or have timing to fix."
                )
            else:
                self.refuse("Add another event first to link this timing to it.")

    def _choose_target(self, event_id: str) -> None:
        if not isinstance(self._value, TimingReference):
            return
        target = next(e for e in self._context.events() if e.id == event_id)
        names = milestones_of(target)
        if self._value.milestone in names:
            names.remove(self._value.milestone)
            names.insert(0, self._value.milestone)
        links = [replace(self._value, event=event_id, milestone=name) for name in names]
        usable = next((v for v in links if self._context.refusal(self._path, v) is None), links[0])
        self._commit(usable)

    def _choose_milestone(self, name: str) -> None:
        if isinstance(self._value, TimingReference):
            self._commit(replace(self._value, milestone=name))

    def _choose_direction(self, sign: int) -> None:
        if isinstance(self._value, TimingReference):
            self._commit(replace(self._value, offset_months=sign * abs(self._value.offset_months)))

    def _enter_month(self, entered: str) -> None:
        if not self._syncing and isinstance(self._value, int):
            self._refused.set_text("")
            self._context.enter(self._path, entered)
            stored = value_at(self._context.event(), self._path)
            if isinstance(stored, int):
                self._value = stored

    def _enter_offset(self, entered: str) -> None:
        if self._syncing or not isinstance(self._value, TimingReference):
            return
        entered = entered.strip()
        if not re.fullmatch(r"[0-9]{1,3}", entered):
            self._context.flag(self._path, "Enter a whole number.")
            return
        self._value = replace(self._value, offset_months=self._direction.value * int(entered))
        self._refused.set_text("")
        self._context.apply(self._path, self._value)
        self.refresh()


def default_month(start: int | None, is_end: bool, loaded: Any) -> int:
    """Return the fixed month offered for a value that has none."""
    if isinstance(loaded, int):
        return loaded
    return (start or 0) + (MONTHS_PER_YEAR if is_end else 0)
