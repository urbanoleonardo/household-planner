"""The side-by-side comparison, grouped by the question each result answers."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

from nicegui import ui
from nicegui.events import ValueChangeEventArguments

from app.adapter import ScenarioResult
from app.outputs import (
    AFTER_END,
    GROUP_NOTES,
    STRESS_CASES,
    STRESS_TOPIC,
    Basis,
    Group,
    Output,
    group_heading,
    hidden_unpaid,
    housing_note,
    is_budget,
    is_home_check,
    is_price,
    stress_label,
    stress_money,
)
from app.results import compare, fold
from app.style import box, button, dot, text

if TYPE_CHECKING:
    from app.layout import Shell
    from app.state import AppState

EMPTY = "–"
_EXPANDED: WeakKeyDictionary[Shell, set[str]] = WeakKeyDictionary()
_OPTIONAL_KEYS = frozenset(
    {"remortgage_payment_p50", "ltv_within_threshold_pct", "could_not_buy_pct"}
)
_BREAKDOWN = frozenset({Group.PENSION_PERSON, Group.SAVINGS_ACCOUNT, Group.WEALTH_PERSON})
_BREAKDOWN_KEY = "results:breakdown"


def shown_keys(runs: Sequence[ScenarioResult]) -> frozenset[str]:
    """Return the outputs that have a value inside the run for at least one scenario."""
    outputs = [o for run in runs for o in run.outputs]
    return frozenset(o.key for o in outputs if o.value is not None) - hidden_unpaid(outputs)


def _hidden(runs: Sequence[ScenarioResult]) -> frozenset[str]:
    """Return the unpaid-balance rows left out because no future has a balance."""
    return hidden_unpaid(o for run in runs for o in run.outputs)


def _breakdown_count(run: ScenarioResult, runs: Sequence[ScenarioResult]) -> int:
    hidden = _hidden(runs)
    return sum(o.group in _BREAKDOWN and o.key not in hidden for o in run.outputs)


def format_value(output: Output) -> str:
    """Format an output as pounds or a percentage, or a dash when it is empty."""
    value = output.value
    if value is None:
        return EMPTY
    if output.basis is Basis.PERCENTAGE:
        return f"{value:.2f}%"
    sign = "-" if value < 0 else ""
    return f"{sign}£{abs(value):,.0f}"


def share_note(output: Output) -> str | None:
    """Return the savings-share percentage note, or `None` when the row has none."""
    if output.share_of_wealth is None:
        return None
    return f"{output.share_of_wealth:.2f}% of household total wealth"


def _shown(outputs: Sequence[Output]) -> bool:
    """Whether an output is present for at least one scenario."""
    return any(output.value is not None for output in outputs)


def row_label(outputs: Sequence[Output], check: int) -> str:
    """Return one label for a row across scenarios."""
    present = [o for o in outputs if o.value is not None or o.after_end] or list(outputs)
    labels = {output.label for output in present}
    if len(labels) == 1:
        return labels.pop()
    if is_budget(present[0].key):
        return f"Next-home budget (check {check})"
    if is_price(present[0].key):
        return f"New home price (check {check})"
    return "Chance cash runs below its warning level at some point"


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
.hp-group-note, .hp-group span.hp-group-note {
  position: static; display: inline; max-width: none; font-weight: 400;
  text-transform: none; letter-spacing: 0;
}
.hp-group span.hp-explain { display: block; margin-top: 2px; font-size: 12px; }
.hp-compare .hp-name { overflow-wrap: anywhere; }
.hp button.hp-inspect-name {
  display: inline; border: 0; padding: 0; background: none; color: var(--accent);
  font: inherit; font-weight: 650; text-align: left; cursor: pointer; min-height: 40px;
  overflow-wrap: anywhere;
}
.hp-compare .hp-ref { background: #f7f9fc; }
.hp-delta { display: block; font-size: 12px; font-weight: 400; color: var(--muted); }
.hp-delta.hp-better { color: #1d6b4f; }
.hp-delta.hp-worse { color: var(--err); }
.hp-delta.hp-late { white-space: normal; max-width: 110px; margin-left: auto; }
.hp-share {
  display: block; font-size: 12px; font-weight: 400; color: var(--muted);
  white-space: normal; max-width: 148px; margin-left: auto;
}
.hp-gap-lines { white-space: pre-line; }
.hp-ahead-line { margin: 0; overflow-wrap: anywhere; max-width: 100%; font-size: 14px; }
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
  .hp-scenario-head > span:not(.hp-dot):not(.hp-badge),
  .hp-scenario-head > button.hp-inspect-name {
    flex: 1; min-width: 0; overflow-wrap: anywhere;
  }
  .hp-card-stress { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
  .hp-card-stress .hp-case-row {
    display: flex; justify-content: space-between; gap: 8px; align-items: baseline;
    min-width: 0; font-size: 13px;
  }
  .hp-card-stress .hp-case-row > span:first-child { min-width: 0; overflow-wrap: anywhere; }
  .hp-card-stress .hp-case-row > span:last-child {
    font-weight: 650; font-variant-numeric: tabular-nums; white-space: nowrap;
  }
  .hp-measures { display: flex; flex-direction: column; gap: 4px; }
  .hp-measures h4 {
    margin: 6px 0 0; font-size: 11px; font-weight: 650; line-height: 1.3; color: var(--muted);
    text-transform: uppercase; letter-spacing: .04em;
  }
  .hp-measures .hp-explain { font-size: 12px; color: var(--muted); }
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
  .hp-measures .hp-share { white-space: normal; }
}
.hp-table.hp-folded .hp-breakdown { display: none; }
.hp button.hp-breakdown-toggle {
  border: 0; padding: 0; background: none; color: var(--accent); font: inherit;
  font-weight: 650; text-align: left; cursor: pointer; min-height: 40px;
}
.hp-table tr.hp-toggle-row > td { background: var(--surface); position: static; }
@media (max-width: 400px) {
  .hp-measures .hp-share { max-width: 120px; }
  .hp-card-stress .hp-case-row { flex-wrap: wrap; }
  .hp-card-stress .hp-case-row > span:last-child { white-space: normal; }
}
"""


