"""Collapsed spending items and savings pots in Starting setup."""

from __future__ import annotations

from dataclasses import replace
from functools import cache, partial
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

from nicegui import ui

from app.adapter import load_inputs
from app.edits import Path, value_at
from app.inputs.form import month_label
from app.inputs.household import EditableForm
from app.style import box, button, text
from household_planner.calendar import Calendar
from household_planner.config import ConfigError, SavingsPot, SpendingItem

if TYPE_CHECKING:
    from app.layout import Shell

CSS = """
.hp-entry { grid-column: 1 / -1; border: 1px solid var(--line); border-radius: 9px; background: var(--surface); }
.hp-entry > summary {
  display: list-item; list-style: disclosure-closed inside; padding: 10px 12px;
  font-weight: 650; cursor: pointer; min-height: 40px;
}
.hp-entry[open] > summary { list-style-type: disclosure-open; }
.hp-entry-body { display: flex; flex-direction: column; gap: 10px; padding: 0 12px 12px; }
.hp-entry-fields {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 170px), 1fr));
  gap: 12px;
}
.hp-entry .hp-btn { min-height: 40px; align-self: flex-start; }
.hp-dialog button { min-height: 40px; }
@media (max-width: 860px) {
  .hp-entry-fields { grid-template-columns: minmax(0, 1fr); }
}
"""

ITEMS = ("spending", "items")
POTS = ("savings_pots",)
ITEM_EMPTY = "No spending items. Add one for a named cost such as holidays or gifts."
POT_EMPTY = "No savings pots. Add one to save toward a target."
POT_NOTE = "Savings pots set money aside and keep it as savings. They earn no return."
_IS_OPEN = "(e) => emit(e.currentTarget.open)"
_ROWS: WeakKeyDictionary[Any, dict[tuple[str, str], tuple[Any, Any]]] = WeakKeyDictionary()


def _money(value: float) -> str:
    return f"£{value:,.0f}"


def _growth_text(setting: Any) -> str:
    if setting is None:
        return "No growth"
    if setting.mode == "linked":
        extra = f" {setting.rate * 100:+.2f}%" if setting.rate else ""
        return f"Linked to {setting.driver.upper()}{extra}"
    return f"{setting.rate * 100:.2f}% a year"


def item_summary(item: SpendingItem, calendar: Calendar) -> str:
    """Return the one-line summary of a spending item."""
    until = (
        "ongoing" if item.end is None else f"until {month_label(calendar.month_at(item.end - 1))}"
    )
    return f"{_money(item.monthly_gbp)} a month · {until} · {_growth_text(item.growth)}"


def pot_summary(pot: SavingsPot) -> str:
    """Return the one-line summary of a savings pot."""
    return f"{_money(pot.monthly_gbp)} a month up to {_money(pot.target_gbp)}"


@cache
def _example() -> Any:
    return load_inputs().household.household


def _taken(household: Any) -> set[str]:
    return {item.id for item in household.spending.items} | {
        pot.id for pot in household.savings_pots
    }


def unique_id(household: Any, prefix: str) -> str:
    """Return an unused spending item or savings pot id."""
    taken = _taken(household)
    if prefix not in taken:
        return prefix
    number = 2
    while f"{prefix}_{number}" in taken:
        number += 1
    return f"{prefix}_{number}"


def template_item(household: Any) -> SpendingItem:
    """Return a spending item copied from an existing item or the synthetic example."""
    source = household.spending.items[0] if household.spending.items else None
    if source is None:
        example = _example().spending.items
        source = example[0] if example else None
    if source is None:
        raise ConfigError("No spending item is available to copy.")
    return replace(source, id=unique_id(household, "item"), name="New spending item", end=None)


def template_pot(household: Any) -> SavingsPot:
    """Return a savings pot copied from an existing pot or the synthetic example."""
    source = household.savings_pots[0] if household.savings_pots else None
    if source is None:
        example = _example().savings_pots
        source = example[0] if example else None
    if source is None:
        raise ConfigError("No savings pot is available to copy.")
    return replace(source, id=unique_id(household, "pot"), name="New savings pot")


