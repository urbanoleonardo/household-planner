"""Form controls driven by the config dataclasses."""

from __future__ import annotations

import calendar as month_names
import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, is_dataclass, replace
from functools import partial
from typing import Any

from nicegui import ui

from app.inputs.fields import (
    COLLAPSED_GROUPS,
    END_FIELDS,
    JOB_DEPENDENTS,
    OTHER_GROUP,
    QUIET_UNITS,
    VARIATION_NOTE,
    FieldDef,
    Kind,
    dependent_defaults,
    field_def,
    field_names,
    is_visible,
    job_dependent_required,
    limit_problem,
    readable,
)
from app.style import box, text
from household_planner.calendar import MONTHS_PER_YEAR, Calendar, CalendarMonth
from household_planner.config import ConfigError, MemberConfig, parse_start_month
from household_planner.events.base import TimingReference
from household_planner.events.job import JobConfig

Path = tuple[str | int, ...]
"""The field names and tuple indexes leading to a value."""

CSS = """
.hp-form { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.hp-form details { border: 1px solid var(--line); border-radius: 9px; background: var(--surface); }
.hp-form summary {
  display: list-item; list-style: disclosure-closed inside; padding: 10px 12px;
  font-weight: 650; cursor: pointer; min-height: 40px;
}
.hp-form details[open] > summary { list-style-type: disclosure-open; }
.hp-fields {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 170px), 1fr));
  gap: 12px; padding: 0 12px 12px;
}
.hp-field { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.hp-field.hp-wide, .hp-sub, .hp-fields > details { grid-column: 1 / -1; }
.hp-sub { font-weight: 600; font-size: 14px; border-top: 1px solid var(--line); padding-top: 8px; }
.hp-label { font-size: 13px; font-weight: 600; overflow-wrap: anywhere; }
.hp-unit { color: var(--muted); font-weight: 400; }
.hp-optional { color: var(--muted); font-weight: 400; font-size: 12px; }
.hp-summary { margin-left: 8px; font-size: 12px; font-weight: 400; color: var(--muted); }
.hp-summary:empty { display: none; }
.hp button.hp-clear {
  align-self: flex-start; border: 0; background: none; color: var(--muted); font-weight: 600;
  font-size: 13px; padding: 4px 6px; min-height: 32px; cursor: pointer; text-decoration: underline;
}
.hp-field .q-field { width: 100%; }
.hp-field .q-field__control { min-height: 40px; }
.hp-field .q-select .q-field__native { white-space: normal; }
.hp-field .q-select .q-field__native > span { white-space: normal; overflow: visible; }
.hp-field .q-checkbox { min-height: 40px; }
.hp-problem { color: var(--err); font-size: 12px; }
.hp-problem:empty { display: none; }
.hp-invalid .q-field__control:before { border-color: var(--err) !important; }
.hp-fixed { padding: 9px 10px; background: var(--soft); border-radius: 6px; overflow-wrap: anywhere; }
@media (max-width: 860px) { .hp-fields { grid-template-columns: minmax(0, 1fr); } }
"""


_MONTH_PHRASES = {
    "Must be at least": "Must be in or after",
    "Must be at most": "Must be in or before",
}


def month_label(month: CalendarMonth) -> str:
    """Return a calendar month such as `Jan 2030`."""
    return f"{month_names.month_abbr[month.month]} {month.year}"


def _get(root: Any, path: Path) -> Any:
    """Return the value at a path."""
    for key in path:
        root = root[key] if isinstance(key, int) else getattr(root, key)
    return root


def _set(root: Any, path: Path, value: Any) -> Any:
    """Return a copy of `root` with the value at a path replaced."""
    if not path:
        return value
    key, rest = path[0], path[1:]
    if isinstance(key, int):
        items = list(root)
        items[key] = _set(items[key], rest, value)
        return tuple(items)
    return replace(root, **{key: _set(getattr(root, key), rest, value)})


class _EntryError(ValueError):
    """Typed text that cannot be used, with a message for the user."""


