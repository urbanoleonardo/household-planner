"""The results column."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from nicegui import ui

from app.outputs import month_label
from app.results import charts, fold, inspect, monthly, summary, table
from app.style import box, text

if TYPE_CHECKING:
    from app.layout import Shell

SECTIONS: list[Callable[[Shell], None]] = [
    summary.render,
    charts.render_wealth,
    charts.render_stress_cases,
    monthly.render,
    table.render,
    charts.render_others,
]
"""Builders of the sections shown once a run has results."""


def futures_note(n_paths: int) -> str:
    """Return the line that says how many simulated futures each scenario used."""
    return f"Based on {n_paths:,} simulated futures per scenario"


def render(shell: Shell) -> None:
    """Draw the empty state or the result sections."""
    state = shell.state
    if state.config is None:
        text("Results", tag="h2")
        text("No inputs are loaded, so there is nothing to simulate.", "hp-muted")
        return
    if not state.results:
        count = len(state.scenario_names)
        with box("hp-card hp-empty"):
            if state.running:
                text("Running the simulation…", tag="h2")
                text("Results appear here when every scenario has finished.", "hp-muted")
            else:
                text("No results yet", tag="h2")
                noun = "scenario" if count == 1 else "scenarios"
                text(f"Run the simulation to compare {count} {noun}.", "hp-muted")
                shell.run_button()
                if state.fits.error:
                    text(
                        "This run cannot quote a wealth range until the saved fits are restored.",
                        "hp-muted",
                    )
        return
    period = state.results[0].period
    start, end = month_label(period.start), month_label(period.end)
    count = len(state.results)
    heading = (
        f"Results for 1 scenario from {start} to {end}"
        if count == 1
        else f"Comparing {count} scenarios from {start} to {end}"
    )
    with box("hp-compare-head"):
        with box():
            text(heading, tag="h2")
            note = text(futures_note(state.n_paths), "hp-muted")
            note.props["title"] = f"Seed {state.seed}"
        table.picker(state, lambda: draw())
    sections = box("hp-sections").style(
        "display: flex; flex-direction: column; gap: 12px; min-width: 0"
    )

    def draw() -> None:
        sections.clear()
        with sections:
            ui.html(fold.CSS, sanitize=False, tag="style")
            inspected = inspect.current(shell)
            if inspected is not None:
                inspect.render(shell)
                charts.render_stress_cases(shell, (inspected.name,))
                return
            for section in SECTIONS:
                section(shell)

    draw()
