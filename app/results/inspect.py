"""Inspect one scenario's results, with differences from the reference."""

from __future__ import annotations

from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

from nicegui import ui

from app.adapter import ScenarioResult
from app.results import charts, compare, table
from app.style import box, button, dot, text

if TYPE_CHECKING:
    from app.layout import Shell

PAIRED_NOTE = "Total wealth in today's money, compared future by future."
GAP_NOTE = f"{PAIRED_NOTE} The gap can differ from the difference below."

_OPEN: WeakKeyDictionary[Shell, str] = WeakKeyDictionary()

CSS = """
.hp-inspect { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.hp-inspect > .hp-btn { align-self: flex-start; }
.hp-inspect > .hp-muted, .hp-inspect .hp-ahead-line { overflow-wrap: anywhere; }
.hp-inspect-head {
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px;
}
.hp-inspect-title { display: flex; align-items: center; gap: 8px; min-width: 0; }
.hp-inspect-title h3 { overflow-wrap: anywhere; }
.hp-inspect .hp-measures { display: flex; flex-direction: column; gap: 4px; }
.hp-inspect .hp-measures h4 {
  margin: 6px 0 0; font-size: 11px; font-weight: 650; line-height: 1.3; color: var(--muted);
  text-transform: uppercase; letter-spacing: .04em;
}
.hp-inspect .hp-measures .hp-explain { font-size: 12px; color: var(--muted); }
.hp-inspect .hp-measures dl {
  display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 6px 10px; margin: 0;
  font-size: 14px;
}
.hp-inspect .hp-measures dt { color: var(--muted); overflow-wrap: anywhere; }
.hp-inspect .hp-measures dd {
  margin: 0; text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums;
}
.hp-inspect .hp-measures .hp-share { white-space: normal; max-width: none; }
.hp-inspect .hp-measures .hp-share { max-width: 140px; }
"""


def current(shell: Shell) -> ScenarioResult | None:
    """Return the scenario being inspected, or `None` when the comparison is showing."""
    name = _OPEN.get(shell)
    if name is None:
        return None
    run = next((item for item in shell.state.results if item.name == name), None)
    if run is None:
        _OPEN.pop(shell, None)
    return run


def open_scenario(shell: Shell, name: str) -> None:
    """Show one scenario's results.

    Raises:
        ValueError: If no result has that name.
    """
    if name not in {run.name for run in shell.state.results}:
        raise ValueError(f"No results for scenario '{name}'.")
    _OPEN[shell] = name


def close(shell: Shell) -> None:
    """Return to the comparison."""
    _OPEN.pop(shell, None)


def _edit(shell: Shell, name: str) -> None:
    """Open this scenario's inputs."""
    shell.select(name)
    shell.show("inputs")


def render(shell: Shell) -> None:
    """Draw the inspected scenario's results with differences from the reference."""
    run = current(shell)
    if run is None:
        close(shell)
        return
    state = shell.state
    base = compare.reference(state)
    ui.html(table.CSS + CSS, sanitize=False, tag="style")

    def back() -> None:
        close(shell)
        shell.refresh_results()

    with box("hp-card hp-inspect").mark("inspect"):
        button("Back to comparison", back).mark("inspect-back")
        with box("hp-inspect-head"):
            with box("hp-inspect-title"):
                dot(state.color(run.name))
                text(run.name, tag="h3")
                if run is base:
                    text("Reference", "hp-badge", "span")
            button("Edit inputs", lambda: _edit(shell, run.name)).mark("inspect-edit")
        if run is base:
            text("This is the reference scenario.", "hp-muted")
        else:
            text(f"Differences are against {base.name}.", "hp-muted")
            text(compare.color_note(base.name), "hp-muted")
            gap = compare.paired_gap(run, base)
            text(compare.ahead_sentence(run, base, gap), "hp-ahead-line").mark(
                f"inspect-ahead:{run.name}"
            )
            if gap is not None and not compare.is_level(gap):
                text(compare.gap_sentence(gap), "hp-ahead-line hp-gap-lines").mark(
                    f"inspect-gap:{run.name}"
                )
                text(GAP_NOTE, "hp-muted")
            elif gap is not None:
                text(PAIRED_NOTE, "hp-muted")
        ui.html(charts.CSS, sanitize=False, tag="style")
        charts.render_assumptions(shell)
        shown = table.shown_keys(state.results)
        with box("hp-measures"):
            table.full_measures(run, base, shown, state.results, state)
        charts.render_late_housing(shell, run.name)
