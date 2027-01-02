"""The timeline of life events for Shared setup and each scenario."""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Any

from nicegui import ui

from app.inputs import editor, overrides
from app.inputs import events as event_actions
from app.inputs import shared as shared_events
from app.inputs.fields import event_label
from app.inputs.form import month_label
from app.style import box, text
from household_planner.calendar import MONTHS_PER_YEAR, Calendar
from household_planner.config import ConfigError, EventHousehold
from household_planner.events.base import ResolvedEvent, ResolvedTiming
from household_planner.events.child import ChildConfig
from household_planner.events.job import JobConfig
from household_planner.events.scenario import resolve_scenarios
from household_planner.events.spending_change import SpendingChangeConfig

if TYPE_CHECKING:
    from app.layout import Shell

SHARED = "Shared"
OWN = "This scenario"
CHANGED = "Changed here"
_AXIS_YEARS = (1, 2, 5, 10, 20)
_AXIS_LABELS = 5

ICONS = {
    "job": "work",
    "child": "child_care",
    "new_home": "home",
    "spending_change": "receipt_long",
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
        start month.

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
        rows.append(TimelineRow(_replaced_job(event, resolved.events), badge))
    rows.sort(
        key=lambda row: (
            (OWN, CHANGED, SHARED).index(row.badge),
            row.event.timing.start,
        )
    )
    return tuple(rows)


def _replaced_job(
    event: ResolvedEvent[Any], events: tuple[ResolvedEvent[Any], ...]
) -> ResolvedEvent[Any]:
    """End a New job's timeline bar when the same person's next job starts."""
    if event.type != "job" or not isinstance(event.config, JobConfig):
        return event
    later = [
        other.timing.start
        for other in events
        if other.type == "job"
        and isinstance(other.config, JobConfig)
        and other.config.member == event.config.member
        and other.timing.start > event.timing.start
    ]
    if not later:
        return event
    stop = min(later)
    end = event.timing.end
    if end is not None and end <= stop:
        return event
    timing = ResolvedTiming(event.timing.start, stop, event.timing.milestones)
    return ResolvedEvent(event.id, event.type, event.name, timing, event.config)


def _money(value: float) -> str:
    return f"£{value:,.0f}"


def summary(
    event: ResolvedEvent[Any],
    members: dict[str, str],
    calendar: Calendar | None = None,
    items: dict[str, str] | None = None,
) -> str:
    """Return a one-line summary of an event."""
    c = event.config
    match event.type:
        case "job":
            line = f"{members.get(c.member, c.member)} · {_money(c.base_salary_gbp)} a year"
            if c.sign_on_bonus_gbp:
                line += f" · {_money(c.sign_on_bonus_gbp)} sign-on"
            return line
        case "child":
            early, late = (
                _money(c.childcare_early_monthly_gbp),
                _money(c.childcare_late_monthly_gbp),
            )
            caps = ""
            if isinstance(c, ChildConfig):
                caps = (
                    " · income cap " + ", ".join(_money(cap.cap_gbp) for cap in c.income_caps)
                    if c.income_caps
                    else " · no income cap"
                )
            return f"Childcare {early}–{late} a month{caps}"
        case "new_home":
            today = getattr(c, "amount_basis", "today") == "today"
            basis = " in today's money" if today else ""
            return (
                f"Buys at {_money(c.price_gbp)}{basis}"
                f" · budget up to {_money(c.max_monthly_mortgage_gbp)} a month"
            )
        case "spending_change":
            return _spending_change_summary(c, items or {})
        case _:
            return event_label(event.type)


def _spending_change_summary(config: Any, items: dict[str, str]) -> str:
    """Return a one-line summary of a Spending change."""
    if not isinstance(config, SpendingChangeConfig):
        return event_label("spending_change")
    if config.action == "stop":
        return f"Stops {items.get(config.item, config.item)}"
    name = config.item_name if config.action == "add" else items.get(config.item, config.item)
    amount = "" if config.monthly_gbp is None else f" · {_money(config.monthly_gbp)} a month"
    verb = "Adds" if config.action == "add" else "Changes"
    return f"{verb} {name}{amount}"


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


def _known_ids(shell: Shell) -> set[str]:
    """Return the event ids of the loaded set."""
    baseline = shell.state.baseline
    if baseline is None:
        return set()
    household = baseline.household
    found = {event.id for event in household.shared_events}
    for scenario in household.scenarios:
        found.update(event.id for event in scenario.events)
    return found


def _head(event: Any, badge: str | None, new: bool = False) -> None:
    with box("hp-event-head"):
        with box("hp-icon", "span"):
            ui.icon(ICONS.get(event.type, "event"))
        text(event.name, "hp-event-name")
        if new:
            text("New", "hp-badge hp-own", "span")
        if badge is not None:
            text(badge, f"hp-badge {_BADGES[badge]}", "span")


def _item_names(shell: Shell) -> dict[str, str]:
    """Return spending-item names for the timeline currently shown."""
    state = shell.state
    if state.config is None:
        return {}
    household = state.config.household
    items = household.household.spending.items
    if state.selected is not None:
        chosen = next((s for s in household.scenarios if s.name == state.selected), None)
        if chosen is not None:
            try:
                (resolved,) = resolve_scenarios(
                    replace(household, scenarios=(chosen,)),
                    current_month=state.current_month,
                )
                items = resolved.household.spending.items
            except ConfigError:
                items = household.household.spending.items
    names = {item.id: item.name for item in items}
    for other in editor.known_events(household, state.selected):
        if (
            other.type == "spending_change"
            and isinstance(other.config, SpendingChangeConfig)
            and other.config.action == "add"
            and other.config.item_name
        ):
            names[other.config.item] = other.config.item_name
    return names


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
        _head(event, row.badge if badged else None, event.id not in _known_ids(shell))
        text(f"{event_label(event.type)} · {dates(event, calendar)}", "hp-meta")
        text(summary(event, members, calendar, _item_names(shell)), "hp-meta")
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
    differences = shared_events.render_differences(shell)
    _draw(shell)
    if differences is not None:
        overrides.render(shell, partial(shared_events.draw_differences, shell, differences))


def _draw(shell: Shell) -> None:
    """Draw the events of the selected scenario or Shared setup."""
    state = shell.state
    assert state.config is not None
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
                    _head(event, None, event.id not in _known_ids(shell))
                    text(f"{event_label(event.type)} · Open to check its timing", "hp-meta")
            shared_events.render_left_out(shell)
            return
        text("Each event changes the situation from its start month.", "hp-muted")
        if not rows:
            text("No life events yet. Add one to describe a change.", "hp-muted")
            shared_events.render_left_out(shell)
            return
        _axis(calendar, period.months)
        for row in rows:
            _row(shell, row, calendar, members, not shared, period.months)
        if any(
            row.event.timing.start < period.months and milestones(row.event, period.months)
            for row in rows
        ):
            text("Dark ticks mark milestones. Open an event to see their dates.", "hp-muted")
        shared_events.render_left_out(shell)
