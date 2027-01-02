"""The editor of one life event."""

from __future__ import annotations

import re
from dataclasses import is_dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Any, cast
from weakref import WeakKeyDictionary

from nicegui import ui

from app.edits import Path, replace_at, value_at
from app.inputs.fields import (
    END_FIELDS,
    HIDDEN_VALUES,
    FieldDef,
    Kind,
    event_label,
    field_def,
    readable,
)
from app.inputs.form import month_label
from app.inputs.household import KEEP_IN_PLACE, ON_RESET_ALL, EditableForm
from app.inputs.timing import (
    TimingContext,
    TimingControl,
    broken_link,
    default_month,
    describe_link,
    event_names,
    is_timing,
    milestone_label,
    resolve_link,
)
from app.style import box, button, text
from household_planner.calendar import Calendar, CalendarMonth
from household_planner.config import ConfigError, EventHousehold
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, TimingReference
from household_planner.events.housing import NewHomeConfig
from household_planner.events.scenario import ResolvedScenario, resolve_period, resolve_scenarios
from household_planner.events.spending_change import SpendingChangeConfig, amount_basis
from household_planner.events.timing import ResolvedEvents, resolve_timing

if TYPE_CHECKING:
    from app.layout import Shell
    from app.state import AppState

CSS = """
.hp-editor { display: flex; flex-direction: column; gap: 12px; min-width: 0; scroll-margin-top: 130px; }
.hp-editor ~ * { display: none !important; }
@media (max-width: 860px) { .hp-editor { scroll-margin-top: 0; } }
.hp-editor-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.hp-editor-title { overflow-wrap: anywhere; }
.hp-milestones { margin: 0; padding-left: 18px; font-size: 13px; }
.hp-last-month:empty { display: none; }
"""

_OPEN: WeakKeyDictionary[Any, tuple[str | None, str]] = WeakKeyDictionary()
ORIGINS: WeakKeyDictionary[Any, dict[str, str]] = WeakKeyDictionary()
"""The loaded name of each renamed scenario, by shell."""
_ERROR = re.compile(r"scenario '.*?', event '(?P<event>.*?)', (?P<key>[^:]+): (?P<problem>.*)")
_SCROLL = """
setTimeout(() => {
  const editor = document.querySelector('.hp-editor');
  if (!editor) return;
  editor.scrollIntoView({block: 'start'});
  editor.querySelector('button')?.focus({preventScroll: true});
}, 50)
"""


def calendar_of(config: EventHousehold, current_month: CalendarMonth | None = None) -> Calendar:
    """Return the calendar of a household's inputs."""
    return Calendar(resolve_period(config, current_month=current_month).start)


def timing_source(state: AppState) -> EventHousehold:
    """Return the current events with the loaded household, so input errors do not block them."""
    assert state.config is not None and state.baseline is not None
    return replace(state.config.household, household=state.baseline.household.household)


def events_of(config: EventHousehold, scenario: str | None) -> tuple[EventConfig[Any], ...]:
    """Return the shared events or a scenario's events."""
    if scenario is None:
        return config.shared_events
    chosen = next(s for s in config.scenarios if s.name == scenario)
    only = replace(config, scenarios=(replace(chosen, overrides=()),))
    return resolve_scenarios(only)[0].events


def known_events(config: EventHousehold, scenario: str | None) -> tuple[EventConfig[Any], ...]:
    """Return the events of a view, or none if they cannot be merged."""
    try:
        return events_of(config, scenario)
    except ConfigError:
        return ()


def resolve(
    events: tuple[EventConfig[Any], ...], scenario: str | None, horizon: int
) -> ResolvedEvents:
    """Resolve the timing of events with the engine."""
    for event in events:
        if event.type not in REGISTRY:
            raise ConfigError(f"Unknown event type '{event.type}'.", scenario, event.id, "type")
    return resolve_timing(
        events,
        horizon,
        scenario or "Shared setup",
        lambda event: REGISTRY.get(event.type).milestones(event),
    )


def _editor_problem(
    error: ConfigError,
    household: EventHousehold,
    events: tuple[EventConfig[Any], ...],
    calendar: Calendar,
) -> str:
    """Return a plain editor problem, including income-cap and budget-check wording."""
    from app.inputs.validation import plain_event_error

    plain = plain_event_error(error, household, events, calendar)
    return plain if plain is not None else describe(error, events)