def _delta(output: Output, base: Output) -> None:
    """Draw an output's difference from the reference."""
    gap = compare.difference(output, base)
    better = compare.is_better(output, gap)
    tone = "" if better is None else "hp-better" if better else "hp-worse"
    text(compare.format_difference(output, gap), f"hp-delta {tone}")


def _heading(
    output: Output,
    tag: str,
    explain: bool,
    compared: bool,
    budgets: bool,
    housing: str | None = None,
) -> None:
    """Draw a group's heading, the note beside it, and its explanation."""
    heading, note = group_heading(output)
    with text(heading, tag=tag):
        text(f" ({note})", "hp-group-note", "span")
        explanation = _explanation(output.group, compared, budgets, housing) if explain else None
        if explanation and tag == "span":
            text(explanation, "hp-group-note hp-explain", "span")
    if explanation and tag != "span":
        text(explanation, "hp-explain")


def _explanation(
    group: Group, compared: bool, budgets: bool, housing: str | None = None
) -> str | None:
    if group is Group.RISKS:
        return compare.RATE_NOTE if compared else None
    if group is Group.HOUSING and not budgets:
        return None
    if group is Group.HOUSING and housing is not None:
        return housing
    return GROUP_NOTES.get(group)


def _housing_note(runs: Sequence[ScenarioResult]) -> str:
    """Return the housing note for the results on this page."""
    return housing_note(output for run in runs for output in run.outputs)


def _has_budgets(runs: tuple[ScenarioResult, ...]) -> bool:
    """Whether any scenario has a next-home budget check to show."""
    return any(
        is_budget(output.key) and output.value is not None for run in runs for output in run.outputs
    )


def _detail(output: Output) -> str:
    """Return what sets one scenario's output apart from its row."""
    if output.check_date is not None:
        return output.check_date
    return f"below £{output.threshold or 0:,.0f}"


_SHOW_INSPECT = """
setTimeout(() => {
  const inspect = document.querySelector('.hp-inspect');
  if (!inspect) return;
  const top = document.querySelector('.hp-top')?.offsetHeight || 0;
  window.scrollTo(0, Math.max(0, inspect.getBoundingClientRect().top + window.scrollY - top - 8));
}, 50)
"""


def _inspect(shell: Shell, name: str) -> None:
    """Open one scenario's results and bring its heading into view."""
    from app.results import inspect

    inspect.open_scenario(shell, name)
    shell.refresh_results()
    shell.root.client.run_javascript(_SHOW_INSPECT)


def _name_button(shell: Shell, run: ScenarioResult, marker: str) -> None:
    """Draw a scenario name that opens its inspect view."""
    name = text(run.name, "hp-inspect-name", "button").on(
        "click", lambda: _inspect(shell, run.name)
    )
    name.props(f'aria-label="Inspect {run.name}"')
    name.mark(marker)


