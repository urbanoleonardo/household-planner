"""Adding and removing life events and parental leave entries."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, fields, is_dataclass, replace
from functools import cache, partial
from typing import TYPE_CHECKING, Any, cast
from weakref import WeakKeyDictionary

from nicegui import ui

from app.adapter import load_inputs
from app.edits import Path
from app.inputs import editor
from app.inputs.fields import EVENT_TYPES, SINGLE_EVENT_TYPES, event_label, field_def
from app.inputs.household import FORMS, EditableForm
from app.style import box, button, text
from household_planner.config import ConfigError, EventHousehold, GrowthSetting, SpendingItem
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, Timing, TimingReference
from household_planner.events.child import ChildConfig, IncomeCap, ParentalLeave
from household_planner.events.housing import NewHomeConfig
from household_planner.events.job import JobConfig
from household_planner.events.scenario import resolve_scenarios
from household_planner.events.spending_change import SpendingChangeConfig
from household_planner.jurisdictions import JURISDICTIONS, load_jurisdiction

if TYPE_CHECKING:
    from app.layout import Shell

CSS = """
.hp-timeline-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.hp-dialog button:disabled { opacity: .5; cursor: not-allowed; background: var(--soft); }
.hp-dialog .hp-choice .hp-muted { font-weight: 400; }
.hp-leave-actions, .hp-cap-actions, .hp-check-actions {
  grid-column: 1 / -1; display: flex; align-items: center; flex-wrap: wrap; gap: 8px;
}
.hp-remove-event { align-self: flex-start; }
.hp-warn { background: #fff4dc; color: #8a5a00; border-radius: 8px; padding: 9px 12px; font-size: 13px; overflow-wrap: anywhere; }
.hp-cap-note, .hp-home-note {
  grid-column: 1 / -1; background: var(--soft); color: var(--muted); border-radius: 6px;
  padding: 8px 10px; font-size: 13px;
}
.hp-home-note button {
  border: 0; background: none; color: inherit; font: inherit; font-weight: 650;
  text-decoration: underline; cursor: pointer; padding: 0; min-height: 32px;
}
.hp-driver-link { min-height: 40px; }
@media (max-width: 860px) { .hp-home-note button { min-height: 40px; } }
"""

_CREATED: WeakKeyDictionary[Any, dict[str, EventConfig[Any]]] = WeakKeyDictionary()
"""Events added in this session by id, which serve as their loaded values."""
_BASELINES: WeakKeyDictionary[Any, Any] = WeakKeyDictionary()
_LEAVES: Path = ("config", "parental_leave")
_CAPS: Path = ("config", "income_caps")
_CHECKS: Path = ("config", "earlier_checks")
CAP_NOTE = (
    "An income cap holds a person's income at the cap by paying the part above it into their "
    "pension, up to the yearly pension allowance. It can keep income within the childcare "
    "support limit, but support does not need a cap. The cap applies to whichever job that "
    "person holds, so it carries on through a job change."
)
HOME_NOTE = (
    "This event buys a new home in its start month. The budget is checked then and at each "
    "earlier check. The loan is the smallest that the payment, income, and price limits allow."
)
CHECK_NOTE = (
    "The budget is always checked in the move month. Earlier checks must fall before the move."
)
CHANGE_NOTE = "A later change to the same item replaces this one."
NO_ITEMS = "No spending item can be chosen yet. Add one in Starting setup, or add one with a Spending change."
DEFAULT_GROWTH = GrowthSetting("linked", 0.0)
DEFAULT_START = 36
DEFAULT_AMOUNT = 200.0
DEFAULT_ITEM_NAME = "New spending item"
DEFAULT_CAP = 100_000.0


@dataclass(frozen=True)
class ItemState:
    """A spending item as it stands just before a Spending change."""

    id: str
    name: str
    monthly_gbp: float
    growth: GrowthSetting
    end: Any
    stopped: bool


@cache
def _example() -> EventHousehold:
    return load_inputs().household


def event_types() -> tuple[str, ...]:
    """Return the registered event types in display order."""
    registered = REGISTRY.config_types()
    known = [kind for kind in EVENT_TYPES if kind in registered]
    return (*known, *(kind for kind in registered if kind not in EVENT_TYPES))


def _all_events(config: EventHousehold) -> Iterator[EventConfig[Any]]:
    yield from config.shared_events
    for scenario in config.scenarios:
        yield from scenario.events


def _own(config: EventHousehold, scope: str | None) -> tuple[EventConfig[Any], ...]:
    if scope is None:
        return config.shared_events
    return next((s.events for s in config.scenarios if s.name == scope), ())


def _views(config: EventHousehold, scope: str | None) -> list[tuple[EventConfig[Any], ...]]:
    """Return the event lists that an event added to `scope` joins."""
    if scope is not None:
        return [editor.known_events(config, scope)]
    return [config.shared_events, *(editor.known_events(config, s.name) for s in config.scenarios)]


def _template(
    config: EventHousehold, scope: str | None, kind: str
) -> tuple[EventConfig[Any], EventHousehold, tuple[EventConfig[Any], ...]] | None:
    """Find an event to start from, with its household and the events around it."""
    for origin, first in ((config, scope), (_example(), None)):
        for view in (first, None, *(s.name for s in origin.scenarios)):
            around = editor.known_events(origin, view)
            for event in around:
                if event.type == kind:
                    return event, origin, around
    return None


def unavailable(config: EventHousehold, scope: str | None, kind: str) -> str | None:
    """Return why an event type cannot be added, or `None` if it can."""
    if kind in SINGLE_EVENT_TYPES and any(
        event.type == kind for view in _views(config, scope) for event in view
    ):
        return f"This timeline already has a {event_label(kind)}."
    if kind == "spending_change":
        return None
    if _template(config, scope, kind) is None:
        return "No example of this event type is available."
    return None


def _map(value: Any, change: Callable[[str, Any], Any]) -> Any:
    """Rebuild a config value, passing each field through `change`."""
    if isinstance(value, tuple):
        return tuple(_map(item, change) for item in value)
    if not is_dataclass(value) or isinstance(value, TimingReference):
        return value
    return replace(
        cast(Any, value),
        **{f.name: _map(change(f.name, getattr(value, f.name)), change) for f in fields(value)},
    )


def _links(value: Any) -> Iterator[TimingReference]:
    if isinstance(value, TimingReference):
        yield value
    elif isinstance(value, tuple):
        for item in value:
            yield from _links(item)
    elif is_dataclass(value):
        for f in fields(value):
            yield from _links(getattr(value, f.name))


def _freezer(
    template: EventConfig[Any], around: tuple[EventConfig[Any], ...], keep: set[str], months: int
) -> Callable[[str, Any], Any]:
    """Return a change that fixes links to absent events at the month they had."""
    try:
        resolved = editor.resolve(around, None, months)
    except ConfigError:
        resolved = None

    def freeze(name: str, value: Any) -> Any:
        if isinstance(value, tuple):
            kept = (freeze(name, v) if isinstance(v, TimingReference) else v for v in value)
            return tuple(v for v in kept if v is not None)
        if not isinstance(value, TimingReference) or value.event in keep:
            return value
        if resolved is not None:
            try:
                return resolved.resolve_month(value, template.id, name)
            except ConfigError:
                pass
        return 0 if name == "start" else None

    return freeze


def new_event(
    config: EventHousehold, scope: str | None, kind: str, reserved: frozenset[str] = frozenset()
) -> EventConfig[Any]:
    """Create an event of a type from an existing one or the synthetic example.

    Args:
        config: The household inputs the event joins.
        scope: The scenario it joins, or `None` for Shared setup.
        kind: The event type.
        reserved: Ids the new event must not take.
    """
    if kind == "spending_change":
        return _new_spending_change(config, scope, reserved)
    found = _template(config, scope, kind)
    if found is None:
        raise ValueError(f"No example of event type '{kind}'.")
    template, origin, around = found
    members = [m.id for m in config.household.members]
    source = [m.id for m in origin.household.members]
    mapping = {
        old: old if old in members else members[min(i, len(members) - 1)]
        for i, old in enumerate(source)
        if members
    }

    def remap(name: str, value: Any) -> Any:
        if name == "member" and isinstance(value, str) and members:
            return mapping.get(value, members[0])
        return value

    settings = _map(template.config, remap)
    if kind == "job" and isinstance(settings, JobConfig):
        settings = replace(settings, sign_on_bonus_gbp=None, amount_basis="today")
        if members:
            busy = {
                e.config.member for view in _views(config, scope) for e in view if e.type == kind
            }
            free = [m for m in members if m not in busy]
            if free and (settings.member in busy or not busy):
                settings = replace(settings, member=free[0])
    if kind == "new_home" and isinstance(settings, NewHomeConfig):
        settings = replace(settings, amount_basis="today")
    if isinstance(settings, ChildConfig):
        leaves: dict[str, ParentalLeave] = {}
        for leave in settings.parental_leave:
            leaves.setdefault(leave.member, leave)
        settings = replace(settings, parental_leave=tuple(leaves.values()), income_caps=())
    taken = {e.id for e in _all_events(config)} | reserved
    number = 1
    while f"{kind}_{number}" in taken:
        number += 1
    label = "New child" if kind == "child" else event_label(kind)
    names = {e.name for e in _all_events(config)}
    name, count = label, 1
    while name in names:
        count += 1
        name = f"{label} {count}"
    present = editor.known_events(config, scope)
    event = EventConfig(f"{kind}_{number}", kind, name, template.timing, settings)
    months = config.simulation_months
    event = _map(event, _freezer(template, around, {e.id for e in present}, months))
    try:
        editor.resolve((*present, event), scope, months)
    except ConfigError:
        event = replace(
            _map(event, _freezer(template, around, set(), months)), timing=Timing(0, None)
        )
    if isinstance(event.config, JobConfig):
        event = _free_job_start(config, scope, event)
    return event


def item_id_from_name(name: str, taken: set[str]) -> str:
    """Return an unused spending-item id created from a name."""
    slug = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_") or "item"
    if slug not in taken:
        return slug
    number = 2
    while f"{slug}_{number}" in taken:
        number += 1
    return f"{slug}_{number}"


def taken_item_ids(config: EventHousehold, scope: str | None, skip: str = "") -> set[str]:
    """Return spending-item and savings-pot ids already used in this view."""
    household = _household_for(config, scope)
    taken = {item.id for item in household.spending.items} | {
        pot.id for pot in household.savings_pots
    }
    for event in editor.known_events(config, scope):
        if (
            event.id != skip
            and event.type == "spending_change"
            and isinstance(event.config, SpendingChangeConfig)
            and event.config.action == "add"
        ):
            taken.add(event.config.item)
    return taken


def _household_for(config: EventHousehold, scope: str | None) -> Any:
    """Return the starting household, with a scenario's overrides applied when possible."""
    if scope is None:
        return config.household
    try:
        (resolved,) = resolve_scenarios(replace(config, scenarios=_scenario(config, scope)))
    except (ConfigError, StopIteration):
        return config.household
    return resolved.household


def _scenario(config: EventHousehold, name: str) -> tuple[Any, ...]:
    return tuple(scenario for scenario in config.scenarios if scenario.name == name)


def _event_start(
    events: tuple[EventConfig[Any], ...], event: EventConfig[Any], scope: str | None, months: int
) -> int:
    start = _resolved_start(events, event, scope, months)
    if start is not None:
        return start
    return event.timing.start if isinstance(event.timing.start, int) else 0


def items_before(
    config: EventHousehold, scope: str | None, event: EventConfig[Any]
) -> tuple[ItemState, ...]:
    """Return spending items that exist just before `event` starts."""
    events = editor.known_events(config, scope) or (event,)
    months = config.simulation_months
    start = _event_start(events, event, scope, months)
    household = _household_for(config, scope)
    states: dict[str, ItemState] = {
        item.id: _starting_state(item, start) for item in household.spending.items
    }
    earlier = []
    for other in events:
        if other.id == event.id or other.type != "spending_change":
            continue
        if not isinstance(other.config, SpendingChangeConfig):
            continue
        other_start = _event_start(events, other, scope, months)
        if other_start < start:
            earlier.append((other_start, other))
    for _, other in sorted(earlier, key=lambda pair: pair[0]):
        change = other.config
        if change.action == "add" and change.growth is not None and change.monthly_gbp is not None:
            stopped = _ended(change.item_end, start, events, other, scope, months)
            states[change.item] = ItemState(
                change.item,
                change.item_name or change.item,
                change.monthly_gbp,
                change.growth,
                change.item_end,
                stopped,
            )
            continue
        current = states.get(change.item)
        if current is None:
            continue
        if change.action == "stop":
            states[change.item] = replace(current, stopped=True, monthly_gbp=0.0)
            continue
        if change.growth is None or change.monthly_gbp is None:
            continue
        stopped = _ended(change.item_end, start, events, other, scope, months)
        states[change.item] = ItemState(
            change.item,
            current.name,
            change.monthly_gbp,
            change.growth,
            change.item_end,
            stopped,
        )
    return tuple(states.values())


def _starting_state(item: SpendingItem, start: int) -> ItemState:
    stopped = item.end is not None and item.end <= start
    return ItemState(item.id, item.name, item.monthly_gbp, item.growth, item.end, stopped)


def _ended(
    end: Any,
    start: int,
    events: tuple[EventConfig[Any], ...],
    event: EventConfig[Any],
    scope: str | None,
    months: int,
) -> bool:
    if end is None:
        return False
    if isinstance(end, int):
        return end <= start
    try:
        resolved = editor.resolve(events, scope, months)
        month = resolved.resolve_month(end, event.id, "config.item_end")
    except ConfigError:
        return False
    return month <= start


def chosen_item(
    config: EventHousehold, scope: str | None, event: EventConfig[Any]
) -> ItemState | None:
    """Return the chosen item's state just before this Spending change."""
    if not isinstance(event.config, SpendingChangeConfig) or event.config.action == "add":
        return None
    return next(
        (item for item in items_before(config, scope, event) if item.id == event.config.item),
        None,
    )


def fill_from_item(config: SpendingChangeConfig, item: ItemState) -> SpendingChangeConfig:
    """Fill a change's growth and end from the item as it stands just before the change."""
    return replace(
        config,
        item=item.id,
        monthly_gbp=item.monthly_gbp if not item.stopped else config.monthly_gbp,
        growth=item.growth,
        item_end=None if item.stopped else item.end,
    )


def apply_action(
    config: EventHousehold,
    scope: str | None,
    event: EventConfig[Any],
    action: str,
) -> EventConfig[Any]:
    """Return the event with fields that match `action`."""
    change = event.config
    if not isinstance(change, SpendingChangeConfig):
        return event
    if action == "add":
        name = change.item_name or DEFAULT_ITEM_NAME
        item = item_id_from_name(name, taken_item_ids(config, scope, event.id))
        growth = DEFAULT_GROWTH if change.action != "add" else (change.growth or DEFAULT_GROWTH)
        amount = DEFAULT_AMOUNT if change.monthly_gbp is None else change.monthly_gbp
        return replace(
            event,
            config=SpendingChangeConfig(
                "add",
                item,
                name,
                amount,
                growth,
                change.item_end,
                "today",
            ),
        )
    items = items_before(config, scope, event)
    chosen = next((item for item in items if item.id == change.item), items[0] if items else None)
    item_id = chosen.id if chosen is not None else ""
    if action == "stop":
        return replace(event, config=SpendingChangeConfig("stop", item_id))
    growth = change.growth or (chosen.growth if chosen is not None else DEFAULT_GROWTH)
    amount = change.monthly_gbp
    if amount is None:
        amount = chosen.monthly_gbp if chosen is not None else DEFAULT_AMOUNT
    end = change.item_end
    if chosen is not None and (change.action != "change" or change.item != chosen.id):
        growth = chosen.growth
        end = None if chosen.stopped else chosen.end
    basis = (
        "today" if change.action == "stop" or change.amount_basis is None else change.amount_basis
    )
    if change.action == "stop":
        basis = "today"
    return replace(
        event,
        config=SpendingChangeConfig("change", item_id, None, amount, growth, end, basis),
    )


def _new_spending_change(
    config: EventHousehold, scope: str | None, reserved: frozenset[str]
) -> EventConfig[SpendingChangeConfig]:
    """Create a Spending change that adds a named item."""
    taken = {event.id for event in _all_events(config)} | reserved
    number = 1
    while f"spending_change_{number}" in taken:
        number += 1
    names = {event.name for event in _all_events(config)}
    name, count = event_label("spending_change"), 1
    while name in names:
        count += 1
        name = f"{event_label('spending_change')} {count}"
    item_name = DEFAULT_ITEM_NAME
    item = item_id_from_name(item_name, taken_item_ids(config, scope))
    return EventConfig(
        f"spending_change_{number}",
        "spending_change",
        name,
        Timing(DEFAULT_START, None),
        SpendingChangeConfig("add", item, item_name, DEFAULT_AMOUNT, DEFAULT_GROWTH, None, "today"),
    )


def _resolved_start(
    events: tuple[EventConfig[Any], ...], event: EventConfig[Any], scope: str | None, months: int
) -> int | None:
    """Return an event's start month, or `None` if it cannot be resolved."""
    if isinstance(event.timing.start, int):
        return event.timing.start
    pool = events if any(item.id == event.id for item in events) else (*events, event)
    try:
        resolved = editor.resolve(pool, scope, months)
    except ConfigError:
        return None
    found = next((item for item in resolved.events if item.id == event.id), None)
    return None if found is None else found.timing.start


def _free_job_start(
    config: EventHousehold, scope: str | None, event: EventConfig[Any]
) -> EventConfig[Any]:
    """Move a new New job off a month when that person already starts a job."""
    present = editor.known_events(config, scope)
    months = config.simulation_months
    taken: set[int] = set()
    for other in present:
        if (
            other.type != "job"
            or not isinstance(other.config, JobConfig)
            or other.config.member != event.config.member
        ):
            continue
        start = _resolved_start(present, other, scope, months)
        if start is not None:
            taken.add(start)
    start = _resolved_start(present, event, scope, months)
    if start is None:
        start = 0
    if start not in taken:
        return event
    while start in taken:
        start += 1
    end = event.timing.end
    if isinstance(end, int) and end <= start:
        end = None
    moved = replace(event, timing=Timing(start, end))
    try:
        resolved = editor.resolve((*present, moved), scope, months)
    except ConfigError:
        return replace(event, timing=Timing(start, None))
    found = next((item for item in resolved.events if item.id == moved.id), None)
    if found is not None and found.timing.end is not None and found.timing.end <= start:
        return replace(moved, timing=Timing(start, None))
    return moved


def _store_events(
    config: EventHousehold, scope: str | None, events: tuple[EventConfig[Any], ...]
) -> EventHousehold:
    if scope is None:
        return replace(config, shared_events=events)
    scenarios = tuple(replace(s, events=events) if s.name == scope else s for s in config.scenarios)
    return replace(config, scenarios=scenarios)


def add_event(config: EventHousehold, scope: str | None, event: EventConfig[Any]) -> EventHousehold:
    """Add an event to Shared setup or a scenario."""
    return _store_events(config, scope, (*_own(config, scope), event))


def remove_event(config: EventHousehold, scope: str | None, event_id: str) -> EventHousehold:
    """Remove an event from Shared setup or a scenario.

    Removing a shared event also removes the scenarios' changes to it.
    """
    config = _store_events(config, scope, tuple(e for e in _own(config, scope) if e.id != event_id))
    if scope is not None:
        return config
    scenarios = tuple(
        replace(
            s,
            events=tuple(e for e in s.events if e.id != event_id),
            remove_events=tuple(i for i in s.remove_events if i != event_id),
        )
        for s in config.scenarios
    )
    return replace(config, scenarios=scenarios)


def dependents(config: EventHousehold, scope: str | None, event_id: str) -> list[str]:
    """Return the names of events, income caps, and current jobs linked to an event."""
    pool = tuple(_all_events(config) if scope is None else editor.known_events(config, scope))
    members = {member.id: member.name for member in config.household.members}
    names: list[str] = []
    for event in pool:
        if event.id == event_id:
            continue
        if any(link.event == event_id for link in _links(event.timing)):
            names.append(event.name)
        if isinstance(event.config, ChildConfig):
            for cap in event.config.income_caps:
                if any(link.event == event_id for link in _links(cap)):
                    names.append(_cap_name(event, cap, members))
        elif any(link.event == event_id for link in _links(event.config)):
            names.append(event.name)
    for member in config.household.members:
        job = member.current_job
        if job is not None and any(link.event == event_id for link in _links(job.end)):
            names.append(f"{member.name}'s current job")
    return list(dict.fromkeys(names))


def _cap_name(event: EventConfig[Any], cap: IncomeCap, members: dict[str, str]) -> str:
    """Return a readable name for one income cap."""
    who = members.get(cap.member, cap.member)
    return f"{event.name}: income cap for {who}"


def _created(shell: Shell) -> dict[str, EventConfig[Any]]:
    if _BASELINES.get(shell) is not shell.state.baseline:
        _BASELINES[shell] = shell.state.baseline
        _CREATED[shell] = {}
    return _CREATED[shell]


def _store(shell: Shell, household: EventHousehold) -> None:
    state = shell.state
    assert state.config is not None
    state.config = replace(state.config, household=household)
    state.error = None


def _dialog(shell: Shell) -> ui.dialog:
    with shell.root:
        dialog = ui.dialog()
    dialog.on("hide", dialog.delete)
    return dialog


def render_add(shell: Shell, icons: dict[str, str]) -> None:
    """Draw the Add event button."""
    ui.html(CSS, sanitize=False, tag="style")
    button("+ Add event", partial(_open_add, shell, icons), "hp-primary").mark("add-event")


def _open_add(shell: Shell, icons: dict[str, str]) -> None:
    state = shell.state
    scope = state.selected
    source = editor.timing_source(state)
    dialog = _dialog(shell)

    def choose(kind: str) -> None:
        dialog.close()
        assert state.config is not None and state.baseline is not None
        reserved = frozenset(e.id for e in _all_events(state.baseline.household))
        event = new_event(editor.timing_source(state), scope, kind, reserved)
        _created(shell)[event.id] = event
        _store(shell, add_event(state.config.household, scope, event))
        editor.open_event(shell, event.id)
        shell.refresh_banner()

    with dialog, box("hp-dialog"):
        text("Add a life event", tag="h2")
        where = f"Added to {scope} only." if scope else "Added to Shared setup for every scenario."
        text(where, "hp-muted")
        for kind in event_types():
            reason = unavailable(source, scope, kind)
            choice = box("hp-choice", "button").mark(f"add:{kind}")
            if reason:
                choice.props("disabled")
            else:
                choice.on("click", partial(choose, kind))
            with choice:
                with box("hp-icon", "span"):
                    ui.icon(icons.get(kind, "event"))
                with box():
                    text(event_label(kind))
                    text(reason or EVENT_TYPES.get(kind, ""), "hp-muted")
        with box("hp-dialog-actions"):
            button("Cancel", dialog.close)
    dialog.open()


def _confirm_remove(shell: Shell, form: EditableForm) -> None:
    state = shell.state
    scope = state.selected
    event = form.value
    linked = dependents(editor.timing_source(state), scope, event.id)
    dialog = _dialog(shell)

    def confirm() -> None:
        dialog.close()
        assert state.config is not None
        entries = shell.runner.validation._entries
        for slot in [s for s in entries if s[0] == form.key]:
            del entries[slot]
        _store(shell, remove_event(state.config.household, scope, event.id))
        editor.open_event(shell, None)
        shell.refresh_banner()

    with dialog, box("hp-dialog"):
        title = f"Delete {event.name}?" if scope else f"Delete {event.name} from every scenario?"
        text(title, tag="h2").classes("hp-editor-title")
        if linked:
            verb = "is" if len(linked) == 1 else "are"
            text(
                f"{', '.join(linked)} {verb} linked to this event. "
                "Update the linked timing before running.",
                "hp-warn",
            ).mark("linked-warning")
        else:
            text("This removes the event and its settings.", "hp-muted")
        with box("hp-dialog-actions"):
            button("Cancel", dialog.close)
            button("Delete", confirm, "hp-primary").mark("confirm-remove-event")
    dialog.open()


def _with_leaves(event: EventConfig[Any], leaves: tuple[ParentalLeave, ...]) -> EventConfig[Any]:
    return replace(event, config=replace(event.config, parental_leave=leaves))


def _set_leaves(
    shell: Shell,
    form: EditableForm,
    leaves: tuple[ParentalLeave, ...],
    removed: int | None,
    remember: bool = True,
) -> None:
    state = shell.state
    assert state.config is not None
    validation = shell.runner.validation
    if remember:
        validation._remember_entries()
    entries = validation._entries
    if removed is not None:
        for slot in [s for s in entries if s[0] == form.key and s[1][:2] == _LEAVES]:
            entry = entries.pop(slot)
            index = slot[1][2]
            if isinstance(index, int) and index != removed:
                moved = index - 1 if index > removed else index
                entries[(form.key, (*_LEAVES, moved, *slot[1][3:]))] = entry
    event = _with_leaves(form.value, leaves)
    _store(shell, editor.replace_event(state.config.household, state.selected, event))
    shell.refresh_inputs()
    shell.refresh_banner()
    shell.root.client.run_javascript(
        "setTimeout(() => { const add = document.querySelector('.hp-add-leave');"
        " add?.scrollIntoView({block: 'nearest'});"
        " if (add && !add.disabled) add.focus({preventScroll: true}); }, 50)"
    )


def _align_leaves(form: EditableForm) -> tuple[ParentalLeave, ...] | None:
    """Match the loaded leaves to the current ones so each field can still be reset.

    Returns:
        The loaded leaves when entries were added or removed, or `None` otherwise.
    """
    loaded = form._baseline.config.parental_leave
    current = form.value.config.parental_leave
    if len(loaded) == len(current):
        return None
    by_member = {leave.member: leave for leave in loaded}
    aligned = tuple(by_member.get(leave.member, leave) for leave in current)
    form._baseline = _with_leaves(form._baseline, aligned)
    return loaded


def _leave_actions(shell: Shell, form: EditableForm) -> None:
    loaded = _align_leaves(form)
    state = shell.state
    assert state.config is not None
    group = field_def(form.value.config, "parental_leave").group
    details, controls = form._group_elements[group]
    body = list(details)[1]
    leaves = form.value.config.parental_leave
    members = [m.id for m in state.config.household.household.members]
    for index in range(len(leaves)):
        last = [c for c in controls if c.path[:3] == (*_LEAVES, index)][-1]

        def remove(index: int = index) -> None:
            now = form.value.config.parental_leave
            _set_leaves(shell, form, now[:index] + now[index + 1 :], index)

        with body, box("hp-leave-actions") as row:
            remover = button("Remove leave", remove, "hp-danger hp-remove-leave")
            remover.mark(f"remove-leave:{index}")
            remover.props["aria-label"] = f"Remove leave {index + 1}"
        row.move(body, list(body).index(last.element) + 1)

    def add() -> None:
        now = form.value.config.parental_leave
        free = [m for m in members if m not in {leave.member for leave in now}]
        if not free:
            return
        example = next(e for e in _all_events(_example()) if e.type == "child")
        base = now[-1] if now else example.config.parental_leave[0]
        _set_leaves(shell, form, (*now, replace(base, member=free[0])), None)

    with body, box("hp-leave-actions"):
        adder = button("+ Add leave", add, "hp-add-leave").mark("add-leave")
        if all(m in {leave.member for leave in leaves} for m in members):
            adder.props("disabled")
            text("Everyone already has leave.", "hp-muted")
        if loaded is not None:

            def restore() -> None:
                entries = shell.runner.validation._entries
                for slot in [s for s in entries if s[0] == form.key and s[1][:2] == _LEAVES]:
                    del entries[slot]
                _set_leaves(shell, form, loaded, None, remember=False)

            button("Restore leave", restore).mark("restore-leave")


def _with_caps(event: EventConfig[Any], caps: tuple[IncomeCap, ...]) -> EventConfig[Any]:
    return replace(event, config=replace(event.config, income_caps=caps))


def _shift_entries(entries: dict[Any, Any], form: EditableForm, prefix: Path, removed: int) -> None:
    """Drop entries of a removed list item and close the gap in later indexes."""
    width = len(prefix)
    for slot in [s for s in entries if s[0] == form.key and s[1][:width] == prefix]:
        entry = entries.pop(slot)
        index = slot[1][width]
        if isinstance(index, int) and index != removed:
            moved = index - 1 if index > removed else index
            entries[(form.key, (*prefix, moved, *slot[1][width + 1 :]))] = entry


def _set_caps(
    shell: Shell,
    form: EditableForm,
    caps: tuple[IncomeCap, ...],
    removed: int | None,
    remember: bool = True,
) -> None:
    state = shell.state
    assert state.config is not None
    validation = shell.runner.validation
    if remember:
        validation._remember_entries()
    if removed is not None:
        _shift_entries(validation._entries, form, _CAPS, removed)
    event = _with_caps(form.value, caps)
    _store(shell, editor.replace_event(state.config.household, state.selected, event))
    shell.refresh_inputs()
    shell.refresh_banner()
    shell.root.client.run_javascript(
        "setTimeout(() => { const add = document.querySelector('.hp-add-cap');"
        " add?.scrollIntoView({block: 'nearest'});"
        " if (add && !add.disabled) add.focus({preventScroll: true}); }, 50)"
    )


def default_cap(country: str) -> float:
    """Return the amount of a child's first income cap: the country's childcare support limit."""
    if country in JURISDICTIONS:
        return load_jurisdiction(country).childcare_income_limit
    return DEFAULT_CAP


def _new_cap(shell: Shell, form: EditableForm) -> IncomeCap:
    """Return a cap that starts at birth and ends when childcare ends."""
    state = shell.state
    assert state.config is not None
    event = form.value
    members = [member.id for member in state.config.household.household.members]
    taken = {cap.member for cap in event.config.income_caps}
    person = next((member for member in members if member not in taken), members[0])
    caps = event.config.income_caps
    amount = caps[-1].cap_gbp if caps else default_cap(state.config.household.household.country)
    around = editor.known_events(editor.timing_source(state), state.selected) or (event,)
    try:
        resolved = editor.resolve(around, state.selected, state.config.household.simulation_months)
    except ConfigError:
        start = event.timing.start if isinstance(event.timing.start, int) else 0
        end = start + event.config.childcare_end_age_months
        return IncomeCap(person, amount, start, end)
    found = next((item for item in resolved.events if item.id == event.id), None)
    start = found.timing.start if found is not None else 0
    end = found.timing.milestones.get("childcare_end") if found is not None else None
    return IncomeCap(person, amount, start, end)


def _align_caps(form: EditableForm) -> None:
    """Match remaining caps to the loaded list so Reset restores the same cap."""
    loaded = form._baseline.config.income_caps
    current = form.value.config.income_caps
    unused = list(loaded)
    aligned: list[IncomeCap] = []
    for cap in current:
        match = next((item for item in unused if item == cap), None)
        if match is None:
            same = [item for item in unused if item.member == cap.member]
            match = same[0] if len(same) == 1 else cap
        if match in unused:
            unused.remove(match)
        aligned.append(match)
    form._baseline = _with_caps(form._baseline, tuple(aligned))


def _cap_actions(shell: Shell, form: EditableForm) -> None:
    """Add income-cap notes, add, remove, and restore controls."""
    _align_caps(form)
    state = shell.state
    assert state.config is not None and state.baseline is not None
    group = field_def(form.value.config, "income_caps").group
    details, controls = form._group_elements[group]
    body = list(details)[1]
    caps = form.value.config.income_caps
    empty = form._controls.get(_CAPS)
    if empty is not None:
        empty.element.set_visibility(False)
    note = text(CAP_NOTE, "hp-cap-note")
    note.mark("cap-note")
    first = next((c for c in controls if c.path[:2] == _CAPS), None)
    anchor = first.element if first is not None else empty.element if empty is not None else None
    if anchor is not None:
        index = list(body).index(anchor)
        while index > 0 and "hp-sub" in getattr(list(body)[index - 1], "classes", ()):
            index -= 1
        note.move(body, index)
    if not caps:
        with body:
            text("No income cap.", "hp-muted").mark("no-cap")
    for index in range(len(caps)):
        last = [c for c in controls if c.path[:3] == (*_CAPS, index)][-1]

        def remove(index: int = index) -> None:
            now = form.value.config.income_caps
            _set_caps(shell, form, now[:index] + now[index + 1 :], index)

        with body, box("hp-cap-actions") as row:
            remover = button("Remove income cap", remove, "hp-danger hp-remove-cap")
            remover.mark(f"remove-cap:{index}")
            remover.props["aria-label"] = f"Remove income cap {index + 1}"
        row.move(body, list(body).index(last.element) + 1)

    def add() -> None:
        now = form.value.config.income_caps
        _set_caps(shell, form, (*now, _new_cap(shell, form)), None)

    with body, box("hp-cap-actions"):
        button("+ Add income cap", add, "hp-add-cap").mark("add-cap")
        loaded = next(
            (
                event.config.income_caps
                for event in _own(state.baseline.household, state.selected)
                if event.id == form.value.id
            ),
            None,
        )
        created = _created(shell).get(form.value.id)
        if loaded is None and created is not None:
            loaded = created.config.income_caps
        if loaded is not None and loaded != caps:

            def restore() -> None:
                entries = shell.runner.validation._entries
                for slot in [s for s in entries if s[0] == form.key and s[1][:2] == _CAPS]:
                    del entries[slot]
                _set_caps(shell, form, loaded, None, remember=False)

            button("Restore income caps", restore).mark("restore-caps")


def _open_home(shell: Shell) -> None:
    """Open Current home and mortgage in Starting setup."""
    from app.inputs import SETUP, show_shared_tab

    shell.state.selected = None
    show_shared_tab(shell, SETUP)
    household = None if shell.state.config is None else shell.state.config.household.household
    section = (
        "Rent"
        if household is not None and household.rent is not None
        else ("Current home and mortgage")
    )
    shell.state.open_sections[f"household.{section}"] = True
    editor.open_event(shell, None)
    shell.root.client.run_javascript(
        "setTimeout(() => {"
        f" const home = [...document.querySelectorAll('summary')]"
        f".find((item) => item.textContent.includes({section!r}));"
        " const details = home?.closest('details');"
        " if (!details) return;"
        " const top = details.getBoundingClientRect().top + window.scrollY - 120;"
        " window.scrollTo(0, Math.max(0, top));"
        "}, 80)"
    )


def _with_checks(event: EventConfig[Any], checks: tuple[Any, ...]) -> EventConfig[Any]:
    return replace(event, config=replace(event.config, earlier_checks=checks))


def _set_checks(
    shell: Shell,
    form: EditableForm,
    checks: tuple[Any, ...],
    removed: int | None,
    remember: bool = True,
) -> None:
    state = shell.state
    assert state.config is not None
    validation = shell.runner.validation
    if remember:
        validation._remember_entries()
    if removed is not None:
        _shift_entries(validation._entries, form, _CHECKS, removed)
    event = _with_checks(form.value, checks)
    _store(shell, editor.replace_event(state.config.household, state.selected, event))
    shell.refresh_inputs()
    shell.refresh_banner()


def _earlier_check_month(start: int, checks: tuple[Any, ...]) -> int | None:
    """Return a free month before the move, preferring one year earlier."""
    taken = {item for item in checks if isinstance(item, int)}
    preferred = start - 12
    if preferred >= 0 and preferred not in taken:
        return preferred
    return next((month for month in range(start - 1, -1, -1) if month not in taken), None)


def _home_month(shell: Shell, event: EventConfig[Any]) -> int:
    start = event.timing.start
    if isinstance(start, int):
        return start
    months = shell.state.config.household.simulation_months if shell.state.config else 0
    found = _resolved_start(
        editor.known_events(editor.timing_source(shell.state), shell.state.selected),
        event,
        shell.state.selected,
        months,
    )
    return 0 if found is None else found


def _home_actions(shell: Shell, form: EditableForm) -> None:
    """Add New home notes and earlier budget-check actions."""
    state = shell.state
    assert state.config is not None and state.baseline is not None
    mortgage = form._group_elements.get("Mortgage")
    if mortgage is not None:
        home = state.config.household.household.mortgage
        remortgage = None if home is None else home.remortgage
        extra = (
            f" Later fixed rates last {remortgage.interval_months} months."
            if remortgage is not None
            else ""
        )
        with mortgage[0], box("hp-home-note"):
            if home is None:
                text("This household rents, so there is no current mortgage. ")
                link = text("See rent", tag="button")
            else:
                text(
                    "The new mortgage follows the same remortgaging rules as the current home."
                    f"{extra} "
                )
                link = text("See current home", tag="button")
            link.on("click", partial(_open_home, shell)).mark("see-home")
    holder = next((c for c in shell.inputs if "hp-editor" in c.classes), None)
    if holder is not None:
        banner = text(HOME_NOTE, "hp-home-note")
        banner.mark("home-note")
        banner.move(holder, 3)
    checks_group = form._group_elements.get("Budget checks")
    if checks_group is None:
        return
    details, controls = checks_group
    body = list(details)[1]
    checks = form.value.config.earlier_checks
    empty = form._controls.get(_CHECKS)
    if empty is not None:
        empty.element.set_visibility(False)
        with body:
            text("No earlier checks.", "hp-muted").mark("no-checks")
    with body:
        text(CHECK_NOTE, "hp-home-note").mark("check-note")
    for index in range(len(checks)):
        last = [c for c in controls if c.path[:3] == (*_CHECKS, index)][-1]

        def remove(index: int = index) -> None:
            now = form.value.config.earlier_checks
            _set_checks(shell, form, now[:index] + now[index + 1 :], index)

        with body, box("hp-check-actions") as row:
            remover = button("Remove check", remove, "hp-danger hp-remove-check")
            remover.mark(f"remove-check:{index}")
        row.move(body, list(body).index(last.element) + 1)

    def add() -> None:
        now = form.value.config.earlier_checks
        month = _earlier_check_month(_home_month(shell, form.value), now)
        if month is None:
            return
        _set_checks(shell, form, (*now, month), None)

    with body, box("hp-check-actions"):
        adder = button("+ Add earlier check", add, "hp-add-check").mark("add-check")
        start = _home_month(shell, form.value)
        if len(checks) >= 2 or _earlier_check_month(start, checks) is None:
            adder.props("disabled")
            if len(checks) >= 2:
                text("A New home can have two earlier checks.", "hp-muted")
            elif start <= 0:
                text("No month falls before the move.", "hp-muted")
        loaded = next(
            (
                event.config.earlier_checks
                for event in _own(state.baseline.household, state.selected)
                if event.id == form.value.id
            ),
            None,
        )
        if loaded is not None and loaded != checks:

            def restore() -> None:
                entries = shell.runner.validation._entries
                for slot in [s for s in entries if s[0] == form.key and s[1][:2] == _CHECKS]:
                    del entries[slot]
                _set_checks(shell, form, loaded, None, remember=False)

            button("Restore checks", restore).mark("restore-checks")


def _spending_change_actions(shell: Shell, form: EditableForm) -> None:
    """Add Spending change notes, the future-amounts note, and More details."""
    from app.inputs.amounts import future_note
    from app.inputs.editor import calendar_of
    from app.inputs.form import month_label
    from app.inputs.growth import DRIVER_PAGES
    from household_planner.events.spending_change import amount_basis

    state = shell.state
    assert state.config is not None
    event = form.value
    change = event.config
    holder = next((c for c in shell.inputs if "hp-editor" in c.classes), None)
    group = form._group_elements.get("Spending")
    if holder is None or group is None:
        return
    for child in list(holder.descendants()):
        if "hp-future-note" in getattr(child, "classes", ()):
            child.delete()
    details, _controls = group
    body = list(details)[1]
    for child in list(body):
        markers = set(getattr(child, "_markers", ()))
        if markers & {"no-items", "item-status", "later-change"}:
            child.delete()
    calendar = calendar_of(state.config.household, state.current_month)
    start = event.timing.start if isinstance(event.timing.start, int) else 0
    try:
        resolved = editor.resolve(
            editor.known_events(editor.timing_source(state), state.selected),
            state.selected,
            state.period.months,
        )
        start = next(item.timing.start for item in resolved.events if item.id == event.id)
    except (ConfigError, StopIteration):
        pass
    today = amount_basis(change) == "today"
    if today and change.action != "stop":
        note = text("", "hp-future-note")
        note.mark("future-note")
        with note:
            text(future_note(month_label(calendar.month_at(start))))
            if "cpi" in DRIVER_PAGES:
                link = text("How this is modeled", tag="button")
                link.on("click", lambda: DRIVER_PAGES["cpi"](shell)).mark("future-modeled")
        form_box = group[0].parent_slot.parent if group[0].parent_slot is not None else holder
        note.move(form_box, list(form_box).index(group[0]))
    details, _controls = group
    body = list(details)[1]
    chosen = chosen_item(state.config.household, state.selected, event)
    if change.action != "add":
        if not items_before(state.config.household, state.selected, event):
            with body:
                empty = text(NO_ITEMS, "hp-note")
            empty.mark("no-items")
        elif chosen is not None:
            if chosen.stopped:
                message = f"{chosen.name} has already stopped."
            else:
                message = f"{chosen.name} is currently £{chosen.monthly_gbp:,.0f} a month."
            with body:
                status = text(message, "hp-note")
            status.mark("item-status")
    with body:
        later = text(CHANGE_NOTE, "hp-note")
    later.mark("later-change")
    existing = next(
        (
            child
            for child in holder.descendants()
            if "change-more" in getattr(child, "_markers", ())
        ),
        None,
    )
    variation = form._controls.get(("config", "growth", "variation_std"))
    growth = form._controls.get(("config", "growth"))
    growth_box = None
    if growth is not None:
        slot = growth.element.parent_slot
        growth_box = slot.parent if slot is not None else None
    show_growth = change.action != "stop" and form._applies(("config", "growth"))
    if growth_box is not None and "hp-growth" in getattr(growth_box, "classes", ()):
        growth_box.set_visibility(show_growth)
    if change.action == "stop" or not show_growth:
        if existing is not None:
            existing.set_visibility(False)
        return
    if variation is None:
        if existing is not None:
            existing.set_visibility(False)
        return
    if existing is not None:
        existing.set_visibility(True)
        slot = next(
            (
                child
                for child in existing.descendants()
                if "hp-growth" in getattr(child, "classes", ())
            ),
            None,
        )
        if slot is not None:
            for child in list(slot):
                if child is not variation.element:
                    child.delete()
            if variation.element not in list(slot):
                variation.element.move(slot)
        return
    with holder:
        more = box("hp-form")
        with more:
            details_more = box(tag="details")
            with details_more:
                text("More details", tag="summary")
                with box("hp-fields"):
                    slot = box("hp-growth")
    variation.element.move(slot)
    spending = form._group_elements["Spending"][0]
    form_box = spending.parent_slot.parent if spending.parent_slot is not None else holder
    more.move(form_box, list(form_box).index(spending) + 1)
    details_more.props(remove="open")
    more.mark("change-more")


def decorate_editor(shell: Shell) -> None:
    """Add Delete event and the parental leave actions to the open editor."""
    state = shell.state
    if state.config is None:
        return
    holder = next((c for c in shell.inputs if "hp-editor" in c.classes), None)
    form = next(
        (
            f
            for f in reversed(FORMS.get(shell, []))
            if f.key.startswith("event.")
            and f._controls
            and not next(iter(f._controls.values())).element.is_deleted
        ),
        None,
    )
    if holder is None or form is None:
        return
    config = state.config.household
    event = form.value
    if not any(e.id == event.id for e in _own(config, state.selected)):
        return
    ui.html(CSS, sanitize=False, tag="style")
    created = _created(shell).get(event.id)
    if created is not None and form._baseline is event:
        form._baseline = created
    if isinstance(event.config, ChildConfig):
        _leave_actions(shell, form)
        _cap_actions(shell, form)
    if isinstance(event.config, NewHomeConfig):
        _home_actions(shell, form)
    if isinstance(event.config, SpendingChangeConfig):
        _spending_change_actions(shell, form)
    form._mark_edits()
    changed = state.selected is not None and any(e.id == event.id for e in config.shared_events)
    if not changed:
        with holder:
            remove = button(
                "Delete event", partial(_confirm_remove, shell, form), "hp-danger hp-remove-event"
            )
            remove.mark("remove-event")