def describe(error: ConfigError, events: tuple[EventConfig[Any], ...]) -> str:
    """Describe an event error with the event's name and the field's label."""
    match = _ERROR.search(str(error))
    if match is None:
        return str(error)
    names = {event.id: event.name for event in events}
    problem = broken_link(match["problem"], names) or match["problem"]
    for event_id, name in names.items():
        problem = problem.replace(f"'{event_id}'", f"'{name}'")
    event = next((e for e in events if e.id == match["event"]), None)
    label = _key_label(event, match["key"]) if event is not None else readable(match["key"])
    return f"{names.get(match['event'], match['event'])}, {label}: {problem}"


def _key_label(event: EventConfig[Any], key: str) -> str:
    owner: Any = event
    label = readable(key)
    for part in re.sub(r"\[\d+\]", "", key).split("."):
        if not is_dataclass(owner) or not hasattr(owner, part):
            break
        label = field_def(owner, part).label
        owner = getattr(owner, part)
        if isinstance(owner, tuple) and owner:
            owner = owner[0]
    return label


def _own_events(config: EventHousehold, scenario: str | None) -> tuple[EventConfig[Any], ...]:
    """Return the events stored in Shared setup or in one scenario."""
    if scenario is None:
        return config.shared_events
    return next((s.events for s in config.scenarios if s.name == scenario), ())


def replace_event(
    config: EventHousehold, scenario: str | None, event: EventConfig[Any]
) -> EventHousehold:
    """Return the inputs with one stored event replaced."""

    def swap(events: tuple[EventConfig[Any], ...]) -> tuple[EventConfig[Any], ...]:
        return tuple(event if e.id == event.id else e for e in events)

    if scenario is None:
        return replace(config, shared_events=swap(config.shared_events))
    scenarios = tuple(
        replace(s, events=swap(s.events)) if s.name == scenario else s for s in config.scenarios
    )
    return replace(config, scenarios=scenarios)


def open_event(shell: Shell, event_id: str | None) -> None:
    """Open an event's editor, or return to the timeline for `None`."""
    if event_id is None:
        _OPEN.pop(shell, None)
    else:
        if shell.state.selected is None:
            from app.inputs import EVENTS, show_shared_tab

            show_shared_tab(shell, EVENTS)
        _OPEN[shell] = (shell.state.selected, event_id)
    shell.refresh_inputs()
    if event_id is not None:
        shell.root.client.run_javascript(_SCROLL)


