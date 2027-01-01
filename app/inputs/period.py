"""Editing of the simulation period in Shared setup."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

from nicegui import ui

from app.inputs.form import CSS as FORM_CSS
from app.inputs.form import month_label
from app.inputs.household import _FOCUS_INPUT, _count_label, _remember
from app.style import box, button, text
from household_planner.calendar import Calendar, CalendarMonth, SimulationPeriod
from household_planner.config import (
    CURRENT_MONTH,
    MAX_SIMULATION_MONTHS,
    ConfigError,
    parse_start_month,
)

if TYPE_CHECKING:
    from app.layout import Shell

START, END = "start_month", "simulation_months"
LABELS = {START: "Start", END: "End"}
TITLE = "Simulation period"
NOTE = "Event dates move with the start, and the length stays the same."


@dataclass
class _Entries:
    """Unusable entries and drawn fields of the period controls."""

    baseline: Any
    invalid: dict[str, tuple[str, str]] = field(default_factory=dict)
    fields: dict[str, ui.element] = field(default_factory=dict)
    redraw: Callable[[], None] = lambda: None


_ENTRIES: WeakKeyDictionary[Any, _Entries] = WeakKeyDictionary()


def _entries(shell: Shell) -> _Entries:
    found = _ENTRIES.get(shell)
    if found is None or found.baseline is not shell.state.baseline:
        found = _ENTRIES[shell] = _Entries(shell.state.baseline)
    return found


def length_label(months: int) -> str:
    """Return a length such as `120 months`."""
    return "1 month" if months == 1 else f"{months} months"


def describe(period: SimulationPeriod) -> str:
    """Return a period such as `Jan 2030 to Dec 2039 · 120 months`."""
    return (
        f"{month_label(period.start)} to {month_label(period.end)} · {length_label(period.months)}"
    )


def _month(entered: str) -> CalendarMonth | None:
    try:
        return CalendarMonth(*parse_start_month(entered))
    except ConfigError:
        return None


def end_problem(period: SimulationPeriod, end: CalendarMonth) -> str | None:
    """Return why an end month cannot be used, or `None` if it can."""
    try:
        period.months_through(end)
    except ConfigError:
        calendar = Calendar(period.start)
        if calendar.offset_of(end) < 0:
            return f"Choose {month_label(period.start)} or later."
        latest = month_label(calendar.month_at(MAX_SIMULATION_MONTHS - 1))
        return f"Choose {latest} or earlier, at most {MAX_SIMULATION_MONTHS} months."
    return None


def problems(shell: Shell) -> dict[str, str]:
    """Return the problems of the period entries by config key."""
    return {key: message for key, (_, message) in _entries(shell).invalid.items()}


def clear(shell: Shell) -> None:
    """Drop unusable period entries."""
    _entries(shell).invalid.clear()


def set_length(shell: Shell, months: int) -> None:
    """Set the length of the simulation period and redraw the inputs."""
    state = shell.state
    config = state.config
    assert config is not None
    _entries(shell).invalid.pop(END, None)
    state.config = replace(config, household=replace(config.household, simulation_months=months))
    state.error = None
    shell.refresh_inputs()
    shell.refresh_banner()


def field_of(shell: Shell, key: str) -> ui.element | None:
    """Return the drawn field of a period entry."""
    element = _entries(shell).fields.get(key)
    return None if element is None or element.is_deleted else element


def render(shell: Shell, redraw: Callable[[Shell], None] | None = None) -> None:
    """Draw the simulation period controls of Shared setup, or a scenario's summary of it."""
    state = shell.state
    if state.config is None or state.baseline is None:
        return
    if state.selected is not None:
        with box("hp-card"):
            text(f"{TITLE}: {describe(state.period)}").mark("scenario-period")
            text(
                f"{state.selected} uses the simulation period and the household and market "
                "inputs of Shared setup.",
                "hp-muted",
            )
            button("Edit Shared setup", partial(shell.select, None))
        return
    if redraw is not None:
        _entries(shell).redraw = partial(redraw, shell)
    _Controls(shell)