@dataclass
class _Control:
    """One rendered field."""

    path: Path
    definition: FieldDef
    element: ui.element
    problem: ui.label
    hint: ui.label | None = None


class Form:
    """Editable controls for one config dataclass.

    Args:
        value: The config object to edit.
        calendar: The calendar of the simulation.
        on_change: Called with the updated config object after each edit.
        members: Household members offered by member fields.
        event_start: Start month of the event holding `value`, used to show offsets as
            calendar months.

    Attributes:
        value: The current config object.
        problems: The problem of each invalid field, by path.
    """

    def __init__(
        self,
        value: Any,
        calendar: Calendar,
        *,
        on_change: Callable[[Any], None] | None = None,
        members: Iterable[MemberConfig] = (),
        event_start: int | None = None,
        summaries: Mapping[str, str] | None = None,
    ) -> None:
        self.value = value
        self.problems: dict[Path, str] = {}
        self._calendar = calendar
        self._on_change = on_change
        self._members = {member.id: member.name for member in members}
        self._event_start = event_start
        self._summaries = dict(summaries or {})
        self._summary_labels: dict[str, ui.label] = {}
        self._clears: dict[Path, ui.label] = {}
        self._optional_marks: dict[Path, ui.label] = {}
        self._controls: dict[Path, _Control] = {}
        self._groups: dict[str, list[tuple[Path, FieldDef, str, str]]] = {}
        self._group_elements: dict[str, tuple[ui.element, list[_Control]]] = {}
        self._collect(value, (), "", "")
        ui.add_css(CSS)
        with box("hp-form"):
            if not self._groups:
                text("There are no settings to edit here.", "hp-muted")
            for name, entries in self._groups.items():
                self._render_group(name, entries)
        self._refresh_visibility()

    def _collect(self, owner: Any, path: Path, group: str, heading: str) -> None:
        """Gather the fields of a config object into groups."""
        for name in field_names(owner):
            definition = field_def(owner, name)
            value = getattr(owner, name)
            target = definition.group or group or OTHER_GROUP
            here = (*path, name)
            if isinstance(value, TimingReference) or value is None:
                self._add(target, here, definition, definition.label, heading)
            elif is_dataclass(value):
                self._collect(value, here, target, heading)
            elif isinstance(value, tuple):
                if not value:
                    self._add(target, here, definition, definition.label, heading)
                for i, item in enumerate(value):
                    if is_dataclass(item) and not isinstance(item, TimingReference):
                        title = getattr(item, "name", None) or definition.items[-1].format(n=i + 1)
                        self._collect(item, (*here, i), target, title)
                    else:
                        self._add(target, (*here, i), definition, definition.item_label(i), heading)
            else:
                self._add(target, here, definition, definition.label, heading)

    def _add(self, group: str, path: Path, definition: FieldDef, label: str, heading: str) -> None:
        self._groups.setdefault(group, []).append((path, definition, label, heading))

    def _render_group(
        self, name: str, entries: list[tuple[Path, FieldDef, str, str]]
    ) -> list[_Control]:
        """Draw one collapsible group."""
        details = box(tag="details")
        if name not in COLLAPSED_GROUPS:
            details.props("open")
        controls: list[_Control] = []
        subgroups: dict[str, list[tuple[Path, FieldDef, str, str]]] = {}
        with details:
            with text(name, tag="summary"):
                self._summary_labels[name] = text(
                    self._summaries.get(name, ""), "hp-summary", "span"
                )
            with box("hp-fields"):
                current = ""
                for entry in entries:
                    path, definition, label, heading = entry
                    if definition.subgroup and definition.subgroup != name:
                        subgroups.setdefault(definition.subgroup, []).append(entry)
                        continue
                    if heading and heading != current:
                        text(heading, "hp-sub")
                    current = heading
                    controls.append(self._render_field(path, definition, label))
                for sub, members in subgroups.items():
                    controls += self._render_group(sub, members)
        self._controls |= {control.path: control for control in controls}
        self._group_elements[name] = (details, controls)
        return controls

    def _kind(self, definition: FieldDef) -> Kind:
        """Return the kind used to enter a field."""
        if definition.kind is Kind.OFFSET:
            return Kind.NUMBER if self._event_start is None else Kind.MONTH
        return definition.kind

    def _base(self, definition: FieldDef) -> int:
        """Return the month that a month field counts from."""
        return (self._event_start or 0) if definition.kind is Kind.OFFSET else 0

    def _unit(self, definition: FieldDef) -> str:
        if definition.kind is Kind.OFFSET and self._event_start is None:
            return "months after the event starts"
        return definition.unit or "entries"

    def _render_field(self, path: Path, definition: FieldDef, label: str) -> _Control:
        """Draw one field with its unit and problem."""
        value = _get(self.value, path)
        kind = self._kind(definition)
        unit = self._unit(definition)
        element = box("hp-field hp-wide" if kind is Kind.SWITCH else "hp-field")
        with element:
            with box("hp-label"):
                text(label, tag="span")
                if unit not in QUIET_UNITS:
                    text(f" ({unit})", "hp-unit", "span")
                if definition.optional:
                    self._optional_marks[path] = text(" optional", "hp-optional", "span")
            widget = self._widget(path, definition, kind, value)
            widget.mark(".".join(map(str, path)))
            widget.props["aria-label"] = label if unit in QUIET_UNITS else f"{label} ({unit})"
            if definition.variation:
                text(VARIATION_NOTE, "hp-muted")
            hint = (
                text("", "hp-muted") if kind is Kind.AGE and self._event_start is not None else None
            )
            problem = text("", "hp-problem").props("role=alert")
            if definition.optional and not definition.readonly:
                clear = text("Clear", "hp-clear", "button").on(
                    "click", lambda: self.edit(path, None)
                )
                clear.props["aria-label"] = f"Clear {label}"
                clear.mark(f"clear:{'.'.join(map(str, path))}")
                self._clears[path] = clear
        control = _Control(path, definition, element, problem, hint)
        self._check(control, value)
        return control

    def _widget(self, path: Path, definition: FieldDef, kind: Kind, value: Any) -> ui.element:
        """Create the control for a value."""
        if isinstance(value, TimingReference):
            milestone = readable(value.milestone).lower()
            link = f"Linked to {value.event}: {milestone} ({value.offset_months:+d} months)"
            return text(link, "hp-fixed")
        if value is None and not definition.optional:
            return text("Until the end" if kind is Kind.MONTH else "None", "hp-fixed")
        if value == ():
            return text("None", "hp-fixed")
        if definition.readonly or kind is Kind.SECTION:
            return text("None" if value is None else str(value), "hp-fixed")
        if kind is Kind.SWITCH:
            if definition.optional:
                flags: dict[Any, str] = {None: "None", True: "Yes", False: "No"}
                return ui.select(
                    flags, value=value, on_change=lambda e: self.edit(path, e.value)
                ).props("outlined dense options-dense")
            return ui.checkbox(
                "On", value=bool(value), on_change=lambda e: self.edit(path, bool(e.value))
            )
        options = self._options(definition, kind, value)
        if options is not None:
            return ui.select(
                options, value=value, on_change=lambda e: self.edit(path, e.value)
            ).props("outlined dense options-dense")
        shown = "" if value is None else self._show(definition, kind, value)
        entry = ui.input(value=shown, placeholder="None" if definition.optional else None).props(
            "outlined dense"
        )
        if kind is Kind.MONTH:
            entry.props("type=month")
        entry.on_value_change(lambda e: self.enter(path, e.value or ""))
        if kind in (Kind.RATE, Kind.GROWTH):
            entry.on("blur", partial(self._tidy, path, entry))
        return entry

    def _options(self, definition: FieldDef, kind: Kind, value: Any) -> dict[Any, str] | None:
        """Return the choices of a select field, or `None` for other fields."""
        options: Mapping[Any, str]
        if kind is Kind.CHOICE:
            options = dict(definition.choices)
        elif kind is Kind.MEMBER and self._members:
            options = self._members
        elif kind is Kind.MONTH_OF_YEAR:
            options = {
                i: month_names.month_name[self._calendar.month_at(i).month]
                for i in range(MONTHS_PER_YEAR)
            }
        else:
            return None
        return dict(options) if value in options else {**options, value: str(value)}

    def _show(self, definition: FieldDef, kind: Kind, value: Any) -> str:
        """Return the text shown for a value."""
        if kind is Kind.MONTH:
            return str(self._calendar.month_at(self._base(definition) + value))
        if kind is Kind.RATE:
            return f"{value * 100:.2f}"
        if kind is Kind.GROWTH:
            return f"{(value - 1) * 100:.2f}"
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value)

    def _tidy(self, path: Path, entry: ui.input) -> None:
        """Show a rate with two decimals once editing ends."""
        control = self._controls[path]
        current = _get(self.value, path)
        if current is None:
            return
        shown = self._show(control.definition, control.definition.kind, current)
        try:
            entered = float(entry.value or "")
        except ValueError:
            return
        if math.isfinite(entered) and entry.value != shown:
            entry.set_value(shown)

    def enter(self, path: Path, entered: str) -> None:
        """Apply text typed into a field."""
        control = self._controls[path]
        definition = control.definition
        kind = self._kind(definition)
        current = _get(self.value, path)
        if definition.optional and not entered.strip() and not self._end_field(path):
            self.edit(path, None)
            return
        if kind in (Kind.TEXT, Kind.MEMBER):
            self.edit(path, entered)
            return
        if current is not None and entered == self._show(definition, kind, current):
            self._check(control, current)
            return
        try:
            value = self._parse(path, definition, kind, current, entered.strip())
        except _EntryError as error:
            self._flag(control, str(error))
            return
        except ValueError:
            self._flag(control, "Enter a number.")
            return
        self.edit(path, value)

    def _parse(
        self, path: Path, definition: FieldDef, kind: Kind, current: Any, entered: str
    ) -> int | float:
        """Convert typed text into a config value."""
        if kind is Kind.MONTH:
            try:
                month = CalendarMonth(*parse_start_month(entered))
            except ConfigError:
                raise _EntryError("Choose a month.") from None
            return self._calendar.offset_of(month) - self._base(definition)
        number = float(entered.replace(",", ""))
        if not math.isfinite(number):
            raise _EntryError("Enter a number.")
        if kind is Kind.RATE:
            return round(round(number, 2) / 100, 4)
        if kind is Kind.GROWTH:
            return round(1 + round(number, 2) / 100, 4)
        if isinstance(current, int) or (current is None and self._integer(path, definition, kind)):
            if not number.is_integer():
                raise _EntryError("Enter a whole number.")
            return int(number)
        return number

    def _end_field(self, path: Path) -> bool:
        """Return whether a month field is an event or income-cap end."""
        if not path or path[-1] != "end":
            return False
        owner = _get(self.value, path[:-1]) if path[:-1] else self.value
        return (type(owner), "end") in END_FIELDS

    def _integer(self, path: Path, definition: FieldDef, kind: Kind) -> bool:
        """Return whether an empty optional field stores a whole number."""
        if kind in (Kind.AGE, Kind.MONTH, Kind.MONTH_OF_YEAR, Kind.OFFSET):
            return True
        name = str(path[-1])
        return name.endswith(("_months", "_years", "_weeks", "_of_year"))

    def edit(self, path: Path, value: Any) -> None:
        """Set a field's value and report the change."""
        control = self._controls[path]
        self._check(control, value)
        if _get(self.value, path) == value:
            return
        self.value = _set(self.value, path, value)
        self.value = self._sync_dependents(path)
        self._refresh_visibility()
        if self._on_change is not None:
            self._on_change(self.value)

    def _sync_dependents(self, path: Path) -> Any:
        """Fill or clear job settings that follow an optional field."""
        if not path or not isinstance(path[-1], str):
            return self.value
        owner = _get(self.value, path[:-1]) if path[:-1] else self.value
        if not isinstance(owner, JobConfig) or path[-1] not in JOB_DEPENDENTS:
            return self.value
        main = path[-1]
        filled = getattr(owner, main) is not None
        updates: dict[str, Any] = {}
        defaults = dependent_defaults(owner, main)
        for name in JOB_DEPENDENTS[main]:
            current = getattr(owner, name)
            if filled and current is None:
                updates[name] = defaults[name]
            elif not filled and current is not None:
                updates[name] = None
        if not updates:
            return self.value
        owner = replace(owner, **updates)
        root = _set(self.value, path[:-1], owner) if path[:-1] else owner
        for name, item in updates.items():
            dependent = (*path[:-1], name)
            control = self._controls.get(dependent)
            if control is not None:
                self._display_optional(dependent, item)
                self._check(control, item)
        return root

    def _display_optional(self, path: Path, value: Any) -> None:
        """Show an optional field after a dependent change."""
        control = self._controls.get(path)
        if control is None:
            return
        widget = list(control.element)[1]
        kind = self._kind(control.definition)
        if isinstance(widget, ui.input):
            widget.set_value("" if value is None else self._show(control.definition, kind, value))
        elif isinstance(widget, ui.select | ui.checkbox):
            widget.set_value(value)

    def _check(self, control: _Control, value: Any) -> None:
        """Flag a value outside its limits."""
        definition = control.definition
        if not self._applies(control.path):
            self._flag(control, None)
            return
        if control.hint is not None and self._event_start is not None and value is not None:
            month = self._calendar.month_at(self._event_start + value)
            control.hint.set_text(f"Falls in {month_label(month)}")
        if value is None or isinstance(value, bool) or not isinstance(value, int | float):
            if value is None and not definition.optional and definition.kind is not Kind.MONTH:
                self._flag(control, "Enter a value.")
                return
            self._flag(control, None)
            return
        broken = limit_problem(definition, value)
        if broken is None:
            self._flag(control, None)
            return
        phrase, limit = broken
        kind = self._kind(definition)
        if kind is Kind.MONTH:
            shown = month_label(self._calendar.month_at(self._base(definition) + int(limit)))
            phrase = _MONTH_PHRASES.get(phrase, phrase)
        elif kind is Kind.RATE:
            shown = f"{limit * 100:.2f}%"
        elif kind is Kind.GROWTH:
            shown = f"{(limit - 1) * 100:.2f}%"
        else:
            shown = f"{limit:g}"
        self._flag(control, f"{phrase} {shown}.")

    def _flag(self, control: _Control, problem: str | None) -> None:
        control.problem.set_text(problem or "")
        if problem is None:
            self.problems.pop(control.path, None)
            control.element.classes(remove="hp-invalid")
        else:
            self.problems[control.path] = problem
            control.element.classes("hp-invalid")

    def _applies(self, path: Path) -> bool:
        """Return whether a field and every section holding it apply."""
        owner = self.value
        for key in path:
            if isinstance(key, str) and not is_visible(field_def(owner, key), owner):
                return False
            owner = _get(owner, (key,))
        return True

    def _refresh_visibility(self) -> None:
        """Hide fields and groups that do not apply."""
        for details, controls in self._group_elements.values():
            shown = False
            for control in controls:
                applies = self._applies(control.path)
                control.element.set_visibility(applies)
                shown = shown or applies
            details.set_visibility(shown)
        for path, control in self._controls.items():
            try:
                current = _get(self.value, path)
            except (AttributeError, IndexError, KeyError, TypeError):
                continue
            widget = list(control.element)[1]
            if (
                current is None
                and control.definition.optional
                and isinstance(widget, ui.input)
                and widget.value
            ):
                widget.set_value("")
            required = False
            try:
                owner = _get(self.value, path[:-1]) if path[:-1] else self.value
                required = job_dependent_required(owner, str(path[-1]))
            except (AttributeError, IndexError, KeyError, TypeError):
                required = False
            mark = self._optional_marks.get(path)
            if mark is not None:
                mark.set_visibility(not required)
            clear = self._clears.get(path)
            if clear is not None:
                clear.set_visibility(current is not None and not required)