class _EventForm(EditableForm):
    """The edit form of one event."""

    def __init__(
        self, editor: _Editor, baseline: EventConfig[Any], value: EventConfig[Any]
    ) -> None:
        self._editor = editor
        self._timings: dict[Path, TimingControl] = {}
        self._timing = TimingContext(
            editor.calendar,
            editor.period.months,
            lambda: self.value,
            editor._events,
            editor.elsewhere,
            self._default_month,
            self.enter,
            self._apply_timing,
            self._flag_timing,
            editor.names(),
        )
        self._hints: dict[Path, ui.label] = {}
        self._born: dict[Path, ui.label] = {}
        state = editor.shell.state
        assert state.config is not None
        super().__init__(
            editor.shell,
            f"event.{state.selected}.{value.id}",
            baseline,
            value,
            editor.calendar,
            editor.update,
            members=state.config.household.household.members,
            event_start=editor.start(),
        )

    def _is_end(self, path: Path) -> bool:
        return (type(value_at(self.value, path[:-1])), path[-1]) in END_FIELDS

    def _applies(self, path: Path) -> bool:
        if path in (("id",), ("type",)):
            return False
        if path == ("timing", "end") and isinstance(self.value.config, SpendingChangeConfig):
            return False
        if isinstance(self.value.config, SpendingChangeConfig) and path[:1] == ("config",):
            change = self.value.config
            if change.action in ("change", "stop") and path[-1] != "action":
                items = self._item_options()
                if not items or not change.item or change.item not in items:
                    return path[-1] == "item"
        return super()._applies(path)

    def _render_field(self, path: Path, definition: FieldDef, label: str) -> Any:
        control = super()._render_field(path, definition, label)
        if path in self._timings:
            control.element.classes("hp-wide")
        if self._is_end(path):
            with control.element:
                hint = text("", "hp-muted hp-last-month")
            hint.move(control.element, 2)
            self._hints[path] = hint
        if len(path) == 4 and path[1] == "income_caps" and path[3] == "start":
            with control.element:
                born = text("", "hp-muted hp-before-birth")
            born.move(control.element, 2)
            self._born[path] = born
        return control

    def _widget(self, path: Path, definition: FieldDef, kind: Kind, value: Any) -> ui.element:
        if path == ("config", "item") and isinstance(self.value.config, SpendingChangeConfig):
            return self._item_select(value)
        if (
            isinstance(self.value.config, SpendingChangeConfig)
            and value is None
            and path[-1] in {"item_name", "monthly_gbp"}
        ):
            entry = ui.input(value="").props("outlined dense")
            entry.on_value_change(lambda e: self.enter(path, e.value or ""))
            return entry
        if path == ("config", "amount_basis") and isinstance(
            self.value.config, SpendingChangeConfig
        ):
            shown = "start_month" if value is None else value
            options = dict(definition.choices)
            return ui.select(
                options, value=shown, on_change=lambda e: self.edit(path, e.value)
            ).props("outlined dense options-dense")
        if is_timing(self.value, path) and not self._editor.readonly:
            last = path[-1]
            label = definition.item_label(last) if isinstance(last, int) else definition.label
            timing = TimingControl(self._timing, path, label, value, self._is_end(path))
            self._timings[path] = timing
            return timing.element
        if isinstance(value, TimingReference):
            label = self._editor.link(value)
            month = self._editor.month(value, path)
            if month is not None:
                label = f"{label} ({month_label(self._calendar.month_at(month))})"
            return text(label, "hp-fixed")
        return super()._widget(path, definition, kind, value)

    def _default_month(self, path: Path) -> int:
        loaded = value_at(self._baseline, path)
        return default_month(self._editor.start(), self._is_end(path), loaded)

    def _apply_timing(self, path: Path, value: Any) -> None:
        if self.on_display is not None:
            self.on_display(path, value)
        self.edit(path, value)

    def _flag_timing(self, path: Path, problem: str | None) -> None:
        self._flag(self._controls[path], problem)

    def reset(self, path: Path) -> None:
        """Restore one field, unless that would make a circular link."""
        if path in self._timings:
            problem = self._timing.refusal(path, value_at(self._baseline, path))
            if problem is not None:
                self._timings[path].refuse(problem)
                return
        super().reset(path)

    def _display(self, path: Path, value: Any) -> None:
        if path not in self._timings:
            super()._display(path, value)
            return
        if self.on_display is not None:
            self.on_display(path, value)
        self._timings[path].show(value)

    def _settle(self, path: Path, value: Any) -> Any:
        owner = type(value_at(self.value, path[:-1]))
        key = (owner, path[-1])
        if key in HIDDEN_VALUES and value_at(self._baseline, path) is not None:
            return HIDDEN_VALUES[key]
        config = self.value.config
        if isinstance(config, SpendingChangeConfig) and path[:2] == ("config", "growth"):
            return value
        if isinstance(config, SpendingChangeConfig) and path[:1] == ("config",) and len(path) == 2:
            if config.action == "add" and path[-1] == "item":
                return value
            if not self._applies(path):
                return None
        return super()._settle(path, value)

    def _item_select(self, value: Any) -> ui.element:
        options = self._item_options()
        if value and value not in options and self.value.config.action == "add":
            options = {**options, str(value): str(value)}
        if not options:
            options = {"": "Choose a spending item"}
        shown = value if value in options else ""
        if shown == "" and "" not in options:
            options = {"": "Choose a spending item", **options}
        return ui.select(
            options,
            value=shown,
            on_change=lambda e: self.edit(("config", "item"), e.value or ""),
        ).props("outlined dense options-dense")

    def _item_options(self) -> dict[str, str]:
        from app.inputs.events import items_before

        state = self._editor.shell.state
        if state.config is None or not isinstance(self.value.config, SpendingChangeConfig):
            return {}
        return {
            item.id: item.name
            for item in items_before(state.config.household, state.selected, self.value)
        }

    def refresh_items(self) -> None:
        """Update the spending-item choices after timing or household changes."""
        control = self._controls.get(("config", "item"))
        if control is None or not isinstance(self.value.config, SpendingChangeConfig):
            return
        widget = list(control.element)[1]
        if not isinstance(widget, ui.select):
            return
        options = self._item_options()
        current = self.value.config.item
        if current and current not in options and self.value.config.action == "add":
            options = {**options, current: current}
        if not options:
            options = {"": "Choose a spending item"}
        shown = current if current in options else ""
        if shown == "" and "" not in options:
            options = {"": "Choose a spending item", **options}
        widget.set_options(options, value=shown)

    def edit(self, path: Path, value: Any) -> None:
        hidden = {p for p in self._controls if not self._applies(p)}
        if value_at(self.value, path) != value:
            self.value = replace_at(self.value, path, value)
            for other in hidden:
                owner = type(value_at(self.value, other[:-1]))
                if (owner, other[-1]) in HIDDEN_VALUES and self._applies(other):
                    loaded = value_at(self._baseline, other)
                    self.value = replace_at(self.value, other, loaded)
                    self._check(self._controls[other], loaded)
                    self._display(other, loaded)
            self._check(self._controls[path], value)
            self.value = self._sync_dependents(path)
            self.value = self._sync_spending_change(path)
            self._refresh_visibility()
            self._changed(self.value)
            return
        super().edit(path, value)

    def _sync_spending_change(self, path: Path) -> Any:
        """Keep Spending change fields in step with the chosen action, item, and name."""
        from app.inputs.events import (
            apply_action,
            fill_from_item,
            item_id_from_name,
            items_before,
            taken_item_ids,
        )

        if not isinstance(self.value.config, SpendingChangeConfig):
            return self.value
        state = self._editor.shell.state
        if state.config is None:
            return self.value
        household = state.config.household
        event = self.value
        change = event.config
        if path == ("config", "action"):
            event = apply_action(household, state.selected, event, str(change.action))
        elif path == ("config", "item") and change.action == "change":
            chosen = next(
                (
                    item
                    for item in items_before(household, state.selected, event)
                    if item.id == change.item
                ),
                None,
            )
            if chosen is not None:
                event = replace(event, config=fill_from_item(change, chosen))
        elif path == ("config", "item_name") and change.action == "add" and change.item_name:
            taken = taken_item_ids(household, state.selected, event.id)
            event = replace(
                event, config=replace(change, item=item_id_from_name(change.item_name, taken))
            )
        if event is self.value:
            return self.value
        self.value = event
        for other in list(self._controls):
            if not other or other[0] != "config":
                continue
            control = self._controls.get(other)
            if control is None:
                continue
            try:
                current = value_at(event, other)
            except (AttributeError, IndexError, KeyError, TypeError):
                continue
            self._check(control, current)
            self._display(other, current)
        self.refresh_items()
        return event

    def refresh_hints(self) -> None:
        """Update the last active month of each end and the offsets from the start."""
        start = self._editor.start()
        moved = start is not None and start != self._event_start
        if start is not None:
            self._event_start = start
        if moved:
            for path, control in self._controls.items():
                if control.definition.kind is Kind.OFFSET:
                    self._display(path, value_at(self.value, path))
                if control.definition.kind is Kind.AGE:
                    self._check(control, value_at(self.value, path))
        for timing in self._timings.values():
            timing.refresh()
        for path, hint in self._hints.items():
            month = self._editor.month(value_at(self.value, path), path)
            if month is None:
                hint.set_text("")
            else:
                last = month_label(self._calendar.month_at(month - 1))
                hint.set_text(f"Last active month: {last}")
        birth = self._editor.start()
        for path, hint in self._born.items():
            month = self._editor.month(value_at(self.value, path), path)
            if birth is not None and month is not None and month < birth:
                hint.set_text("Starts before the child is born.")
            else:
                hint.set_text("")

    def lock(self) -> None:
        """Make every control read-only."""
        for control in self._controls.values():
            for element in control.element.descendants():
                if isinstance(element, ui.input | ui.select | ui.checkbox):
                    element.disable()
                elif element.tag == "button":
                    element.props("disabled")
        for reset in self._resets.values():
            reset.set_visibility(False)