class _Controls:
    """The period controls, which stay in place while they are edited."""

    def __init__(self, shell: Shell) -> None:
        self.shell = shell
        self.state = shell.state
        self.entries = _entries(shell)
        self._syncing = False
        self._parts: dict[str, tuple[ui.element, ui.label, ui.label]] = {}
        ui.add_css(FORM_CSS)
        with box("hp-form").mark("period"), box(tag="details") as details:
            with text(TITLE, tag="summary"):
                self._summary = text("", "hp-summary", "span")
                self._count = text("", "hp-count", "span")
            with box("hp-fields"):
                with self._field(START):
                    self._shown_start = text("", "hp-fixed")
                    self._start = self._input(START)
                    self._rolling = ui.checkbox(
                        "Use the current month", on_change=lambda e: self._toggle(e.value)
                    ).mark("current-month")
                self._finish(START)
                with self._field(END):
                    self._end = self._input(END)
                    text("The last simulated month.", "hp-muted")
                self._finish(END)
                with box("hp-field hp-wide"):
                    text("Length", "hp-label")
                    self._length = text("", "hp-fixed").mark("period-length")
                text(f"{NOTE} Shared by every scenario.", "hp-note")
        _remember(shell, "period", details, False)
        self._show()

    def _field(self, key: str) -> ui.element:
        element = self.entries.fields[key] = box(f"hp-field hp-period-{key}").mark(f"period:{key}")
        with element:
            text(LABELS[key], "hp-label").on("click", js_handler=_FOCUS_INPUT)
        return element

    def _finish(self, key: str) -> None:
        element = self.entries.fields[key]
        with element:
            problem = text("", "hp-problem").props("role=alert")
            undo = button("Reset", partial(self._reset, key)).classes(replace="hp-reset")
            undo.mark(f"reset:{key}")
            undo.props["aria-label"] = f"Reset {LABELS[key]}"
        self._parts[key] = (element, problem, undo)

    def _input(self, key: str) -> ui.input:
        entry = ui.input().props("outlined dense type=month").mark(key)
        entry.props["aria-label"] = LABELS[key]
        entry.on_value_change(lambda e: self._enter(key, e.value or ""))
        return entry

    def _household(self) -> Any:
        assert self.state.config is not None
        return self.state.config.household

    def _loaded(self) -> Any:
        assert self.state.baseline is not None
        return self.state.baseline.household

    def _enter(self, key: str, entered: str) -> None:
        if self._syncing:
            return
        period = self.state.period
        month = _month(entered)
        problem = "Choose a month." if month is None else None
        if key == END and month is not None:
            problem = end_problem(period, month)
        if problem is not None or month is None:
            self.entries.invalid[key] = (entered, problem or "Choose a month.")
            self._mark()
            self.shell.refresh_banner()
            return
        if key == START:
            self._apply(START, str(month))
        else:
            self._apply(END, period.months_through(month))

    def _toggle(self, on: bool | None) -> None:
        if not self._syncing:
            self._apply(START, CURRENT_MONTH if on else str(self.state.period.start))

    def _reset(self, key: str) -> None:
        self._apply(key, getattr(self._loaded(), key))

    def _apply(self, key: str, value: Any) -> None:
        """Store a period change and redraw the other inputs so every date follows it."""
        if key == START:
            self.entries.invalid.clear()
        else:
            self.entries.invalid.pop(END, None)
        config = self.state.config
        assert config is not None
        changed = getattr(config.household, key) != value
        if changed:
            self.state.config = replace(config, household=replace(config.household, **{key: value}))
            self.state.error = None
        self._show()
        if changed:
            self.entries.redraw()
        self.shell.refresh_banner()

    def _show(self) -> None:
        period = self.state.period
        rolling = self._household().start_month == CURRENT_MONTH
        invalid = self.entries.invalid
        self._syncing = True
        try:
            self._rolling.set_value(rolling)
            self._shown_start.set_text(month_label(period.start))
            self._shown_start.set_visibility(rolling)
            self._start.set_visibility(not rolling)
            for key, entry, month in (
                (START, self._start, period.start),
                (END, self._end, period.end),
            ):
                shown = invalid.get(key, (str(month), ""))[0]
                if entry.value != shown:
                    entry.set_value(shown)
        finally:
            self._syncing = False
        self._length.set_text(length_label(period.months))
        self._summary.set_text(f"{month_label(period.start)} to {month_label(period.end)}")
        self._mark()

    def _mark(self) -> None:
        household, loaded = self._household(), self._loaded()
        count = 0
        for key, (element, problem, undo) in self._parts.items():
            invalid = self.entries.invalid.get(key)
            edited = bool(invalid) or getattr(household, key) != getattr(loaded, key)
            count += edited
            problem.set_text(invalid[1] if invalid else "")
            undo.set_visibility(edited)
            for name, on in (("hp-edited", edited), ("hp-invalid", bool(invalid))):
                if on:
                    element.classes(name)
                else:
                    element.classes(remove=name)
        self._count.set_text(_count_label(count))
