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


def field_of(shell: Shell, key: str) -> ui.element | None:
    """Return the drawn field of a period entry."""
    element = _entries(shell).fields.get(key)
    return None if element is None or element.is_deleted else element


def _apply(shell: Shell, focus: str, **changes: Any) -> None:
    """Store a period change and redraw the inputs so every date follows it."""
    state = shell.state
    assert state.config is not None
    state.config = replace(state.config, household=replace(state.config.household, **changes))
    state.error = None
    shell.root.client.run_javascript(
        f"window.hpPeriodTop = document.querySelector('.hp-period-{focus}')"
        "?.getBoundingClientRect().top"
    )
    shell.refresh_inputs()
    shell.refresh_banner()
    shell.root.client.run_javascript(
        "setTimeout(() => {"
        f" const field = document.querySelector('.hp-period-{focus}');"
        " if (!field) return;"
        " if (window.hpPeriodTop != null)"
        " window.scrollBy(0, field.getBoundingClientRect().top - window.hpPeriodTop);"
        " const input = field.querySelector('input[type=month]') || field.querySelector('.q-checkbox');"
        " input?.focus({preventScroll: true});"
        "}, 30)"
    )


def _flag(shell: Shell, key: str, entered: str, message: str) -> None:
    _entries(shell).invalid[key] = (entered, message)
    shell.refresh_banner()


def _field(
    shell: Shell, key: str, edited: bool, reset: Callable[[], None], build: Callable[[], None]
) -> None:
    entries = _entries(shell)
    invalid = entries.invalid.get(key)
    classes = "hp-field hp-period-" + key
    if edited or invalid:
        classes += " hp-edited"
    if invalid:
        classes += " hp-invalid"
    element = entries.fields[key] = box(classes).mark(f"period:{key}")
    with element:
        text(LABELS[key], "hp-label").on("click", js_handler=_FOCUS_INPUT)
        build()
        text(invalid[1] if invalid else "", "hp-problem").props("role=alert")
        undo = button("Reset", reset).classes(replace="hp-reset").mark(f"reset:{key}")
        undo.props["aria-label"] = f"Reset {LABELS[key]}"
        undo.set_visibility(bool(edited or invalid))


def _input(key: str, value: str, on_change: Callable[[str], None]) -> ui.input:
    entry = ui.input(value=value).props("outlined dense type=month").mark(key)
    entry.props["aria-label"] = LABELS[key]
    entry.on_value_change(lambda e: on_change(e.value or ""))
    return entry


def _reject(shell: Shell, key: str, entered: str, message: str) -> None:
    """Show a problem beside a period field without redrawing it."""
    element = _entries(shell).fields[key]
    element.classes("hp-invalid hp-edited")
    for child in element:
        if "hp-problem" in child.classes:
            child.set_text(message)
        elif "hp-reset" in child.classes:
            child.set_visibility(True)
    _flag(shell, key, entered, message)


def render(shell: Shell) -> None:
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
    ui.add_css(FORM_CSS)
    entries = _entries(shell)
    household, loaded = state.config.household, state.baseline.household
    period = state.period
    rolling = household.start_month == CURRENT_MONTH

    def set_start(value: str) -> None:
        entries.invalid.clear()
        _apply(shell, START, start_month=value)

    def enter_start(entered: str) -> None:
        month = _month(entered)
        if month is None:
            _reject(shell, START, entered, "Choose a month.")
        elif str(month) != household.start_month or START in entries.invalid:
            set_start(str(month))

    def toggle(on: bool | None) -> None:
        set_start(CURRENT_MONTH if on else str(period.start))

    def set_end(months: int) -> None:
        entries.invalid.pop(END, None)
        _apply(shell, END, simulation_months=months)

    def enter_end(entered: str) -> None:
        month = _month(entered)
        problem = "Choose a month." if month is None else end_problem(period, month)
        if problem is not None or month is None:
            _reject(shell, END, entered, problem or "Choose a month.")
        elif month != period.end or END in entries.invalid:
            set_end(period.months_through(month))

    def start_controls() -> None:
        if rolling:
            text(month_label(period.start), "hp-fixed")
        else:
            shown = entries.invalid.get(START, (str(period.start), ""))[0]
            _input(START, shown, enter_start)
        choice = ui.checkbox(
            "Use the current month", value=rolling, on_change=lambda e: toggle(e.value)
        )
        choice.mark("current-month")

    def end_controls() -> None:
        shown = entries.invalid.get(END, (str(period.end), ""))[0]
        _input(END, shown, enter_end)
        text("The last simulated month.", "hp-muted")

    start_edited = household.start_month != loaded.start_month
    end_edited = household.simulation_months != loaded.simulation_months
    count = sum((start_edited or START in entries.invalid, end_edited or END in entries.invalid))
    with box("hp-form").mark("period"), box(tag="details") as details:
        with text(TITLE, tag="summary"):
            text(_count_label(count), "hp-count", "span")
        with box("hp-fields"):
            _field(
                shell, START, start_edited, partial(set_start, loaded.start_month), start_controls
            )
            _field(shell, END, end_edited, partial(set_end, loaded.simulation_months), end_controls)
            with box("hp-field hp-wide"):
                text("Length", "hp-label")
                text(length_label(period.months), "hp-fixed").mark("period-length")
            text(f"{NOTE} Shared by every scenario.", "hp-note")
    _remember(shell, "period", details, True)
