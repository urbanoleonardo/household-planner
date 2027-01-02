"""Per-scenario overrides of scalar starting values."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, is_dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Any, get_type_hints

from nicegui import ui

from app.edits import Path, replace_at, value_at
from app.inputs import shared
from app.inputs.fields import FieldDef, Kind, field_def, field_names, is_visible, readable
from app.inputs.household import KEEP_IN_PLACE, EditableForm
from app.style import box, button, text
from household_planner.calendar import Calendar
from household_planner.config import (
    ConfigError,
    EventHousehold,
    EventScenario,
    GrowthSetting,
    Override,
    StartingHousehold,
    check_starting_household,
)
from household_planner.events.scenario import resolve_scenarios

if TYPE_CHECKING:
    from app.layout import Shell

TITLE = "Household overrides"
KEY_PREFIX = "overrides."

_SECTIONS = {
    "starting_balances": "Savings",
    "spending": "Spending",
    "emergency_fund": "Emergency fund",
    "mortgage": "Mortgage",
    "rent": "Rent",
    "estate_charge": "Estate charge",
}
_SKIPPED = frozenset(
    {
        "id",
        "name",
        "member",
        "area",
        "property_type",
        "amount_basis",
        "pay_rules",
        "sign_on_bonus_gbp",
    }
)
_JOB_LABELS = {
    "employee_pension_pct": "Employee pension contribution",
    "employer_pension_pct": "Employer pension contribution",
    "salary_sacrifice": "Pension through salary sacrifice",
    "bonus_target_pct": "Bonus share of salary",
    "bonus_month_of_year": "Bonus paid in",
    "rsu_total_usd": "Total RSU grant",
    "rsu_vest_years": "RSU vesting period",
    "rsu_cliff_months": "Time before first RSU vesting",
}
_KINDS = (
    Kind.NUMBER,
    Kind.RATE,
    Kind.GROWTH,
    Kind.MONTH,
    Kind.MONTH_OF_YEAR,
    Kind.SWITCH,
    Kind.CHOICE,
)

CSS = """
.hp-overrides { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.hp-overrides-head {
  display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
}
.hp-override {
  border: 1px solid var(--line); border-radius: 9px; padding: 10px 12px;
  display: flex; flex-direction: column; gap: 6px; overflow-wrap: anywhere;
}
.hp-override .hp-btn { align-self: flex-start; }
.hp-dialog .q-field { width: 100%; }
.hp-dialog .q-field__control { min-height: 40px; }
.hp-override-list {
  display: flex; flex-direction: column; gap: 6px; overflow-y: auto; max-height: 50vh;
}
.hp-dialog .hp-override-list button { flex: none; font-weight: 500; }
@media (max-width: 860px) { .hp-dialog .q-field__native { font-size: 16px; } }
"""
_REVEAL = """
setTimeout(() => {
  const field = document.getElementById('ng-%d');
  if (!field) return;
  field.scrollIntoView({block: 'center'});
  field.querySelector('input, .q-field__native, .q-checkbox')?.focus({preventScroll: true});
}, 200)
"""


@dataclass(frozen=True)
class Target:
    """A starting value that a scenario can override.

    Attributes:
        key: The override key in the config.
        path: Path of the value in the starting household.
        definition: How the value is entered.
        label: Name of the value with its section.
        shared: The value in Shared setup.
    """

    key: str
    path: Path
    definition: FieldDef
    label: str
    shared: Any


def _growth(owner: Any, key: str, path: Path, section: str, topic: str = "") -> Iterator[Target]:
    growth = getattr(owner, "growth", None)
    if not isinstance(growth, GrowthSetting):
        return
    words = f"{topic} growth above inflation" if growth.mode == "linked" else f"Yearly {topic}"
    label = " ".join((words if growth.mode == "linked" else f"{words} growth").split())
    yield Target(
        f"{key}.growth.rate",
        (*path, "growth", "rate"),
        field_def(growth, "rate"),
        f"{section} › {label[:1].upper()}{label[1:]}",
        growth.rate,
    )


def _scalars(
    owner: Any, key: str, path: Path, section: str, *, strict: bool = False, job: bool = False
) -> Iterator[Target]:
    hints = get_type_hints(type(owner)) if strict else {}
    for name in field_names(owner):
        value = getattr(owner, name)
        definition = field_def(owner, name)
        if name in _SKIPPED or definition.readonly or definition.kind not in _KINDS:
            continue
        if not isinstance(value, int | float | str) or not is_visible(definition, owner):
            continue
        if strict and hints.get(name) not in (float, int, bool, str):
            continue
        label = _JOB_LABELS.get(name, definition.label) if job else definition.label
        yield Target(f"{key}.{name}", (*path, name), definition, f"{section} › {label}", value)


def targets(household: StartingHousehold) -> dict[str, Target]:
    """Return the scalar starting values a scenario can override, by key."""
    found: list[Target] = []
    for section, title in _SECTIONS.items():
        owner = getattr(household, section)
        if is_dataclass(owner):
            found.extend(_scalars(owner, section, (section,), title, strict=True))
        if section == "mortgage" and household.mortgage and household.mortgage.remortgage:
            path = ("mortgage", "remortgage")
            remortgage = household.mortgage.remortgage
            found.extend(_scalars(remortgage, "mortgage.remortgage", path, "Remortgage"))
    for i, member in enumerate(household.members):
        key = f"members.{member.id}"
        definition = field_def(member, "pension_gbp")
        found.append(
            Target(
                f"{key}.pension_gbp",
                ("members", i, "pension_gbp"),
                definition,
                f"{member.name} › {definition.label}",
                member.pension_gbp,
            )
        )
        if member.current_job is not None:
            job, title = member.current_job.config, f"{member.name}'s job"
            path = ("members", i, "current_job", "config")
            found.extend(_scalars(job, f"{key}.current_job", path, title, job=True))
            found.extend(_growth(job, f"{key}.current_job", path, title, "salary"))
    for i, item in enumerate(household.spending.items):
        key, path = f"spending.items.{item.id}", ("spending", "items", i)
        found.extend(_scalars(item, key, path, item.name))
        found.extend(_growth(item, key, path, item.name))
    for i, pot in enumerate(household.savings_pots):
        key, path = f"savings_pots.{pot.id}", ("savings_pots", i)
        found.extend(_scalars(pot, key, path, pot.name))
        found.extend(_growth(pot, key, path, pot.name))
    return {target.key: target for target in found}


def _fits(target: Target | None, value: Any) -> bool:
    if target is None or value is None:
        return False
    if isinstance(target.shared, bool) or isinstance(value, bool):
        return isinstance(target.shared, bool) and isinstance(value, bool)
    if isinstance(target.shared, str):
        return isinstance(value, str)
    return isinstance(value, int | float)


def editable(household: StartingHousehold, overrides: tuple[Override, ...]) -> dict[str, Target]:
    """Return the targets of the overrides that the form can edit, by key."""
    if not overrides:
        return {}
    known = targets(household)
    return {o.key: known[o.key] for o in overrides if _fits(known.get(o.key), o.value)}


def applied(household: StartingHousehold, overrides: tuple[Override, ...]) -> StartingHousehold:
    """Return the household with the editable overrides applied, even if invalid."""
    chosen = editable(household, overrides)
    for o in overrides:
        if o.key in chosen:
            household = replace_at(household, chosen[o.key].path, o.value)
    return household


def _other_label(household: StartingHousehold, key: str) -> str:
    """Name an override that the form cannot edit."""
    parts = key.split(".")
    entries: tuple[Any, ...] = ()
    used = 0
    if parts[0] == "members":
        entries, used = household.members, 1
    elif parts[0] == "savings_pots":
        entries, used = household.savings_pots, 1
    elif parts[:2] == ["spending", "items"]:
        entries, used = household.spending.items, 2
    if used and len(parts) > used:
        entry = next((e for e in entries if e.id == parts[used]), None)
        name = entry.name if entry is not None else readable(parts[used])
        return " › ".join([name, *(readable(p) for p in parts[used + 1 :])])
    return " › ".join(readable(p) for p in parts)


def describe(
    household: StartingHousehold,
    override: Override,
    chosen: dict[str, Target],
    calendar: Calendar,
) -> str:
    """Describe one override beside its shared value."""
    target = chosen.get(override.key)
    if target is None:
        state = "removed" if override.value is None else "changed"
        return f"{_other_label(household, override.key)}: {state}"
    new = shared.show_value(target.definition, override.value, calendar)
    old = shared.show_value(target.definition, target.shared, calendar)
    return f"{target.label}: {new} (shared {old})"


def _resolve(config: EventHousehold, overrides: tuple[Override, ...]) -> None:
    probe = EventScenario("probe", (), (), overrides)
    resolve_scenarios(replace(config, scenarios=(probe,)))


def _fails(config: EventHousehold, overrides: tuple[Override, ...]) -> bool:
    try:
        _resolve(config, overrides)
    except ConfigError:
        return True
    return False


def culprit(config: EventHousehold, overrides: tuple[Override, ...]) -> Override | None:
    """Return the override whose removal lets the scenario's household resolve."""
    for i, o in enumerate(overrides):
        if not _fails(config, (*overrides[:i], *overrides[i + 1 :])):
            return o
    return None


class _OverrideForm(EditableForm):
    """A form holding only the overridden fields."""

    def __init__(
        self,
        shell: Shell,
        key: str,
        value: StartingHousehold,
        calendar: Calendar,
        chosen: dict[str, Target],
        on_change: Callable[[Any], None],
    ) -> None:
        self.chosen = chosen
        self.cards: dict[str, ui.element] = {}
        super().__init__(shell, key, value, value, calendar, on_change)

    def _collect(self, owner: Any, path: Path, group: str, heading: str) -> None:
        for target in self.chosen.values():
            definition = replace(target.definition, optional=False, visible=None)
            self._add("", target.path, definition, target.label, "")

    def _render_group(self, name: str, entries: list[Any]) -> list[Any]:
        controls = []
        pairs = zip(self.chosen.values(), entries, strict=True)
        for target, (path, definition, label, _) in pairs:
            with box("hp-override") as card:
                self._controls[path] = self._plain_field(path, definition, label)
            self.cards[target.key] = card
            controls.append(self._controls[path])
        return controls

    def _mark_edits(self) -> None:
        for reset in self._resets.values():
            reset.set_visibility(False)

    def _sync_dependents(self, path: Path) -> Any:
        return self.value

    def _applies(self, path: Path) -> bool:
        return True

    def _changed(self, value: Any) -> None:
        self._refresh_month_hints()
        self._notify(value)


def _store(shell: Shell, overrides: tuple[Override, ...]) -> None:
    state = shell.state
    assert state.config is not None
    config, scenario = shared.current(shell)
    household = shared.with_scenario(config, replace(scenario, overrides=overrides))
    state.config = replace(state.config, household=household)
    state.error = None


def _engine_problem(
    config: EventHousehold, overrides: tuple[Override, ...], calendar: Calendar
) -> tuple[str | None, str]:
    """Return the key of the override at fault, if known, and the engine's problem."""
    from app.inputs.validation import _detail, override_message, readable_message

    try:
        check_starting_household(config.household, "household")
    except ConfigError:
        return None, ""
    try:
        _resolve(config, overrides)
    except ConfigError as error:
        found = culprit(config, overrides)
        target = editable(config.household, overrides).get(found.key) if found else None
        if target is None:
            return None, readable_message(_detail(error), config.household, calendar, {})
        return target.key, override_message(error, config.household, target, calendar)
    return None, ""


def _pick(shell: Shell, options: dict[str, str], choose: Callable[[str], None]) -> None:
    with shell.root:
        dialog = ui.dialog()
    dialog.on("hide", dialog.delete)
    choices: dict[str, ui.element] = {}

    def chosen(key: str) -> None:
        dialog.close()
        dialog.clear()
        choose(key)

    def narrow(query: str | None) -> None:
        words = (query or "").lower().split()
        found = False
        for key, choice in choices.items():
            shown = all(word in options[key].lower() for word in words)
            choice.set_visibility(shown)
            found = found or shown
        empty.set_visibility(not found)

    with dialog, box("hp-dialog"):
        text("Override a starting value", tag="h2")
        text(f"The new value applies to {shell.state.selected} only.", "hp-muted")
        if options:
            search = ui.input("Search starting values", on_change=lambda e: narrow(e.value))
            search.props("outlined clearable").mark("override-search")
            with box("hp-override-list"):
                for key, label in options.items():
                    choice = button(label, partial(chosen, key), "hp-choice")
                    choices[key] = choice.mark(f"pick-override:{key}")
                empty = text("No matching values", "hp-muted")
                empty.set_visibility(False)
        else:
            text("Every available value already has an override.", "hp-muted")
        with box("hp-dialog-actions"):
            button("Cancel", dialog.close)
    dialog.open()


def _undo(key: str, label: str, drop: Callable[[str], None]) -> None:
    control = button("Use shared value", partial(drop, key)).mark(f"drop-override:{key}")
    control.props["aria-label"] = f"Use shared value for {label}"


def render(shell: Shell, on_change: Callable[[], None]) -> None:
    """Draw the household overrides of the selected scenario."""
    config, scenario = shared.current(shell)
    calendar = Calendar(shell.state.period.start)
    form_key = f"{KEY_PREFIX}{scenario.name}"
    current = scenario.overrides
    chosen = editable(config.household, current)
    form: _OverrideForm | None = None
    flagged: set[Path] = set()

    def latest() -> tuple[Override, ...]:
        return shared.current(shell)[1].overrides

    def change(overrides: tuple[Override, ...]) -> None:
        _store(shell, overrides)
        shell.refresh_banner()
        shell.refresh_inputs()

    def add(key: str) -> None:
        target = targets(shared.current(shell)[0].household)[key]
        change((*latest(), Override(key, target.shared)))
        for element in shell.inputs.descendants():
            if f"override:{key}" in getattr(element, "_markers", ()):
                shell.root.client.run_javascript(_REVEAL % element.id)
                return

    def drop(key: str) -> None:
        if key in chosen:
            shell.runner.validation._entries.pop(
                (f"{KEY_PREFIX}{shell.state.selected}", chosen[key].path), None
            )
        change(tuple(o for o in latest() if o.key != key))

    def pick() -> None:
        taken = {o.key for o in latest()}
        known = targets(shared.current(shell)[0].household)
        _pick(shell, {k: t.label for k, t in known.items() if k not in taken}, add)

    def check() -> None:
        key, message = _engine_problem(shared.current(shell)[0], latest(), calendar)
        if form is not None:
            for path in flagged:
                form._check(form._controls[path], value_at(form.value, path))
            flagged.clear()
            if form.problems:
                message = ""
            elif key in chosen:
                path = chosen[key].path
                form._flag(form._controls[path], message)
                flagged.add(path)
                message = ""
        error.set_text(message)
        error.set_visibility(bool(message))

    def update(value: Any) -> None:
        _store(
            shell,
            tuple(
                Override(o.key, value_at(value, chosen[o.key].path)) if o.key in chosen else o
                for o in latest()
            ),
        )
        check()
        on_change()
        shell.refresh_banner()

    ui.html(CSS, sanitize=False, tag="style")
    with box("hp-overrides").mark("overrides"):
        with box("hp-overrides-head"):
            text(TITLE, tag="h3")
            button("+ Add override", pick).mark("add-override")
        if not current:
            text(
                "No overrides. This scenario uses the shared starting values. "
                "Add one to try a different value here.",
                "hp-muted",
            )
        error = text("", "hp-timeline-error").props("role=alert").mark("override-error")
        error.set_visibility(False)
        if chosen:
            household = applied(config.household, current)
            form = _OverrideForm(shell, form_key, household, calendar, chosen, update)
            for key, target in chosen.items():
                with form.cards[key].mark(f"override:{key}"):
                    old = shared.show_value(target.definition, target.shared, calendar)
                    text(f"Shared value: {old}", "hp-muted")
                    _undo(key, target.label, drop)
            ui.run_javascript(KEEP_IN_PLACE)
        for o in current:
            if o.key not in chosen:
                with box("hp-override"):
                    text(describe(config.household, o, chosen, calendar))
                    _undo(o.key, _other_label(config.household, o.key), drop)
    if current:
        check()