def _set_household(config: Any, household: Any) -> Any:
    return replace(config, household=replace(config.household, household=household))


def add_item(shell: Shell) -> None:
    """Add a spending item copied from an existing item or the synthetic example."""
    state = shell.state
    assert state.config is not None
    household = state.config.household.household
    item = template_item(household)
    spending = replace(household.spending, items=(*household.spending.items, item))
    state.config = _set_household(state.config, replace(household, spending=spending))
    state.error = None
    shell.state.open_sections[f"household.item.{item.id}"] = True
    shell.refresh_inputs()
    shell.refresh_banner()


def add_pot(shell: Shell) -> None:
    """Add a savings pot copied from an existing pot or the synthetic example."""
    state = shell.state
    assert state.config is not None
    household = state.config.household.household
    pot = template_pot(household)
    state.config = _set_household(
        state.config, replace(household, savings_pots=(*household.savings_pots, pot))
    )
    state.error = None
    shell.state.open_sections[f"household.pot.{pot.id}"] = True
    shell.refresh_inputs()
    shell.refresh_banner()


def remove_item(shell: Shell, item_id: str) -> None:
    """Remove one spending item."""
    state = shell.state
    assert state.config is not None
    household = state.config.household.household
    items = tuple(item for item in household.spending.items if item.id != item_id)
    spending = replace(household.spending, items=items)
    state.config = _set_household(state.config, replace(household, spending=spending))
    state.error = None
    shell.refresh_inputs()
    shell.refresh_banner()


def remove_pot(shell: Shell, pot_id: str) -> None:
    """Remove one savings pot."""
    state = shell.state
    assert state.config is not None
    household = state.config.household.household
    pots = tuple(pot for pot in household.savings_pots if pot.id != pot_id)
    state.config = _set_household(state.config, replace(household, savings_pots=pots))
    state.error = None
    shell.refresh_inputs()
    shell.refresh_banner()


def _body(form: EditableForm, name: str) -> ui.element | None:
    group = form._group_elements.get(name)
    if group is None:
        return None
    return next((child for child in group[0] if "hp-fields" in child.classes), None)


def _controls(form: EditableForm, prefix: Path) -> list[Any]:
    found = []
    for path, control in form._controls.items():
        if path[: len(prefix)] != prefix:
            continue
        if len(path) > len(prefix) + 1 and path[len(prefix)] == "growth":
            continue
        found.append(control)
    return found


def _move_control(control: Any, target: ui.element) -> None:
    element = control.element
    slot = element.parent_slot
    parent = None if slot is None else slot.parent
    if parent is not None and "hp-growth" in parent.classes:
        parent.move(target)
        return
    element.move(target)


def _baseline_ids(form: EditableForm, path: Path) -> set[str]:
    try:
        return {entry.id for entry in value_at(form._baseline, path)}
    except (AttributeError, IndexError, KeyError, TypeError):
        return set()


def _remember(shell: Shell, key: str, details: ui.element, default: bool) -> None:
    sections = shell.state.open_sections
    if sections.get(key, default):
        details.props("open")
    else:
        details.props(remove="open")
    details.on("toggle", lambda e: sections.__setitem__(key, bool(e.args)), js_handler=_IS_OPEN)


def _confirm_remove(shell: Shell, title: str, detail: str, action: Any, marker: str) -> None:
    with ui.dialog() as dialog, ui.card().classes("hp-dialog"):
        text(title)
        text(detail)
        with box("hp-dialog-actions"):
            button("Cancel", dialog.close)
            button("Remove", partial(_finish_remove, dialog, action)).mark(marker)
    dialog.open()


def _finish_remove(dialog: ui.dialog, action: Any) -> None:
    dialog.close()
    action()


def _hide_headings(body: ui.element, names: set[str]) -> None:
    for child in list(body):
        if "hp-sub" in child.classes and getattr(child, "text", None) in names:
            child.set_visibility(False)


def _move_more(form: EditableForm, prefix: Path, body: ui.element) -> None:
    path = (*prefix, "growth", "variation_std")
    control = form._controls.get(path)
    if control is None:
        return
    with body:
        details = box("hp-entry hp-more", "details")
        with details:
            text("More details", tag="summary")
            with box("hp-entry-body"):
                slot = box("hp-entry-fields")
    control.element.move(slot)
    details.props(remove="open")