class _Editor:
    """Draws and updates the editor of one event."""

    def __init__(self, shell: Shell, event: EventConfig[Any], readonly: bool) -> None:
        self.shell = shell
        self.event = event
        self.readonly = readonly
        state = shell.state
        assert state.config is not None and state.baseline is not None
        self.period = state.period
        self.calendar = Calendar(self.period.start)
        origin = ORIGINS.get(shell, {}).get(cast(str, state.selected), state.selected)
        loaded = _own_events(state.baseline.household, origin)
        baseline = next((e for e in loaded if e.id == event.id), event)
        if baseline is event and state.selected is not None and not readonly:
            shared = state.config.household.shared_events
            baseline = next((e for e in shared if e.id == event.id), event)
        with box("hp-editor"):
            ui.html(CSS, sanitize=False, tag="style")
            with box("hp-editor-head"):
                button("Back to timeline", partial(open_event, shell, None)).mark("close-editor")
                if not readonly:
                    self._reset_all = button("Reset all edits", self._reset_everything)
                    self._reset_all.mark("editor-reset-all")
            with box():
                self._title = text(event.name, "hp-editor-title", "h3")
                where = "Shared setup" if state.selected is None else state.selected
                kind = event_label(event.type)
                text(f"{kind} · {where}", "hp-muted")
            from app.inputs.shared import render_controls

            render_controls(shell, event, readonly)
            self._problem = text("", "hp-timeline-error").props("role=alert")
            self._late = text(
                f"This event starts after the simulation ends in {month_label(self.period.end)}, "
                "so it has no effect on the results.",
                "hp-note",
            ).mark("after-end")
            self._milestones = box("hp-card")
            self.form = _EventForm(self, baseline, event)
            from app.inputs.job import decorate_event

            decorate_event(shell, self.form, event)
            self._decorate_amounts()
            self._milestones.move(target_index=-1)
        if readonly:
            self.form.lock()
        self._refresh()
        ui.run_javascript(KEEP_IN_PLACE)

    def _events(self) -> tuple[EventConfig[Any], ...]:
        return known_events(timing_source(self.shell.state), self.shell.state.selected)

    def names(self) -> dict[str, str]:
        """Return event names, including those of events deleted since loading."""
        state = self.shell.state
        assert state.config is not None and state.baseline is not None
        return event_names(state.baseline.household, state.config.household)

    def elsewhere(self) -> list[tuple[str, tuple[EventConfig[Any], ...]]]:
        """Return the scenarios that use this shared event unchanged."""
        if self.shell.state.selected is not None:
            return []
        source = timing_source(self.shell.state)
        return [
            (s.name, known_events(source, s.name))
            for s in source.scenarios
            if self.event.id not in s.remove_events and all(e.id != self.event.id for e in s.events)
        ]

    def _resolved(self) -> ResolvedEvents | None:
        try:
            return resolve(self._events(), self.shell.state.selected, self.period.months)
        except ConfigError:
            return None

    def start(self) -> int | None:
        """Return the event's resolved start month."""
        resolved = self._resolved()
        if resolved is None:
            return resolve_link(self._events(), self.event.timing.start, self.period.months)
        return next(e.timing.start for e in resolved.events if e.id == self.event.id)

    def month(self, value: Any, path: Path) -> int | None:
        """Return the resolved month of a timing value."""
        if value is None or isinstance(value, int):
            return value
        return resolve_link(self._events(), value, self.period.months)

    def link(self, value: TimingReference) -> str:
        """Describe a linked timing with the linked event's name."""
        names = {**self.names(), **{e.id: e.name for e in self._events()}}
        return f"Linked: {describe_link(value, names)}"

    def update(self, event: EventConfig[Any]) -> None:
        """Store an edited event."""
        state = self.shell.state
        assert state.config is not None
        self.event = event
        household = replace_event(state.config.household, state.selected, event)
        state.config = replace(state.config, household=household)
        state.error = None
        self._refresh()
        self.shell.refresh_banner()

    def _reset_everything(self) -> None:
        ON_RESET_ALL.get(self.shell, lambda: None)()
        state = self.shell.state
        state.reset_edits()
        state.error = None
        self.shell.refresh_inputs()
        self.shell.refresh_banner()

    def _check(self) -> str:
        """Return the engine's problem with this event, if any."""
        state = self.shell.state
        assert state.config is not None
        source = timing_source(state)
        events = self._events()
        household = source.household
        if state.selected is not None:
            chosen = next(s for s in state.config.household.scenarios if s.name == state.selected)
            try:
                (resolved,) = resolve_scenarios(
                    replace(
                        state.config.household,
                        household=household,
                        scenarios=(chosen,),
                    ),
                    current_month=state.current_month,
                )
                household = resolved.household
                events = resolved.events
            except ConfigError as error:
                if error.event_id in (None, self.event.id):
                    return _editor_problem(error, source, events, self.calendar)
                if error.key and "current_job" in error.key:
                    return str(error)
        scenario = ResolvedScenario(
            state.selected or "Shared setup",
            household,
            events,
            self.calendar,
            self.period.months,
        )
        try:
            scenario.view(self.period.months)
        except ConfigError as error:
            if error.event_id in (None, self.event.id):
                return _editor_problem(error, source, events, self.calendar)
            if error.key and "current_job" in (error.key or ""):
                return str(error)
        return ""

    def _decorate_amounts(self) -> None:
        """Label fixed amounts, and today's-money amounts on events that use them."""
        from app.inputs.amounts import decorate

        if self.event.type == "job":
            return
        today = False
        if isinstance(self.event.config, SpendingChangeConfig):
            today = amount_basis(self.event.config) == "today"
        elif isinstance(self.event.config, NewHomeConfig):
            today = self.event.config.amount_basis == "today"
        decorate(
            self.shell,
            self.form,
            start=self.start(),
            calendar=self.calendar,
            today=today,
        )
        self._home_amount_note(today)

    def _home_amount_note(self, today: bool) -> None:
        """Explain today's-money amounts on New home, including the one-off price."""
        holder = next((c for c in self.shell.inputs if "hp-editor" in c.classes), None)
        if holder is None:
            return
        for child in list(holder.descendants()):
            if "home-future-note" in getattr(child, "_markers", ()):
                child.delete()
        if not today or not isinstance(self.event.config, NewHomeConfig):
            return
        start = self.start()
        month = month_label(self.calendar.month_at(0 if start is None else start))
        note = (
            "Amounts marked today's money are entered at today's prices. "
            f"Inflation carries them forward to {month} for the purchase, "
            "and to each earlier check month when the budget is checked. "
            "A one-off amount such as the price does not follow its own growth."
        )
        home = self.form._group_elements.get("Home")
        parent = holder
        anchor = None
        if home is not None and home[0].parent_slot is not None:
            parent = home[0].parent_slot.parent or holder
            anchor = home[0]
        with parent:
            banner = text(note, "hp-future-note")
        banner.mark("home-future-note")
        if anchor is not None and anchor in list(parent):
            banner.move(parent, list(parent).index(anchor))

    def _refresh(self) -> None:
        from app.inputs.job import decorate_event

        decorate_event(self.shell, self.form, self.event)
        self._decorate_amounts()
        self.form.refresh_items()
        if isinstance(self.event.config, SpendingChangeConfig):
            from app.inputs.events import _spending_change_actions

            _spending_change_actions(self.shell, self.form)
        if self.readonly:
            self.form.lock()
        self._title.set_text(self.event.name)
        problem = self._check()
        self._problem.set_text(problem)
        self._problem.set_visibility(bool(problem))
        start = self.start()
        self._late.set_visibility(start is not None and start >= self.period.months)
        if not self.readonly:
            if self.shell.state.edited:
                self._reset_all.props(remove="disabled")
            else:
                self._reset_all.props("disabled")
        self.form.refresh_hints()
        self._milestones.clear()
        resolved = self._resolved()
        with self._milestones:
            text("Milestones", tag="h3")
            if resolved is None:
                text("Fix the timing to see the milestones.", "hp-muted")
                return
            timing = next(e.timing for e in resolved.events if e.id == self.event.id)
            with box("hp-milestones", "ul"):
                for name, month in sorted(timing.milestones.items(), key=lambda m: m[1]):
                    shown = month_label(self.calendar.month_at(month))
                    text(f"{milestone_label(name)}: {shown}", tag="li")


def render_open(shell: Shell) -> bool:
    """Draw the open event's editor, if one is open for the current selection."""
    opened = _OPEN.get(shell)
    state = shell.state
    if opened is None or state.config is None:
        return False
    selected, event_id = opened
    if selected != state.selected:
        _OPEN.pop(shell)
        return False
    config = state.config.household
    own = next((e for e in _own_events(config, selected) if e.id == event_id), None)
    if own is not None:
        _Editor(shell, own, readonly=False)
        return True
    shared = next((e for e in config.shared_events if e.id == event_id), None)
    if shared is None:
        _OPEN.pop(shell)
        return False
    _Editor(shell, shared, readonly=True)
    return True