def _breakdown_toggle(state: AppState, element: ui.element, count: int) -> None:
    """Draw the control that shows or hides the per-person and per-account rows."""

    def sync() -> None:
        shown = state.open_sections.get(_BREAKDOWN_KEY, False)
        if shown:
            element.classes(remove="hp-folded")
        else:
            element.classes("hp-folded")
        toggle.set_text(
            "▾ Hide breakdown by person and account"
            if shown
            else f"▸ Show breakdown by person and account ({count} rows)"
        )
        toggle.props(f"aria-expanded={'true' if shown else 'false'}")

    def flip() -> None:
        state.open_sections[_BREAKDOWN_KEY] = not state.open_sections.get(_BREAKDOWN_KEY, False)
        sync()

    toggle = text("", "hp-breakdown-toggle", "button").on("click", flip).mark("breakdown")
    sync()


def _table(shell: Shell, base: ScenarioResult) -> None:
    """Draw the desktop table with one column per scenario."""
    state = shell.state
    runs = state.results
    grid = box("hp-table-wrap").props("tabindex=0")
    with grid:
        element = box("hp-table", "table")
    count = _breakdown_count(base, runs)
    hidden = _hidden(runs)
    with element:
        with box(tag="thead"), box(tag="tr"):
            text("Measure", tag="th")
            for run in runs:
                classes = "hp-name hp-ref" if run is base else "hp-name"
                with box(classes, "th").props("scope=col"):
                    dot(state.color(run.name))
                    _name_button(shell, run, f"inspect:{run.name}")
                    if run is base:
                        text("Reference", "hp-delta")
        with box(tag="tbody"):
            group = None
            check = 0
            rows = zip(*(run.outputs for run in runs), strict=True)
            for outputs, base_output in zip(rows, base.outputs, strict=True):
                first = outputs[0]
                if first.key in hidden:
                    continue
                if (is_home_check(first.key) or first.key in _OPTIONAL_KEYS) and not _shown(
                    outputs
                ):
                    continue
                extra = " hp-breakdown" if first.group in _BREAKDOWN else ""
                if extra and group not in _BREAKDOWN:
                    with (
                        box("hp-toggle-row", "tr"),
                        box(tag="td").props(f"colspan={len(runs) + 1}"),
                    ):
                        _breakdown_toggle(state, element, count)
                if first.group is not group:
                    group = first.group
                    with (
                        box(f"hp-group{extra}", "tr"),
                        box(tag="th").props(f"colspan={len(runs) + 1}"),
                    ):
                        _heading(
                            first,
                            "span",
                            True,
                            len(runs) > 1,
                            _has_budgets(runs),
                            _housing_note(runs),
                        )
                check += is_budget(first.key)
                label = row_label(outputs, check)
                with box(extra.strip(), "tr"):
                    text(label, tag="th").props("scope=row")
                    for run, output in zip(runs, outputs, strict=True):
                        classes = "hp-ref" if run is base else ""
                        with text(format_value(output), classes, "td"):
                            note = share_note(output)
                            if note is not None:
                                text(note, "hp-share")
                            if (output.value is not None or output.after_end) and (
                                output.label != label
                            ):
                                text(_detail(output), "hp-muted")
                            if output.after_end:
                                text(AFTER_END, "hp-delta hp-late")
                            elif run is not base:
                                _delta(output, base_output)


def _card_label(output: Output, runs: Sequence[ScenarioResult], check: int) -> str:
    """Return the table's label for a card measure, dating a shared budget check."""
    if not is_home_check(output.key) or output.check_date is not None:
        return output.label
    outputs = tuple(
        next(item for item in result.outputs if item.key == output.key) for result in runs
    )
    return row_label(outputs, check)


def full_measures(
    run: ScenarioResult,
    base: ScenarioResult,
    shown: frozenset[str],
    runs: Sequence[ScenarioResult],
    state: AppState,
) -> None:
    """Draw every shown measure of one scenario, with the breakdown folded below."""
    _measures(run, base, True, True, shown, runs, breakdown=False)
    count = _breakdown_count(run, runs)
    if count:
        label = f"Breakdown by person and account ({count} rows)"
        with fold.fold(state, "inspect-breakdown", label).body:
            _measures(run, base, True, True, shown, runs, breakdown=True)


