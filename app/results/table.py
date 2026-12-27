"""The side-by-side comparison, grouped by money basis."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from nicegui import ui
from nicegui.events import ValueChangeEventArguments

from app.adapter import ScenarioResult
from app.outputs import BASIS_HEADINGS, Basis, Output
from app.results import compare
from app.style import box, button, dot, text

if TYPE_CHECKING:
    from app.layout import Shell
    from app.state import AppState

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


CSS = """
.hp-compare-head {
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px;
}
.hp-ref-pick { display: flex; align-items: center; gap: 10px; min-width: 0; max-width: 100%; }
.hp-ref-pick .q-field { width: 240px; max-width: 100%; background: var(--surface); }
.hp-ref-pick .q-field__control, .hp-ref-pick .q-field__native { min-height: 40px; }
.hp-compare { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.hp-compare > .hp-muted { overflow-wrap: anywhere; }
.hp-compare .hp-table-wrap { container-type: inline-size; }
.hp-compare .hp-group span { max-width: calc(100cqw - 20px); }
.hp-compare .hp-name { overflow-wrap: anywhere; }
.hp-compare .hp-ref { background: #f7f9fc; }
.hp-delta { display: block; font-size: 12px; font-weight: 400; color: var(--muted); }
.hp-delta.hp-better { color: #1d6b4f; }
.hp-delta.hp-worse { color: var(--err); }
.hp-cards { display: none; }
@media (max-width: 860px) {
  .hp-ref-pick { flex-direction: column; align-items: stretch; gap: 4px; width: 100%; }
  .hp-ref-pick .q-field { width: 100%; }
  .hp-compare .hp-table-wrap { display: none; }
  .hp-cards { display: flex; flex-direction: column; gap: 10px; }
  .hp-scenario {
    border: 1px solid var(--line); border-radius: 9px; padding: 10px 12px;
    display: flex; flex-direction: column; gap: 6px; min-width: 0;
  }
  .hp-scenario-head { display: flex; align-items: center; gap: 8px; font-weight: 650; }
  .hp-scenario-head > span:not(.hp-dot):not(.hp-badge) {
    flex: 1; min-width: 0; overflow-wrap: anywhere;
  }
  .hp-measures { display: flex; flex-direction: column; gap: 4px; }
  .hp-measures h4 {
    margin: 6px 0 0; font-size: 11px; font-weight: 650; line-height: 1.3; color: var(--muted);
    text-transform: uppercase; letter-spacing: .04em;
  }
  .hp-measures dl {
    display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 6px 10px; margin: 0;
    font-size: 14px;
  }
  .hp-measures dt { color: var(--muted); overflow-wrap: anywhere; }
  .hp-measures dd {
    margin: 0; text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums;
  }
  .hp button.hp-more {
    align-self: flex-start; border: 0; padding: 0; background: none; color: var(--accent);
    text-decoration: underline;
  }
}
"""


def _delta(output: Output, base: Output) -> None:
    """Draw an output's difference from the reference."""
    gap = compare.difference(output, base)
    better = compare.is_better(output, gap)
    tone = "" if better is None else "hp-better" if better else "hp-worse"
    text(compare.format_difference(output, gap), f"hp-delta {tone}")


def _table(state: AppState, base: ScenarioResult) -> None:
    """Draw the desktop table with one column per scenario."""
    runs = state.results
    with box("hp-table-wrap").props("tabindex=0"), box("hp-table", "table"):
        with box(tag="thead"), box(tag="tr"):
            text("Measure", tag="th")
            for run in runs:
                classes = "hp-name hp-ref" if run is base else "hp-name"
                with box(classes, "th").props("scope=col"):
                    dot(state.color(run.name))
                    text(run.name, tag="span")
                    if run is base:
                        text("Reference", "hp-delta")
        with box(tag="tbody"):
            basis = None
            check = 0
            rows = zip(*(run.outputs for run in runs), strict=True)
            for outputs, base_output in zip(rows, base.outputs, strict=True):
                first = outputs[0]
                if first.basis is not basis:
                    basis = first.basis
                    with box("hp-group", "tr"), box(tag="th").props(f"colspan={len(runs) + 1}"):
                        text(BASIS_HEADINGS[basis], tag="span")
                check += basis is Basis.MIXED
                label = row_label(outputs, check)
                with box(tag="tr"):
                    text(label, tag="th").props("scope=row")
                    for run, output in zip(runs, outputs, strict=True):
                        classes = "hp-ref" if run is base else ""
                        with text(format_value(output), classes, "td"):
                            if output.check_month is not None and output.label != label:
                                text(f"month {output.check_month}", "hp-muted")
                            if run is not base:
                                _delta(output, base_output)


def _measures(run: ScenarioResult, base: ScenarioResult, expanded: bool) -> None:
    """Draw a card's main or full measures under their basis headings."""
    basis = None
    measures: ui.element | None = None
    for output, base_output in zip(run.outputs, base.outputs, strict=True):
        if not expanded and output.key not in compare.MAIN_MEASURES:
            continue
        if output.basis is not basis or measures is None:
            basis = output.basis
            text(BASIS_HEADINGS[basis], tag="h4")
            measures = box(tag="dl")
        with measures:
            text(output.label, tag="dt")
            with text(format_value(output), tag="dd"):
                if run is not base:
                    _delta(output, base_output)
                    if output.check_month is not None and base_output.check_month not in (
                        None,
                        output.check_month,
                    ):
                        text(f"vs month {base_output.check_month}", "hp-delta")


def _card(state: AppState, run: ScenarioResult, base: ScenarioResult, expanded: set[str]) -> None:
    """Draw one scenario's mobile card."""
    with box("hp-scenario", "article").mark(f"card:{run.name}"):
        with box("hp-scenario-head"):
            dot(state.color(run.name))
            text(run.name, tag="span")
            if run is base:
                text("Reference", "hp-badge", "span")
        measures = box("hp-measures")

        def toggle() -> None:
            expanded.symmetric_difference_update({run.name})
            draw()

        more = button("", toggle, "hp-more").mark(f"more:{run.name}")

        def draw() -> None:
            is_open = run.name in expanded
            measures.clear()
            with measures:
                _measures(run, base, is_open)
            more.set_text("Main measures" if is_open else "All results")
            more.props(f"aria-expanded={'true' if is_open else 'false'}")

        draw()


def _comparison(state: AppState, expanded: set[str]) -> None:
    """Draw the explanation, the desktop table, and the mobile cards."""
    base = compare.reference(state)
    if len(state.results) == 1:
        text("Only one scenario has results. Run at least two scenarios to compare them.")
    else:
        text(f"Differences are against {base.name}. {compare.COLOR_NOTE}", "hp-muted")
        text(compare.RATE_NOTE, "hp-muted")
    _table(state, base)
    with box("hp-cards"):
        for run in state.results:
            _card(state, run, base, expanded)


def render(shell: Shell) -> None:
    """Draw the reference picker and every output with its difference from the reference."""
    state = shell.state
    expanded: set[str] = set()

    def choose(event: ValueChangeEventArguments) -> None:
        compare.set_reference(state, event.value)
        draw()

    with box("hp-card"):
        ui.html(CSS, sanitize=False, tag="style")
        with box("hp-compare-head"):
            text("Side by side", tag="h3")
            with box("hp-ref-pick"):
                text("Compare against", "hp-muted")
                picker = ui.select(
                    [run.name for run in state.results],
                    value=compare.reference(state).name,
                    on_change=choose,
                )
                picker.props('outlined dense options-dense aria-label="Compare against"')
                picker.mark("reference")
                if len(state.results) == 1:
                    picker.disable()
        body = box("hp-compare")

        def draw() -> None:
            body.clear()
            with body:
                _comparison(state, expanded)

        draw()
