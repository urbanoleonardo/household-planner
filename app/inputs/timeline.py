"""The timeline of life events for Shared setup and each scenario."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from nicegui import ui

from app.adapter import HORIZON_MONTHS
from app.inputs.fields import readable
from app.inputs.form import month_label
from app.style import box, text
from household_planner.calendar import Calendar, CalendarMonth
from household_planner.config import ConfigError, EventHousehold, parse_start_month
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, ResolvedEvent
from household_planner.events.scenario import resolve_scenarios
from household_planner.events.timing import resolve_timing

if TYPE_CHECKING:
    from app.layout import Shell

SHARED = "Shared"
OWN = "This scenario"
CHANGED = "Changed here"
COUNTRY = "country"
_AXIS_STEP = 24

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
.hp-event {
  border: 1px solid var(--line); border-radius: 9px; padding: 8px 10px; background: var(--surface);
  display: flex; flex-direction: column; gap: 4px; min-width: 0;
}
.hp-event-head { display: flex; align-items: center; gap: 8px; min-width: 0; }
.hp-icon {
  width: 26px; height: 24px; border-radius: 6px; background: var(--soft); flex: none;
  display: inline-flex; align-items: center; justify-content: center; font-size: 16px;
}
.hp-event-name { font-weight: 600; flex: 1; min-width: 0; overflow-wrap: anywhere; }
.hp-badge.hp-own { background: var(--accent-soft); color: var(--accent); }
.hp-badge.hp-changed { background: #fff4dc; color: #8a5a00; }
.hp-meta { font-size: 12.5px; color: var(--muted); overflow-wrap: anywhere; }
.hp-summary { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
@media (max-width: 860px) { .hp-summary { white-space: normal; } }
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


def _events(config: EventHousehold, scenario: str | None) -> tuple[EventConfig[Any], ...]:
    """Return the shared events or a scenario's events."""
    if scenario is None:
        return config.shared_events
    chosen = next(s for s in config.scenarios if s.name == scenario)
    only = replace(config, scenarios=(replace(chosen, overrides=()),))
    return resolve_scenarios(only)[0].events


def timeline_rows(
    config: EventHousehold, scenario: str | None, horizon: int = HORIZON_MONTHS
) -> tuple[TimelineRow, ...]:
    """Return the events of Shared setup or a scenario in timeline order.

    Args:
        config: The household inputs and events.
        scenario: Name of the scenario, or `None` for Shared setup.
        horizon: Number of simulated months.

    Returns:
        The scenario's own events, then changed shared events, then shared events, each by
        start month, and country last.

    Raises:
        ConfigError: If the events or their timing cannot be resolved.
    """
    events = _events(config, scenario)
    for event in events:
        if event.type not in REGISTRY:
            raise ConfigError(f"Unknown event type '{event.type}'.", scenario, event.id, "type")
    resolved = resolve_timing(
        events,
        horizon,
        scenario or "Shared setup",
        lambda event: REGISTRY.get(event.type).milestones(event),
    )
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


def summary(event: ResolvedEvent[Any], members: dict[str, str]) -> str:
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
            return f"Remortgage after {r.offset_months} months · target LTV {r.target_ltv:.2%}"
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


def milestones(event: ResolvedEvent[Any], horizon: int = HORIZON_MONTHS) -> dict[str, int]:
    """Return an event's milestones within the horizon, other than its start and end."""
    return {
        name: month
        for name, month in event.timing.milestones.items()
        if name not in ("start", "end") and 0 <= month <= horizon
    }


def _percent(month: int) -> float:
    return 100.0 * min(max(month, 0), HORIZON_MONTHS) / HORIZON_MONTHS


def _row(row: TimelineRow, calendar: Calendar, members: dict[str, str], badged: bool) -> None:
    """Draw one event."""
    event = row.event
    kind = _BADGES[row.badge] if badged else ""
    with box("hp-event").mark(f"event:{event.id}"):
        with box("hp-event-head"):
            with box("hp-icon", "span"):
                ui.icon(ICONS.get(event.type, "event"))
            text(event.name, "hp-event-name")
            if badged:
                text(row.badge, f"hp-badge {kind}", "span")
        text(f"{readable(event.type)} · {dates(event, calendar)}", "hp-meta")
        line = summary(event, members)
        text(line, "hp-meta hp-summary").props["title"] = line
        timing = event.timing
        end = HORIZON_MONTHS if timing.end is None else timing.end
        left = _percent(timing.start)
        with box("hp-track"):
            open_end = "hp-open" if end >= HORIZON_MONTHS else ""
            box(f"hp-span {kind} {open_end}").style(
                f"left: {left:.2f}%; width: {_percent(end) - left:.2f}%"
            )
            for name, month in milestones(event).items():
                tick = box("hp-tick").style(f"left: {_percent(month):.2f}%")
                label = f"{readable(name)}: {month_label(calendar.month_at(month))}"
                tick.props["title"] = label
                tick.props["aria-label"] = label


def render(shell: Shell) -> None:
    """Draw the timeline of the selected scenario or Shared setup."""
    state = shell.state
    if state.config is None or state.baseline is None:
        return
    current = state.config.household
    source = replace(current, household=state.baseline.household.household)
    calendar = Calendar(CalendarMonth(*parse_start_month(current.start_month)))
    members = {member.id: member.name for member in current.household.members}
    shared = state.selected is None
    ui.html(CSS, sanitize=False, tag="style")
    with box("hp-timeline"):
        text("Shared life events" if shared else "Life events", tag="h3")
        try:
            rows = timeline_rows(source, state.selected)
        except ConfigError as error:
            text(f"The timeline cannot be shown: {error}", "hp-timeline-error")
            return
        if not rows:
            text(
                "No life events yet. Add events such as a country and a job to the household "
                "config file and restart the app.",
                "hp-muted",
            )
            return
        with box("hp-axis").props("aria-hidden=true"):
            for month in range(0, HORIZON_MONTHS, _AXIS_STEP):
                year = str(calendar.month_at(month).year)
                text(year, tag="span").style(f"left: {_percent(month):.2f}%")
        for row in rows:
            _row(row, calendar, members, badged=not shared)
        if any(milestones(row.event) for row in rows):
            text("Dark ticks mark milestones, such as the end of childcare.", "hp-muted")
