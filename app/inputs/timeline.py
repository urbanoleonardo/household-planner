"""The timeline of life events for Shared setup and each scenario."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

from nicegui import ui

from app.inputs import editor
from app.inputs import events as event_actions
from app.inputs.fields import readable
from app.inputs.form import month_label
from app.style import box, text
from household_planner.calendar import MONTHS_PER_YEAR, Calendar
from household_planner.config import ConfigError, EventHousehold
from household_planner.events.base import ResolvedEvent

if TYPE_CHECKING:
    from app.layout import Shell

SHARED = "Shared"
OWN = "This scenario"
CHANGED = "Changed here"
COUNTRY = "country"
_AXIS_YEARS = (1, 2, 5, 10, 20)
_AXIS_LABELS = 5

ICONS = {
    "job": "work",
    "child": "child_care",
    "spending_goal": "savings",
    "housing": "home",
    COUNTRY: "public",
}
"""The icon of each event type."""

_BADGES = {SHARED: "", OWN: "hp-own", CHANGED: "hp-changed"}

CSS = """
.hp-timeline { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.hp-axis { position: relative; height: 16px; margin: 0 11px; font-size: 11px; color: var(--muted); }
.hp-axis > * { position: absolute; white-space: nowrap; }
.hp-axis > .hp-axis-end { right: 0; }
.hp-event.hp-late { border-style: dashed; background: var(--soft); }
.hp-event {
  border: 1px solid var(--line); border-radius: 9px; padding: 8px 10px; background: var(--surface);
  display: flex; flex-direction: column; gap: 4px; min-width: 0;
}
.hp-event[role=button] { cursor: pointer; }
.hp-event[role=button]:hover { border-color: #aeb8c5; }
.hp-event[role=button]:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.hp-event-head { display: flex; align-items: center; gap: 8px; min-width: 0; }
.hp-icon {
  width: 26px; height: 24px; border-radius: 6px; background: var(--soft); flex: none;
  display: inline-flex; align-items: center; justify-content: center; font-size: 16px;
}
.hp-event-name { font-weight: 600; flex: 1; min-width: 0; overflow-wrap: anywhere; }
.hp-badge.hp-own { background: var(--accent-soft); color: var(--accent); }
.hp-badge.hp-changed { background: #fff4dc; color: #8a5a00; }
.hp-meta { font-size: 12.5px; color: var(--muted); overflow-wrap: anywhere; }
.hp-track { position: relative; height: 8px; margin-top: 4px; background: var(--soft); border-radius: 99px; }
.hp-span { position: absolute; top: 0; bottom: 0; min-width: 4px; border-radius: 99px; background: #8b97a6; }
.hp-span.hp-own { background: var(--accent); }
.hp-span.hp-changed { background: #c98a1b; }
.hp-span.hp-open { border-top-right-radius: 0; border-bottom-right-radius: 0; }
.hp-tick {
  position: absolute; top: -3px; width: 3px; height: 14px; background: var(--ink);
  border-radius: 2px; transform: translateX(-50%);
}
.hp-timeline-error { background: var(--err-soft); color: var(--err); border-radius: 8px; padding: 9px 12px; font-size: 13px; overflow-wrap: anywhere; }
"""


@dataclass(frozen=True)
class TimelineRow:
    """One event on a timeline.

    Attributes:
        event: The event with its resolved timing.
        badge: `SHARED`, `OWN`, or `CHANGED`.
    """

    event: ResolvedEvent[Any]
    badge: str


def timeline_rows(
    config: EventHousehold, scenario: str | None, horizon: int | None = None
) -> tuple[TimelineRow, ...]:
    """Return the events of Shared setup or a scenario in timeline order.

    Args:
        config: The household inputs and events.
        scenario: Name of the scenario, or `None` for Shared setup.
        horizon: Number of simulated months. Defaults to the configured length.

    Returns:
        The scenario's own events, then changed shared events, then shared events, each by
        start month, and country last.

    Raises:
        ConfigError: If the events or their timing cannot be resolved.
    """
    months = config.simulation_months if horizon is None else horizon
    resolved = editor.resolve(editor.events_of(config, scenario), scenario, months)
    shared = {event.id for event in config.shared_events}
    own = set()
    if scenario is not None:
        own = {e.id for s in config.scenarios if s.name == scenario for e in s.events}
    rows = []
    for event in resolved.events:
        if event.id not in own:
            badge = SHARED
        else:
            badge = CHANGED if event.id in shared else OWN
        rows.append(TimelineRow(event, badge))
    rows.sort(
        key=lambda row: (
            row.event.type == COUNTRY,
            (OWN, CHANGED, SHARED).index(row.badge),
            row.event.timing.start,
        )
    )
    return tuple(rows)


def _money(value: float) -> str:
    return f"£{value:,.0f}"


def summary(
    event: ResolvedEvent[Any], members: dict[str, str], calendar: Calendar | None = None
) -> str:
    """Return a one-line summary of an event."""
    c = event.config
    match event.type:
        case "job":
            parts = [members.get(c.member, c.member), f"{_money(c.base_salary_gbp)}/yr"]
            if c.income_cap.enabled:
                parts.append(f"cap {_money(c.income_cap.cap_gbp)}")
            return " · ".join(parts)
        case "child":
            early, late = (
                _money(c.childcare_early_monthly_gbp),
                _money(c.childcare_late_monthly_gbp),
            )
            return f"Childcare {early} to {late}/mo"
        case "spending_goal":
            if c.kind == "reserve":
                return f"Save up to {_money(c.monthly_gbp)}/mo to {_money(c.target_gbp)}"
            return f"Spend {_money(c.monthly_gbp)}/mo"
        case "housing":
            r = c.remortgage
            when = f"after {r.offset_months} months"
            if calendar is not None:
                when = f"in {month_label(calendar.month_at(event.timing.milestones['remortgage']))}"
            return f"Remortgage {when} · target loan-to-value {r.target_ltv:.2%}"
        case "country":
            return f"{c.jurisdiction.upper()} tax and pension rules"
        case _:
            return readable(event.type)


def dates(event: ResolvedEvent[Any], calendar: Calendar) -> str:
    """Return the months an event is active."""
    start = month_label(calendar.month_at(event.timing.start))
    end = event.timing.end
    if end is None:
        return f"{start} onwards"
    last = month_label(calendar.month_at(end - 1))
    return start if end - 1 == event.timing.start else f"{start} to {last}"


def milestones(event: ResolvedEvent[Any], horizon: int) -> dict[str, int]:
    """Return an event's milestones within the horizon, other than its start and end."""
    return {
        name: month
        for name, month in event.timing.milestones.items()
        if name not in ("start", "end") and 0 <= month <= horizon
    }


def _percent(month: int, horizon: int) -> float:
    return 100.0 * min(max(month, 0), horizon) / horizon


def axis_labels(calendar: Calendar, horizon: int) -> list[tuple[int, str]]:
    """Return the months and labels of the timeline axis.

    Runs of two years or more label Januaries at a step that fits the length. Shorter runs
    label their first and last months.
    """
    if horizon < 2 * MONTHS_PER_YEAR:
        labels = [(0, month_label(calendar.start))]
        if horizon > 1:
            labels.append((horizon - 1, month_label(calendar.month_at(horizon - 1))))
        return labels
    first = (MONTHS_PER_YEAR + 1 - calendar.start.month) % MONTHS_PER_YEAR
    years = horizon / MONTHS_PER_YEAR
    step = next((y for y in _AXIS_YEARS if years / y <= _AXIS_LABELS), _AXIS_YEARS[-1])
    step *= MONTHS_PER_YEAR
    return [
        (month, str(calendar.month_at(month).year))
        for month in range(first, horizon - horizon // 20, step)
    ]


def _opener(shell: Shell, event_id: str, name: str) -> ui.element:
    """Create a row that opens an event's editor."""
    row = box("hp-event").mark(f"event:{event_id}").props("role=button tabindex=0")
    row.props["aria-label"] = f"Open {name}"
    action = partial(editor.open_event, shell, event_id)
    row.on("click", action)
    row.on("keydown.enter", action)
    row.on("keydown.space.prevent", action)
    return row


def _head(event: Any, badge: str | None) -> None:
    with box("hp-event-head"):
        with box("hp-icon", "span"):
            ui.icon(ICONS.get(event.type, "event"))
        text(event.name, "hp-event-name")
        if badge is not None:
            text(badge, f"hp-badge {_BADGES[badge]}", "span")


def _row(
    shell: Shell,
    row: TimelineRow,
    calendar: Calendar,
    members: dict[str, str],
    badged: bool,
    horizon: int,
) -> None:
    """Draw one event."""
    event = row.event
    kind = _BADGES[row.badge] if badged else ""
    timing = event.timing
    late = timing.start >= horizon
    with _opener(shell, event.id, event.name) as element:
        _head(event, row.badge if badged else None)
        text(f"{readable(event.type)} · {dates(event, calendar)}", "hp-meta")
        text(summary(event, members, calendar), "hp-meta")
        if late:
            element.classes("hp-late")
            text("After the simulation · no effect on results", "hp-meta").mark("after-end")
            return
        end = horizon if timing.end is None else timing.end
        left = _percent(timing.start, horizon)
        with box("hp-track"):
            open_end = "hp-open" if timing.end is None or timing.end > horizon else ""
            box(f"hp-span {kind} {open_end}").style(
                f"left: {left:.2f}%; width: {_percent(end, horizon) - left:.2f}%"
            )
            for name, month in milestones(event, horizon).items():
                tick = box("hp-tick").style(f"left: {_percent(month, horizon):.2f}%")
                label = f"{editor.milestone_label(name)}: {month_label(calendar.month_at(month))}"
                tick.props["title"] = label
                tick.props["aria-label"] = label


def _axis(calendar: Calendar, horizon: int) -> None:
    """Draw the labels of the timeline axis."""
    labels = axis_labels(calendar, horizon)
    with box("hp-axis").props("aria-hidden=true"):
        for index, (month, label) in enumerate(labels):
            if horizon < 2 * MONTHS_PER_YEAR and index == 1:
                text(label, "hp-axis-end", "span")
            else:
                text(label, tag="span").style(f"left: {_percent(month, horizon):.2f}%")


def render(shell: Shell) -> None:
    """Draw the timeline of the selected scenario or Shared setup, or an open event."""
    state = shell.state
    if state.config is None or state.baseline is None:
        return
    ui.html(CSS, sanitize=False, tag="style")
    if editor.render_open(shell):
        event_actions.decorate_editor(shell)
        return
    current = state.config.household
    source = editor.timing_source(state)
    period = state.period
    calendar = Calendar(period.start)
    members = {member.id: member.name for member in current.household.members}
    shared = state.selected is None
    with box("hp-timeline"):
        with box("hp-timeline-head"):
            text("Shared life events" if shared else "Life events", tag="h3")
            event_actions.render_add(shell, ICONS)
        try:
            rows = timeline_rows(source, state.selected)
        except ConfigError as error:
            events = editor.known_events(source, state.selected)
            text(
                f"The timeline cannot be shown. {editor.describe(error, events)}",
                "hp-timeline-error",
            )
            for event in events:
                with _opener(shell, event.id, event.name):
                    _head(event, None)
                    text(f"{readable(event.type)} · Open to check its timing", "hp-meta")
            return
        if not rows:
            text(
                "No life events yet. Use Add event to add a country and a job.",
                "hp-muted",
            )
            return
        _axis(calendar, period.months)
        for row in rows:
            _row(shell, row, calendar, members, not shared, period.months)
        if any(
            row.event.timing.start < period.months and milestones(row.event, period.months)
            for row in rows
        ):
            text("Dark ticks mark milestones. Open an event to see their dates.", "hp-muted")