def _measures(
    run: ScenarioResult,
    base: ScenarioResult,
    expanded: bool,
    explain: bool,
    shown: frozenset[str],
    runs: Sequence[ScenarioResult],
    breakdown: bool | None = None,
) -> None:
    """Draw a card's main or full measures under their group headings."""
    group = None
    measures: ui.element | None = None
    check = 0
    hidden = _hidden(runs)
    for output, base_output in zip(run.outputs, base.outputs, strict=True):
        if output.key in hidden:
            continue
        if (is_home_check(output.key) or output.key in _OPTIONAL_KEYS) and output.key not in shown:
            continue
        check += is_budget(output.key)
        if not expanded and output.key not in compare.MAIN_MEASURES:
            continue
        if breakdown is not None and (output.group in _BREAKDOWN) is not breakdown:
            continue
        if output.group is not group or measures is None:
            group = output.group
            budgets = any(key.startswith("home_budget_") for key in shown)
            _heading(output, "h4", explain, run is not base, budgets, _housing_note(runs))
            measures = box(tag="dl")
        with measures:
            text(_card_label(output, runs, check), tag="dt")
            with text(format_value(output), tag="dd"):
                note = share_note(output)
                if note is not None:
                    text(note, "hp-share")
                if output.after_end:
                    text(AFTER_END, "hp-delta hp-late")
                elif run is not base:
                    _delta(output, base_output)
                    if output.check_month is not None and base_output.check_month not in (
                        None,
                        output.check_month,
                    ):
                        text(f"vs {base_output.check_date}", "hp-delta")


def _card_stress(shell: Shell, run: ScenarioResult) -> None:
    """Repeat the finished named stress-case figures on a phone card."""
    section = box("hp-card-stress").mark(f"card-stress:{run.name}")

    def draw() -> None:
        outcomes = {item.case: item for item in shell.state.stress if item.scenario == run.name}
        section.clear()
        section.set_visibility(bool(outcomes))
        if not outcomes:
            return
        with section:
            text(STRESS_TOPIC, "hp-topic")
            for case, _label, _about in STRESS_CASES:
                outcome = outcomes.get(case)
                if outcome is None:
                    continue
                with box("hp-case-row"):
                    text(stress_label(case), tag="span")
                    if outcome.end_wealth_p50 is None:
                        text("Did not finish", tag="span")
                    else:
                        text(stress_money(outcome.end_wealth_p50), tag="span")

    draw()
    shell.runner.on_stress_change(section, draw)


def _card(
    shell: Shell, run: ScenarioResult, base: ScenarioResult, expanded: set[str], notes: bool
) -> None:
    """Draw one scenario's mobile card."""
    state = shell.state
    with box("hp-scenario", "article").mark(f"card:{run.name}"):
        with box("hp-scenario-head"):
            dot(state.color(run.name))
            _name_button(shell, run, f"inspect-card:{run.name}")
            if run is base:
                text("Reference", "hp-badge", "span")
        _card_stress(shell, run)
        measures = box("hp-measures")

        def toggle() -> None:
            expanded.symmetric_difference_update({run.name})
            draw()

        more = button("", toggle, "hp-more").mark(f"more:{run.name}")

        def draw() -> None:
            is_open = run.name in expanded
            measures.clear()
            with measures:
                shown = shown_keys(state.results)
                _measures(run, base, is_open, notes or is_open, shown, state.results)
            more.set_text("Show fewer results" if is_open else "Show all results")
            more.props(f"aria-expanded={'true' if is_open else 'false'}")

        draw()


def _comparison(shell: Shell, expanded: set[str]) -> None:
    """Draw the explanation, the desktop table, and the mobile cards."""
    state = shell.state
    base = compare.reference(state)
    if len(state.results) == 1:
        text("Only one scenario has results. Run at least two scenarios to compare them.")
        text("Select a scenario to inspect it.", "hp-muted")
    else:
        text(f"{compare.color_note(base.name)} Select a scenario to inspect it.", "hp-muted")
    _table(shell, base)
    noted = next((run for run in state.results if run is not base), base)
    with box("hp-cards"):
        for run in state.results:
            _card(shell, run, base, expanded, run is noted)


def picker(state: AppState, on_change: Callable[[], None]) -> None:
    """Draw the picker that chooses the reference scenario."""

    def choose(event: ValueChangeEventArguments) -> None:
        compare.set_reference(state, event.value)
        on_change()

    ui.html(CSS, sanitize=False, tag="style")
    with box("hp-ref-pick"):
        text("Compare against", "hp-muted")
        select = ui.select(
            [run.name for run in state.results],
            value=compare.reference(state).name,
            on_change=choose,
        )
        select.props('outlined dense options-dense aria-label="Compare against"')
        select.mark("reference")
        if len(state.results) == 1:
            select.disable()


def render(shell: Shell) -> None:
    """Draw every output with its difference from the reference."""
    with box("hp-card"):
        text("Side by side", tag="h3")
        with box("hp-compare"):
            _comparison(shell, _EXPANDED.setdefault(shell, set()))
