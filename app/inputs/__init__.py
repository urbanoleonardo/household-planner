"""The inputs column."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

from nicegui import ui

from app.inputs import household, period, scenarios, timeline
from app.style import box, dot, text

if TYPE_CHECKING:
    from app.layout import Shell


def _period(shell: Shell) -> None:
    period.render(shell, lambda s: redraw_around(s, _period))


SECTIONS: list[Callable[[Shell], None]] = [
    scenarios.render,
    timeline.render,
    _period,
    household.render,
]
"""Builders of the sections shown below the scenario list for the selected scenario."""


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
    _DRAWN[shell] = [(section, _draw(shell, section)) for section in SECTIONS]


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
