"""The inputs column."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

from nicegui import ui

from app.inputs import household, job, period, scenarios, timeline
from app.style import box, button, dot, text

if TYPE_CHECKING:
    from app.layout import Shell


SETUP, EVENTS = "setup", "events"
_TABS: WeakKeyDictionary[Any, str] = WeakKeyDictionary()
"""The Shared setup tab of each shell: Starting setup or Shared events."""

CSS = """
.hp-setup-tabs { display: flex; gap: 6px; }
.hp-setup-tabs .hp-btn { flex: 1 1 0; min-width: 0; }
.hp-setup-tabs .hp-btn[aria-selected=true] {
  background: var(--accent-soft); border-color: var(--accent); color: var(--accent);
}
"""


def shared_tab(shell: Shell) -> str:
    """Return the open Shared setup tab."""
    return _TABS.get(shell, SETUP)


def show_shared_tab(shell: Shell, tab: str) -> None:
    """Open Starting setup or Shared events."""
    _TABS[shell] = EVENTS if tab == EVENTS else SETUP


def _period(shell: Shell) -> None:
    if job.is_open(shell):
        return
    if shell.state.selected is None and shared_tab(shell) != SETUP:
        return
    period.render(shell, lambda s: redraw_around(s, _period))


def _tabs(shell: Shell) -> None:
    """Draw the Starting setup and Shared events tabs."""
    if shell.state.selected is not None or shell.state.config is None:
        return
    ui.add_css(CSS)
    current = shared_tab(shell)
    count = len(shell.state.config.household.shared_events)
    with box("hp-setup-tabs").props("role=tablist"):
        for tab, label in ((SETUP, "Starting setup"), (EVENTS, f"Shared events ({count})")):
            choice = button(label, partial(_choose_tab, shell, tab))
            choice.props["role"] = "tab"
            choice.props["aria-selected"] = "true" if current == tab else "false"
            choice.mark(f"setup-tab:{tab}")


def _choose_tab(shell: Shell, tab: str) -> None:
    show_shared_tab(shell, tab)
    shell.refresh_inputs()


def _timeline(shell: Shell) -> None:
    if shell.state.selected is None and shared_tab(shell) != EVENTS:
        return
    timeline.render(shell)


def _household(shell: Shell) -> None:
    if shell.state.selected is None and shared_tab(shell) != SETUP:
        return
    household.render(shell)


def _market(shell: Shell) -> None:
    if job.is_open(shell):
        return
    if shell.state.selected is None and shared_tab(shell) == SETUP:
        household.render_market(shell)


def sections(shell: Shell) -> list[Callable[[Shell], None]]:
    """Return the input sections for the current selection and Shared setup tab."""
    if shell.state.selected is None:
        if shared_tab(shell) == EVENTS:
            return [scenarios.render, _tabs, _timeline]
        return [scenarios.render, _tabs, _household, _period, _market]
    return [scenarios.render, timeline.render, _period, household.render]


SECTIONS: list[Callable[[Shell], None]] = [
    scenarios.render,
    timeline.render,
    _period,
    household.render,
]
"""Builders of the sections shown below the scenario list for a scenario."""


_DRAWN: WeakKeyDictionary[Any, list[tuple[Callable[[Shell], None], list[ui.element]]]] = (
    WeakKeyDictionary()
)


def _pick(shell: Shell, name: str | None) -> None:
    """Create the entry that selects a scenario or Shared setup."""
    state = shell.state
    pressed = "true" if state.selected == name else "false"
    label = "Shared setup" if name is None else name
    entry = box("hp-pick", "button").props(f"aria-pressed={pressed}").mark(label)
    if name is None:
        entry.on("click", partial(shell.select, None))
    else:
        index = state.scenario_names.index(name)
        entry.on("click", lambda: shell.select(state.scenario_names[index]))
    with entry:
        dot(None if name is None else state.color(name))
        text(label, tag="span")
        if name is None:
            text("All scenarios", "hp-badge", "span")


def render(shell: Shell) -> None:
    """Draw the scenario list and the input sections."""
    state = shell.state
    text("Inputs", tag="h2")
    if state.config is None:
        text("Fix the config folder and restart the app.", "hp-muted")
        return
    scenarios.prepare(shell)
    ui.add_css(household.CSS)
    text("Choose what to edit", "hp-muted")
    with box("hp-list"):
        _pick(shell, None)
        for name in state.scenario_names:
            _pick(shell, name)
    scenarios.render_new(shell)
    if not SECTIONS:
        chosen = "Shared setup" if state.selected is None else state.selected
        text(f"{chosen} is selected. Editing inputs is not available yet.", "hp-muted")
    _DRAWN[shell] = [(section, _draw(shell, section)) for section in sections(shell)]


def _draw(shell: Shell, section: Callable[[Shell], None]) -> list[ui.element]:
    before = len(list(shell.inputs))
    section(shell)
    return list(shell.inputs)[before:]


def redraw_around(shell: Shell, kept: Callable[[Shell], None]) -> None:
    """Redraw every input section except `kept`, which stays in place."""
    pane = shell.inputs
    drawn = []
    for section, elements in _DRAWN[shell]:
        if section is kept or not elements:
            drawn.append((section, elements))
            continue
        index = list(pane).index(elements[0])
        for element in elements:
            element.delete()
        with pane:
            fresh = _draw(shell, section)
        for offset, element in enumerate(fresh):
            element.move(pane, target_index=index + offset)
        drawn.append((section, fresh))
    _DRAWN[shell] = drawn
    shell.runner.validation.attach()
