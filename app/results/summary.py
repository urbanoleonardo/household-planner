"""The decision summary at the top of the results."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

from nicegui import ui

from app.adapter import ScenarioResult, SkippedEvent
from app.outputs import month_label
from app.results import compare, fold
from app.style import box, button, dot, text
from household_planner.calendar import Calendar
from household_planner.config import MAX_SIMULATION_MONTHS

if TYPE_CHECKING:
    from app.layout import Shell

TOPIC = "Decision summary"
SINGLE_TITLE = "One scenario so far"
SINGLE_NOTE = "Include a second scenario in the next run to see how often one ends ahead."
MONTHS_AFTER = 12
"""Months simulated from the start of the latest skipped event when the run is extended."""

CSS = """
.hp-decision { overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
.hp-decision-rows {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(min(260px, 100%), 1fr));
  gap: 10px; min-width: 0;
}
.hp-decision-row {
  border: 1px solid var(--line); border-radius: 9px; padding: 10px 12px;
  display: flex; flex-direction: column; gap: 4px; min-width: 0; font-size: 14px;
}
.hp-decision-name { display: flex; align-items: center; gap: 8px; font-weight: 650; }
.hp-decision .hp-fold > summary { padding: 4px 0; min-height: 28px; font-size: 13px; }
@media (max-width: 860px) { .hp-decision .hp-fold > summary { min-height: 40px; padding: 10px 0; } }
.hp-decision-ahead { font-weight: 650; font-size: 16px; }
.hp-decision-gap, .hp-decision-buy { color: var(--muted); font-size: 13px; }
@media (max-width: 860px) {
  .hp-decision-rows { gap: 0; }
  .hp-decision-row {
    border: 0; border-top: 1px solid var(--line); border-radius: 0; padding: 8px 0; gap: 0;
  }
}
.hp-skipped {
  background: #fff4dc; color: #6f4800; border-radius: 8px; padding: 10px 12px;
  display: flex; flex-direction: column; gap: 6px; font-size: 14px; min-width: 0;
}
.hp-skipped ul { margin: 0; padding-left: 20px; list-style: disc; }
.hp-skipped .hp-btn { align-self: flex-start; }
"""


@dataclass(frozen=True)
class Skipped:
    """A skipped event and the scenarios that hold it."""

    event: SkippedEvent
    scenarios: tuple[str, ...]


def skipped_across(runs: Sequence[ScenarioResult]) -> tuple[Skipped, ...]:
    """Return each skipped event once, in date order, with the scenarios that hold it."""
    found: dict[SkippedEvent, list[str]] = {}
    for run in runs:
        for event in run.skipped:
            found.setdefault(event, []).append(run.name)
    ordered = sorted(found.items(), key=lambda item: item[0].start)
    return tuple(Skipped(event, tuple(names)) for event, names in ordered)


def extended_months(skipped: Sequence[Skipped]) -> int:
    """Return the run length that covers 12 months from the latest skipped event, capped."""
    starts = [item.event.start for item in skipped]
    latest = max([s for s in starts if s < MAX_SIMULATION_MONTHS] or starts)
    return min(latest + MONTHS_AFTER, MAX_SIMULATION_MONTHS)


def skipped_line(item: Skipped, calendar: Calendar, count: int) -> str:
    """Describe a skipped event, naming its scenarios when only some hold it."""
    line = f"{item.event.name} starts in {month_label(calendar.month_at(item.event.start))}"
    if len(item.scenarios) < count:
        line += f" ({', '.join(item.scenarios)})"
    return line


def buy_sentence(run: ScenarioResult) -> str | None:
    """Say how often the household could not buy, or `None` without a purchase in the run."""
    chance = run.result.could_not_buy_pct
    if chance is None:
        return None
    return f"Could not buy the new home in {chance:.2f}% of futures"


def unpaid_sentence(run: ScenarioResult, runs: Sequence[ScenarioResult]) -> str | None:
    """Say how often savings run out, or `None` when that happens in no scenario."""
    unpaid = run.result.unpaid
    if unpaid is None or not any(r.result.unpaid and r.result.unpaid.ever_pct for r in runs):
        return None
    return f"Savings ran out and spending went unpaid in {unpaid.ever_pct:.2f}% of futures"


def _has_risks(run: ScenarioResult, runs: Sequence[ScenarioResult]) -> bool:
    return buy_sentence(run) is not None or unpaid_sentence(run, runs) is not None


async def _extend(shell: Shell, months: int) -> None:
    """Lengthen the simulation period and run again."""
    from app.inputs import period

    state = shell.state
    if state.running or not shell.runner.included:
        return
    period.set_length(shell, max(months, state.period.months))
    await shell.start_run()


def _skipped(shell: Shell, runs: Sequence[ScenarioResult]) -> None:
    """Draw the warning about skipped events and the action that extends the run."""
    skipped = skipped_across(runs)
    if not skipped:
        return
    ran = runs[0].period
    calendar = Calendar(ran.start)
    noun = "1 event starts" if len(skipped) == 1 else f"{len(skipped)} events start"
    effect = "has" if len(skipped) == 1 else "have"
    months = extended_months(skipped)
    beyond = [item for item in skipped if item.event.start >= MAX_SIMULATION_MONTHS]
    with box("hp-skipped").mark("skipped"):
        text(
            f"{noun} after this run ends in {month_label(ran.end)} and {effect} no effect "
            "on these results",
            tag="strong",
        )
        with box(tag="ul"):
            for item in skipped:
                line = skipped_line(item, calendar, len(runs))
                if item in beyond:
                    line += f", past the {MAX_SIMULATION_MONTHS}-month limit, so it stays out"
                text(line, tag="li")
        reachable = [item.event.start for item in skipped if item not in beyond]
        if not reachable or months <= ran.months:
            return
        note = text("")
        action = button("", lambda: _extend(shell, months), "hp-primary").mark("extend-run")

        def sync() -> None:
            state = shell.state
            length = max(months, state.period.months)
            if length < max(reachable) + MONTHS_AFTER:
                note.set_text(f"A run lasts at most {MAX_SIMULATION_MONTHS} months.")
            else:
                note.set_text(f"Extending covers {MONTHS_AFTER} months from the latest start.")
            note.set_visibility(length <= months)
            end = month_label(Calendar(state.period.start).month_at(length - 1))
            action.set_text(f"Extend to {end} and run again")
            shell.runner.enable(action)

        sync()
        _FOLLOW[shell] = (action, sync)


_FOLLOW: WeakKeyDictionary[Shell, tuple[ui.element, Callable[[], None]]] = WeakKeyDictionary()


def follow_run_settings(shell: Shell) -> None:
    """Keep the extend action in step with the run settings."""
    held = _FOLLOW.get(shell)
    if held is not None and not held[0].is_deleted:
        held[1]()


def _row(shell: Shell, run: ScenarioResult, base: ScenarioResult) -> None:
    """Draw one scenario's win share, paired gap, and chance of not buying."""
    buy = buy_sentence(run)
    unpaid = unpaid_sentence(run, shell.state.results)
    if run is base and buy is None and unpaid is None:
        return
    with box("hp-decision-row").mark(f"summary:{run.name}"):
        with box("hp-decision-name"):
            dot(shell.state.color(run.name))
            text(run.name, tag="span")
            if run is base and len(shell.state.results) > 1:
                text("Reference", "hp-badge", "span")
        if run is not base:
            gap = compare.paired_gap(run, base)
            text(compare.ahead_sentence(run, base, gap), "hp-decision-ahead" if gap else "").mark(
                f"ahead:{run.name}"
            )
            if gap is not None and not compare.is_level(gap):
                text(compare.gap_sentence(gap), "hp-decision-gap hp-gap-lines").mark(
                    f"gap:{run.name}"
                )
        if buy is not None:
            text(buy, "hp-decision-buy").mark(f"summary-buy:{run.name}")
        if unpaid is not None:
            text(unpaid, "hp-decision-buy").mark(f"summary-unpaid:{run.name}")


def render(shell: Shell) -> None:
    """Draw the decision summary for the chosen reference."""
    state = shell.state
    runs = state.results
    base = compare.reference(state)
    others = [run for run in runs if run is not base]
    ui.html(CSS, sanitize=False, tag="style")
    with box("hp-card hp-decision").mark("summary"):
        text(TOPIC, "hp-topic")
        if others:
            text(f"Compared with {base.name}", tag="h3")
            if any(compare.can_pair(run, base) for run in others):
                text(compare.LEAD_NOTE, "hp-muted")
        else:
            text(SINGLE_TITLE, tag="h3")
            text(SINGLE_NOTE, "hp-muted")
        _skipped(shell, runs)
        rows = [*others, base] if _has_risks(base, runs) else others
        if rows:
            with box("hp-decision-rows"):
                for run in rows:
                    _row(shell, run, base)
        if any(compare.can_pair(run, base) for run in others):
            with fold.fold(state, "summary-help", "How to read this").body:
                text(f"{compare.AHEAD_NOTE} {compare.GAP_NOTE}", "hp-muted")
