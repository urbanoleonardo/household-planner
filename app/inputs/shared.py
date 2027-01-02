"""Changing or leaving out shared events in one scenario, and listing what differs."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields, is_dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Any

from nicegui import ui

from app.edits import Path, edited_paths, value_at
from app.inputs import editor
from app.inputs import events as actions
from app.inputs.fields import (
    END_FIELDS,
    QUIET_UNITS,
    SINGLE_EVENT_TYPES,
    FieldDef,
    Kind,
    event_label,
    field_def,
    readable,
)
from app.inputs.form import month_label
from app.inputs.timing import describe_link
from app.style import box, button, text
from household_planner.calendar import Calendar
from household_planner.config import ConfigError, EventHousehold, EventScenario
from household_planner.events.base import EventConfig, TimingReference
from household_planner.events.child import ChildConfig
from household_planner.events.scenario import resolve_scenarios
from household_planner.events.spending_change import SpendingChangeConfig

if TYPE_CHECKING:
    from app.layout import Shell

_SHOWN_CHANGES = 4
_OTHER = re.compile(r"event '(?P<other>[^']+)'")
_LEAVE = re.compile(r"resource 'leave:(?P<member>[^']+)'")
_CAP = re.compile(r"config\.income_caps\[(?P<index>\d+)\]")
_QUOTED = re.compile(r"'([^']+)'")

CSS = """
.hp-shared-box {
  display: flex; flex-direction: column; gap: 8px; border-radius: 9px; padding: 12px;
  background: var(--soft); font-size: 14px; overflow-wrap: anywhere;
}
.hp-shared-box.hp-changed { background: #fff4dc; }
.hp-shared-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.hp-differs {
  display: flex; flex-direction: column; gap: 6px; border: 1px solid var(--line);
  border-radius: 9px; padding: 10px 12px; background: var(--soft); font-size: 13.5px;
  overflow-wrap: anywhere;
}
.hp-differs ul { margin: 0; padding-left: 18px; display: flex; flex-direction: column; gap: 3px; }
.hp button.hp-differs-link {
  border: 0; background: none; padding: 0; color: var(--accent); font-weight: 600;
  text-decoration: underline; cursor: pointer; text-align: left;
}
.hp-left-out {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  border: 1px dashed #aeb8c5; border-radius: 9px; padding: 6px 10px; color: var(--muted);
  overflow-wrap: anywhere;
}
.hp-left-out .hp-btn { flex: none; white-space: nowrap; }
.hp h3.hp-left-out-title { margin-top: 8px; }
@media (max-width: 860px) {
  .hp-shared-actions .hp-btn { flex: 1 1 100%; }
  .hp button.hp-differs-link { min-height: 40px; }
}
"""


@dataclass(frozen=True)
class Conflict:
    """Why a shared event cannot be left out of a scenario.

    Attributes:
        message: What depends on the event.
        advice: What the user can do about it.
        opener: The dependent event to open, if any.
    """

    message: str
    advice: str
    opener: EventConfig[Any] | None = None


def scenario_of(config: EventHousehold, name: str) -> EventScenario:
    """Return the scenario with a given name."""
    return next(s for s in config.scenarios if s.name == name)


def with_scenario(config: EventHousehold, scenario: EventScenario) -> EventHousehold:
    """Return the inputs with one scenario replaced."""
    scenarios = tuple(scenario if s.name == scenario.name else s for s in config.scenarios)
    return replace(config, scenarios=scenarios)


def change_here(scenario: EventScenario, event: EventConfig[Any]) -> EventScenario:
    """Give a scenario its own copy of a shared event."""
    return replace(scenario, events=(*scenario.events, event))


def leave_out(scenario: EventScenario, event_id: str) -> EventScenario:
    """Leave a shared event out of a scenario, dropping any copy of it."""
    return replace(
        scenario,
        events=tuple(e for e in scenario.events if e.id != event_id),
        remove_events=(*scenario.remove_events, event_id),
    )


def use_shared(scenario: EventScenario, event_id: str) -> EventScenario:
    """Return a shared event in a scenario to its shared version."""
    return replace(
        scenario,
        events=tuple(e for e in scenario.events if e.id != event_id),
        remove_events=tuple(i for i in scenario.remove_events if i != event_id),
    )


def _engine_problem(config: EventHousehold, scenario: EventScenario) -> ConfigError | None:
    try:
        (resolved,) = resolve_scenarios(replace(config, scenarios=(scenario,)))
        resolved.view(resolved.simulation_months)
    except ConfigError as error:
        return error
    return None


def _new_problem(
    config: EventHousehold, before: EventScenario, after: EventScenario
) -> ConfigError | None:
    """Return the engine problem that a change introduces, if the scenario had none."""
    if _engine_problem(config, before) is not None:
        return None
    return _engine_problem(config, after)


def _links_to(value: Any, event_id: str) -> bool:
    return any(link.event == event_id for link in actions._links(value))


def _needs(event: EventConfig[Any], other: EventConfig[Any]) -> bool:
    """Return whether `event` depends on `other` through its timing or a spending item."""
    if _links_to(event.timing, other.id):
        return True
    mine, theirs = event.config, other.config
    if not isinstance(mine, ChildConfig) and _links_to(mine, other.id):
        return True
    return (
        isinstance(mine, SpendingChangeConfig)
        and isinstance(theirs, SpendingChangeConfig)
        and theirs.action == "add"
        and mine.action != "add"
        and mine.item == theirs.item
    )


def _caps_needing(event: EventConfig[Any], other: EventConfig[Any]) -> list[str]:
    """Return the members whose income caps in `event` are linked to `other`."""
    if not isinstance(event.config, ChildConfig):
        return []
    return [cap.member for cap in event.config.income_caps if _links_to(cap, other.id)]


def _drop_advice(config: EventHousehold, event: EventConfig[Any]) -> str:
    if any(e.id == event.id for e in config.shared_events):
        return f"Leave out {event.name} first."
    return f"Delete {event.name} first."


def _relink_advice(
    scenario: EventScenario, event: EventConfig[Any], what: str = "its timing", other: str = ""
) -> str:
    """Tell the user to change a dependent event's link, with another way out."""
    if any(e.id == event.id for e in scenario.events):
        return f"Change {what} in {event.name}{other} first."
    return f"Choose Change for this scenario in {event.name} and change {what}{other} first."


def item_names(config: EventHousehold, scenario: str | None = None) -> dict[str, str]:
    """Return the name of each spending item, including items that events add."""
    household = actions._household_for(config, scenario)
    names = {item.id: item.name for item in household.spending.items}
    for event in (*config.shared_events, *editor.known_events(config, scenario)):
        c = event.config
        if isinstance(c, SpendingChangeConfig) and c.action == "add" and c.item_name:
            names[c.item] = c.item_name
    return names


def _clash(
    error: ConfigError,
    subject: EventConfig[Any],
    other: EventConfig[Any] | None,
    events: dict[str, EventConfig[Any]],
    members: dict[str, str],
    items: dict[str, str],
) -> str | None:
    """Explain in plain words how `subject` clashes with `other`."""
    message = str(error)
    culprit = events.get(error.event_id or "")
    if culprit is None:
        return None
    if "starts before the add" in message:
        item = items.get(culprit.config.item, readable(culprit.config.item))
        return f"{culprit.name} would start before {item} is added."
    if "unknown spending item" in message:
        item = items.get(culprit.config.item, readable(culprit.config.item))
        return f"{culprit.name} needs the spending item {item}."
    if other is None:
        return None
    leave = _LEAVE.search(message)
    if leave:
        who = members.get(leave["member"], leave["member"])
        return f"Its parental leave for {who} would overlap {subject.name}."
    if "same month" in message and "same member" in message:
        who = members.get(culprit.config.member, culprit.config.member)
        return f"It starts a job for {who} in the same month as {subject.name}."
    if "same month" in message and "same item" in message:
        return f"It changes the same spending item in the same month as {subject.name}."
    cap = _CAP.search(error.key or "")
    if cap and isinstance(culprit.config, ChildConfig):
        member = culprit.config.income_caps[int(cap["index"])].member
        who = members.get(member, member)
        if "flat_salary" in message:
            return f"The income cap for {who} can't apply while a job uses flat salary."
        return f"Its income cap for {who} would overlap {subject.name}."
    if "overlaps" in message:
        return f"It would overlap {subject.name}."
    return None


def _explain_error(
    config: EventHousehold,
    after: EventScenario,
    subject: EventConfig[Any],
    error: ConfigError,
    fallback: str,
) -> Conflict:
    """Turn an engine error caused by changing `subject` into plain words and advice."""
    from app.inputs.validation import _detail, _located, readable_message

    error = _located(error)
    household = actions._household_for(with_scenario(config, after), after.name)
    members = {m.id: m.name for m in household.members}
    events = {e.id: e for e in editor.known_events(with_scenario(config, after), after.name)}
    events.setdefault(subject.id, subject)
    names = {i: e.name for i, e in events.items()}
    for m in household.members:
        names[f"members.{m.id}.current_job"] = f"{m.name}'s current job"
    found = _OTHER.search(str(error))
    pair = [i for i in (error.event_id, found["other"] if found else None) if i]
    other_id = next((i for i in pair if i != subject.id), None)
    other = events.get(other_id) if other_id else None
    items = item_names(config, after.name)
    clash = _clash(error, subject, other, events, members, items)
    if clash is not None and other is not None:
        drop = "leave out" if any(e.id == other.id for e in config.shared_events) else "delete"
        verb = "Change" if "flat_salary" in str(error) else "Move"
        return Conflict(clash, f"{verb} or {drop} {other.name} first.", other)
    if clash is not None:
        return Conflict(clash, fallback)
    culprit = events.get(error.event_id or "")
    detail = readable_message(
        _detail(error), culprit or household, editor.calendar_of(config), names
    )
    detail = _QUOTED.sub(lambda m: f"'{items.get(m[1], members.get(m[1], m[1]))}'", detail)
    message = f"{culprit.name}: {detail}" if culprit is not None else detail
    if other is not None:
        if _links_to(other, subject.id):
            return Conflict(message, _relink_advice(after, other), other)
        return Conflict(message, _drop_advice(config, other), other)
    return Conflict(message, fallback)


def conflict(
    config: EventHousehold, scenario: EventScenario, event: EventConfig[Any]
) -> Conflict | None:
    """Explain why a shared event cannot be left out of a scenario, or return `None`."""
    household = actions._household_for(config, scenario.name)
    members = {m.id: m.name for m in household.members}
    for member in household.members:
        if member.current_job is not None and _links_to(member.current_job.end, event.id):
            return Conflict(
                f"The end of {member.name}'s current job is linked to {event.name}.",
                f"{event.name} can't be left out here while that job depends on it.",
            )
    others = [e for e in editor.known_events(config, scenario.name) if e.id != event.id]
    for other in others:
        if _needs(other, event):
            advice = _drop_advice(config, other)
            if _links_to(other, event.id):
                drop = "leave it out" if advice.startswith("Leave") else "delete it"
                advice = _relink_advice(scenario, other, other=f" or {drop}")
            return Conflict(
                f"{other.name} depends on {event.name} in this scenario.", advice, other
            )
    for other in others:
        for member in _caps_needing(other, event):
            advice = _relink_advice(scenario, other, "that cap's timing", " or remove the cap")
            who = members.get(member, member)
            message = f"The income cap for {who} in {other.name} is linked to {event.name}."
            return Conflict(message, advice, other)
    after = leave_out(scenario, event.id)
    error = _new_problem(config, scenario, after)
    if error is None:
        return None
    return _explain_error(config, after, event, error, f"{event.name} can't be left out here.")


def revert_conflict(
    config: EventHousehold, scenario: EventScenario, event: EventConfig[Any]
) -> Conflict | None:
    """Explain why returning to a shared event would break a scenario, or return `None`."""
    after = use_shared(scenario, event.id)
    error = _new_problem(config, scenario, after)
    if error is None:
        return None
    fallback = "The shared version doesn't fit the other events in this scenario."
    return _explain_error(config, after, event, error, fallback)


def restore_blocker(
    config: EventHousehold, scenario: EventScenario, event: EventConfig[Any]
) -> str | None:
    """Explain why a left-out event cannot be restored yet, or return `None`."""
    present = editor.known_events(config, scenario.name)
    if event.type in SINGLE_EVENT_TYPES:
        clash = next((e for e in present if e.type == event.type), None)
        if clash is not None:
            kind = event_label(event.type)
            return f"Delete {clash.name} first. A scenario can hold only one {kind}."
    for other in config.shared_events:
        gone = other.id in scenario.remove_events and other.id != event.id
        if gone and (_needs(event, other) or _caps_needing(event, other)):
            return f"Restore {other.name} first."
    found = revert_conflict(config, scenario, event)
    if found is None:
        return None
    return f"{found.advice} {found.message}" if found.opener else found.message


def show_value(
    definition: FieldDef,
    value: Any,
    calendar: Calendar,
    members: Mapping[str, str] | None = None,
) -> str:
    """Format a setting's value for reading."""
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "on" if value else "off"
    if definition.kind is Kind.MEMBER and members:
        return members.get(value, str(value))
    if definition.choices:
        return dict(definition.choices).get(value, str(value))
    if not isinstance(value, int | float):
        return str(value)
    if definition.kind is Kind.RATE:
        return f"{value * 100:.2f}%"
    if definition.kind is Kind.GROWTH:
        return f"{(value - 1) * 100:.2f}%"
    if definition.kind is Kind.MONTH:
        return month_label(calendar.month_at(int(value)))
    if definition.kind is Kind.MONTH_OF_YEAR:
        return month_label(calendar.month_at(int(value))).split()[0]
    number = f"{value:,.0f}" if float(value).is_integer() else f"{value:,.2f}"
    unit = definition.unit
    for sign in ("£", "US$"):
        if unit.startswith(sign):
            return f"{sign}{number}{unit[len(sign) :]}"
    if not unit or unit in QUIET_UNITS or unit == "number":
        return number
    return f"{number} {unit}"


def _setting_label(root: Any, path: Path) -> tuple[str, FieldDef, bool]:
    """Return a setting's label with its enclosing entries, its definition, and if it ends."""
    owner: Any = root
    parts: list[str] = []
    definition, is_end = field_def(root, str(path[0])), False
    for key in path:
        if isinstance(key, int):
            owner = value_at(owner, (key,))
            if is_dataclass(owner) and not isinstance(owner, TimingReference):
                parts[-1] = getattr(owner, "name", None) or definition.items[-1].format(n=key + 1)
            else:
                parts[-1] = definition.item_label(key)
            continue
        definition = field_def(owner, key)
        is_end = (type(owner), key) in END_FIELDS
        if not (isinstance(owner, EventConfig) and key in ("config", "timing")):
            parts.append(definition.label)
        owner = getattr(owner, key)
    return " › ".join(parts), definition, is_end


def _order(root: Any, path: Path) -> tuple[int, ...]:
    order: list[int] = []
    owner: Any = root
    for key in path:
        order.append(key if isinstance(key, int) else [f.name for f in fields(owner)].index(key))
        owner = value_at(owner, (key,))
    return tuple(order)


def changed_fields(
    shared: EventConfig[Any],
    local: EventConfig[Any],
    calendar: Calendar,
    members: Mapping[str, str] | None = None,
    items: Mapping[str, str] | None = None,
    names: Mapping[str, str] | None = None,
) -> list[str]:
    """Describe the settings in which a scenario's copy differs from the shared event."""
    lines = []
    for path in sorted(edited_paths(shared, local), key=lambda p: _order(shared, p)):
        label, definition, is_end = _setting_label(shared, path)
        old, new = value_at(shared, path), value_at(local, path)
        if path == ("config", "item") and isinstance(local.config, SpendingChangeConfig):
            if local.config.action == "add":
                continue
            known = dict(items or {})
            if isinstance(shared.config, SpendingChangeConfig) and shared.config.item_name:
                known[shared.config.item] = shared.config.item_name
            before, after = (known.get(v) or readable(v) for v in (old, new))
            lines.append(f"{label}: {after} (shared {before})")
            continue
        if isinstance(old, tuple) and isinstance(new, tuple):
            lines.append(f"{label}: {len(new)} (shared {len(old)})")
        elif any(
            (is_dataclass(v) and not isinstance(v, TimingReference)) or isinstance(v, tuple)
            for v in (old, new)
        ):
            lines.append(f"{label} changed")
        else:
            before, after = (
                "until the end"
                if is_end and v is None
                else f"linked to {describe_link(v, names or {})}"
                if isinstance(v, TimingReference)
                else show_value(definition, v, calendar, members)
                for v in (old, new)
            )
            lines.append(f"{label}: {after} (shared {before})")
    return lines


def current(shell: Shell) -> tuple[EventHousehold, EventScenario]:
    """Return the inputs and the selected scenario."""
    state = shell.state
    assert state.config is not None and state.selected is not None
    config = state.config.household
    return config, scenario_of(config, state.selected)


def _apply(shell: Shell, scenario: EventScenario, reopen: str | None = None) -> None:
    config, _ = current(shell)
    actions._store(shell, with_scenario(config, scenario))
    editor.open_event(shell, reopen)
    shell.refresh_banner()


def _forget_entries(shell: Shell, event_id: str) -> None:
    entries = shell.runner.validation._entries
    key = f"event.{shell.state.selected}.{event_id}"
    for slot in [s for s in entries if s[0] == key]:
        del entries[slot]


def _edit_for_all(shell: Shell, event_id: str) -> None:
    shell.state.selected = None
    editor.open_event(shell, event_id)


def _ask(
    shell: Shell, title: str, message: str, action: str, marker: str, confirm: Callable[[], None]
) -> None:
    dialog = actions._dialog(shell)

    def accept() -> None:
        dialog.close()
        confirm()

    with dialog, box("hp-dialog"):
        text(title, "hp-editor-title", "h2")
        text(message, "hp-muted")
        with box("hp-dialog-actions"):
            button("Cancel", dialog.close)
            button(action, accept, "hp-primary").mark(marker)
    dialog.open()


def _explain(shell: Shell, title: str, found: Conflict) -> None:
    dialog = actions._dialog(shell)

    def go(event_id: str) -> None:
        dialog.close()
        editor.open_event(shell, event_id)

    with dialog, box("hp-dialog"):
        ui.html(actions.CSS, sanitize=False, tag="style")
        text(title, "hp-editor-title", "h2")
        text(found.message, "hp-warn").mark("leave-out-conflict")
        text(found.advice, "hp-muted").mark("leave-out-advice")
        with box("hp-dialog-actions"):
            button("Close", dialog.close).mark("close-conflict")
            if found.opener is not None:
                button(
                    f"Open {found.opener.name}", partial(go, found.opener.id), "hp-primary"
                ).mark("open-dependent")
    dialog.open()


def _leave_out(shell: Shell, shared: EventConfig[Any]) -> None:
    config, scenario = current(shell)
    event = next((e for e in scenario.events if e.id == shared.id), shared)
    found = conflict(config, scenario, event)
    if found is not None:
        _explain(shell, f"{event.name} can't be left out", found)
        return

    def confirm() -> None:
        _forget_entries(shell, shared.id)
        _apply(shell, leave_out(current(shell)[1], shared.id))

    if event == shared:
        confirm()
        return
    _ask(
        shell,
        f"Leave out {event.name}?",
        "This discards the changes made for this scenario.",
        "Leave out",
        "confirm-leave-out",
        confirm,
    )


def _revert(shell: Shell, shared: EventConfig[Any]) -> None:
    config, scenario = current(shell)
    found = revert_conflict(config, scenario, shared)
    if found is not None:
        _explain(shell, f"{shared.name} can't use the shared version", found)
        return

    def confirm() -> None:
        _forget_entries(shell, shared.id)
        _apply(shell, use_shared(current(shell)[1], shared.id), shared.id)

    if shared in scenario.events:
        confirm()
        return
    _ask(
        shell,
        "Use the shared version?",
        f"This discards the changes to {shared.name} in this scenario.",
        "Use shared version",
        "confirm-revert",
        confirm,
    )


def _exceptions_note(config: EventHousehold, event_id: str) -> str:
    changed = [s.name for s in config.scenarios if any(e.id == event_id for e in s.events)]
    gone = [s.name for s in config.scenarios if event_id in s.remove_events]
    notes = []
    if changed:
        notes.append(f"Changed separately in {', '.join(changed)}.")
    if gone:
        notes.append(f"Left out of {', '.join(gone)}.")
    if not notes:
        return ""
    return " ".join([*notes, "Edits here don't apply there."])


def render_controls(shell: Shell, event: EventConfig[Any], readonly: bool) -> None:
    """Draw the actions for a shared event in a scenario, or its exceptions in Shared setup."""
    state = shell.state
    assert state.config is not None
    config = state.config.household
    shared = next((e for e in config.shared_events if e.id == event.id), None)
    if shared is None:
        return
    if state.selected is None:
        note = _exceptions_note(config, event.id)
        if note:
            text(note, "hp-note").mark("shared-exceptions")
        return
    ui.html(CSS, sanitize=False, tag="style")
    _, scenario = current(shell)
    with box("hp-shared-box" if readonly else "hp-shared-box hp-changed"):
        if readonly:
            text("Shared by every scenario. Its settings are read-only here.")
        else:
            text(f"Changed here. Edits apply to {scenario.name} only.")
        with box("hp-shared-actions"):
            if readonly:
                button(
                    "Change for this scenario",
                    partial(_apply, shell, change_here(scenario, shared), shared.id),
                    "hp-primary",
                ).mark("change-here")
            else:
                button("Use shared version", partial(_revert, shell, shared)).mark("use-shared")
            button("Leave out of this scenario", partial(_leave_out, shell, shared)).mark(
                "leave-out"
            )
            if readonly:
                button("Edit for all", partial(_edit_for_all, shell, shared.id)).mark("edit-all")


def render_left_out(shell: Shell) -> None:
    """List the shared events left out of the selected scenario."""
    if shell.state.selected is None:
        return
    config, scenario = current(shell)
    gone = [e for e in config.shared_events if e.id in scenario.remove_events]
    if not gone:
        return
    text("Left out of this scenario", "hp-left-out-title", "h3")
    for event in gone:
        reason = restore_blocker(config, scenario, event)
        with box("hp-left-out"):
            with box():
                text(event.name)
                if reason:
                    text(reason, "hp-muted").mark(f"restore-blocked:{event.id}")
            restore = button("Restore", partial(_apply, shell, use_shared(scenario, event.id)))
            restore.mark(f"restore:{event.id}")
            restore.props["aria-label"] = f"Restore {event.name}"
            if reason:
                restore.props("disabled")


def _entry(shell: Shell, verb: str, event: EventConfig[Any]) -> ui.element:
    item = box(tag="li")
    with item:
        text(f"{verb} ", tag="span")
        link = text(event.name, "hp-differs-link", "button").mark(f"differs:{event.id}")
        link.on("click", partial(editor.open_event, shell, event.id))
    return item


def draw_differences(shell: Shell, holder: ui.element) -> None:
    """Fill the summary of how the selected scenario differs from the shared setup."""
    config, scenario = current(shell)
    calendar = Calendar(shell.state.period.start)
    members = {m.id: m.name for m in config.household.members}
    from app.inputs import overrides

    shared = {e.id: e for e in config.shared_events}
    items = item_names(config, scenario.name) if scenario.events else {}
    names = {e.id: e.name for e in (*config.shared_events, *scenario.events)}
    holder.clear()
    with holder:
        text("What differs from the shared setup", tag="h3")
        if not (scenario.events or scenario.remove_events or scenario.overrides):
            text(
                "Nothing yet. Add an event, open a shared event to change it or leave it out, "
                "or add a household override.",
                "hp-muted",
            )
            return
        with box(tag="ul"):
            for event in scenario.events:
                if event.id not in shared:
                    _entry(shell, "Added", event)
                    continue
                with _entry(shell, "Changed", event):
                    lines = changed_fields(shared[event.id], event, calendar, members, items, names)
                    for line in lines[:_SHOWN_CHANGES] or ["Same settings as shared so far"]:
                        text(line, "hp-meta")
                    if len(lines) > _SHOWN_CHANGES:
                        text(f"and {len(lines) - _SHOWN_CHANGES} more", "hp-meta")
            for event_id in scenario.remove_events:
                if event_id in shared:
                    text(f"Left out {shared[event_id].name}", tag="li")
            chosen = overrides.editable(config.household, scenario.overrides)
            for override in scenario.overrides:
                line = overrides.describe(config.household, override, chosen, calendar)
                text(line, tag="li")


def render_differences(shell: Shell) -> ui.element | None:
    """Draw the summary of differences for the selected scenario."""
    if shell.state.selected is None:
        return None
    ui.html(CSS, sanitize=False, tag="style")
    holder = box("hp-differs").mark("differs")
    draw_differences(shell, holder)
    return holder
