"""The inputs column."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING

from nicegui import ui

from app.inputs import household, period, scenarios, timeline
from app.style import box, dot, text

if TYPE_CHECKING:
    from app.layout import Shell

SECTIONS: list[Callable[[Shell], None]] = [
    scenarios.render,
    timeline.render,
    period.render,
    household.render,
]
"""Builders of the sections shown below the scenario list for the selected scenario."""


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
    for section in SECTIONS:
        section(shell)