def _wrap_list(
    shell: Shell,
    form: EditableForm,
    *,
    section: str,
    path: Path,
    entries: tuple[Any, ...],
    heading: str,
    empty: str,
    add_label: str,
    add: Any,
    add_marker: str,
    kind: str,
    summary_of: Any,
    remove: Any,
    remove_label: str,
    extra_note: str = "",
    more: bool = False,
) -> None:
    body = _body(form, section)
    if body is None:
        return
    empty_control = form._controls.get(path)
    if empty_control is not None:
        empty_control.element.set_visibility(False)
    names = (
        {entry.name for entry in entries}
        | {f"Spending item {index}" for index in range(1, len(entries) + 1)}
        | {f"Savings pot {index}" for index in range(1, len(entries) + 1)}
    )
    _hide_headings(body, names)
    loaded = _baseline_ids(form, path)
    with body:
        text(heading, "hp-sub")
        if extra_note:
            text(extra_note, "hp-note")
        if not entries:
            text(empty, "hp-note").mark(f"{kind}-empty")
        for index, entry in enumerate(entries):
            prefix = (*path, index)
            details = box("hp-entry", "details").mark(f"{kind}:{entry.id}")
            with details:
                with text(entry.name or heading, tag="summary") as title:
                    summary = text(summary_of(entry), "hp-summary", "span")
                    if entry.id not in loaded:
                        text("New", "hp-badge hp-own", "span")
                _ROWS.setdefault(form, {})[(kind, entry.id)] = (title, summary)
                with box("hp-entry-body") as entry_body:
                    fields = box("hp-entry-fields")
                    for control in _controls(form, prefix):
                        _move_control(control, fields)
                    if more:
                        _move_more(form, prefix, entry_body)
                    button(
                        remove_label,
                        partial(
                            _confirm_remove,
                            shell,
                            f"Remove {entry.name or heading}?",
                            "This entry will be left out of the starting setup.",
                            partial(remove, shell, entry.id),
                            f"confirm-remove-{kind}:{entry.id}",
                        ),
                    ).mark(f"remove-{kind}:{entry.id}")
            _remember(shell, f"household.{kind}.{entry.id}", details, False)
        button(add_label, partial(add, shell)).mark(add_marker)


def refresh(form: EditableForm, household: Any, calendar: Calendar) -> None:
    """Update collapsed item and pot titles and summaries after an edit."""
    rows = _ROWS.get(form, {})
    for item in household.spending.items:
        row = rows.get(("item", item.id))
        if row is None:
            continue
        row[0].set_text(item.name or "Spending items")
        row[1].set_text(item_summary(item, calendar))
    for pot in household.savings_pots:
        row = rows.get(("pot", pot.id))
        if row is None:
            continue
        row[0].set_text(pot.name or "Savings pots")
        row[1].set_text(pot_summary(pot))


def attach(shell: Shell, form: EditableForm) -> None:
    """Show spending items and savings pots as collapsed entries."""
    ui.add_css(CSS)
    _ROWS[form] = {}
    state = shell.state
    assert state.config is not None
    household = state.config.household.household
    calendar = Calendar(state.period.start)
    _wrap_list(
        shell,
        form,
        section="Monthly spending",
        path=ITEMS,
        entries=household.spending.items,
        heading="Spending items",
        empty=ITEM_EMPTY,
        add_label="+ Add spending item",
        add=add_item,
        add_marker="add-item",
        kind="item",
        summary_of=lambda item: item_summary(item, calendar),
        remove=remove_item,
        remove_label="Remove item",
        more=True,
    )
    _wrap_list(
        shell,
        form,
        section="Emergency fund and savings pots",
        path=POTS,
        entries=household.savings_pots,
        heading="Savings pots",
        empty=POT_EMPTY,
        add_label="+ Add savings pot",
        add=add_pot,
        add_marker="add-pot",
        kind="pot",
        summary_of=pot_summary,
        remove=remove_pot,
        remove_label="Remove pot",
        extra_note=POT_NOTE,
    )
