"""The results table, grouped by money basis."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from app.outputs import BASIS_HEADINGS, Basis, Output
from app.style import box, dot, text

if TYPE_CHECKING:
    from app.layout import Shell

EMPTY = "–"


def format_value(output: Output) -> str:
    """Format an output as pounds or a percentage, or a dash when it is empty."""
    value = output.value
    if value is None:
        return EMPTY
    if output.basis is Basis.PERCENTAGE:
        return f"{value:.2f}%"
    sign = "-" if value < 0 else ""
    return f"{sign}£{abs(value):,.0f}"


def row_label(outputs: Sequence[Output], check: int) -> str:
    """Return one label for a row across scenarios."""
    present = [output for output in outputs if output.value is not None] or list(outputs)
    labels = {output.label for output in present}
    if len(labels) == 1:
        return labels.pop()
    return f"House budget (check {check})"


def render(shell: Shell) -> None:
    """Draw every output of every scenario under its basis heading."""
    state = shell.state
    runs = state.results
    with box("hp-card"):
        text("Side by side", tag="h3")
        text("Scroll sideways to see every scenario.", "hp-muted hp-hint")
        with box("hp-table-wrap").props("tabindex=0"), box("hp-table", "table"):
            with box(tag="thead"), box(tag="tr"):
                text("Measure", tag="th")
                for run in runs:
                    with box("hp-name", "th").props("scope=col"):
                        dot(state.color(run.name))
                        text(run.name, tag="span")
            with box(tag="tbody"):
                basis = None
                check = 0
                for outputs in zip(*(run.outputs for run in runs), strict=True):
                    first = outputs[0]
                    if first.basis is not basis:
                        basis = first.basis
                        with box("hp-group", "tr"), box(tag="th").props(f"colspan={len(runs) + 1}"):
                            text(BASIS_HEADINGS[basis], tag="span")
                    check += basis is Basis.MIXED
                    label = row_label(outputs, check)
                    with box(tag="tr"):
                        text(label, tag="th").props("scope=row")
                        for output in outputs:
                            with text(format_value(output), tag="td"):
                                if output.check_month is not None and output.label != label:
                                    text(f"month {output.check_month}", "hp-muted")
