"""Creating, renaming, duplicating, and deleting scenarios."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary, WeakSet

from nicegui import ui

from app.edits import add_scenario, delete_scenario, rename_scenario
from app.inputs.editor import ORIGINS
from app.inputs.household import ON_RESET_ALL
from app.results.compare import REFERENCE_KEY
from app.style import box, button, dot, text
from household_planner.config import EventScenario

if TYPE_CHECKING:
    from app.layout import Shell

CSS = """
.hp-scenario { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.hp-scenario-row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.hp-scenario-row .q-field { flex: 1 1 100%; min-width: 0; }
.hp-scenario-row .hp-btn { flex: 1; padding: 7px 12px; }
.hp button.hp-danger { color: var(--err); }
.hp-dialog {
  background: var(--surface); color: var(--ink); border-radius: 12px; padding: 20px;
  width: min(480px, calc(100vw - 24px)); max-height: calc(100vh - 40px); overflow-y: auto;
  display: flex; flex-direction: column; gap: 10px; font-family: inherit;
}
.hp-dialog h2 { margin: 0; font-size: 18px; font-weight: 650; line-height: 1.3; }
.hp-dialog button {
  font: inherit; color: var(--ink); background: var(--surface); border: 1px solid var(--line);
  border-radius: 8px; padding: 8px 14px; min-height: 40px; cursor: pointer; font-weight: 600;
}
.hp-dialog button.hp-choice { display: flex; align-items: center; gap: 10px; text-align: left; overflow-wrap: anywhere; }
.hp-dialog button.hp-choice:hover { background: var(--soft); }
.hp-dialog button.hp-primary { background: var(--accent); border-color: var(--accent); color: #fff; }
.hp-dialog-actions { display: flex; justify-content: flex-end; gap: 8px; flex-wrap: wrap; }
.hp-new { align-self: flex-start; }
.hp-inputs:has(.hp-editor) .hp-scenario { display: none; }
@media (max-width: 860px) {
  .hp-scenario-row .q-field__native { font-size: 16px; }
}
"""

_PENDING: WeakKeyDictionary[Any, dict[str, str]] = WeakKeyDictionary()
_READY: WeakSet[Any] = WeakSet()
_BASELINES: WeakKeyDictionary[Any, Any] = WeakKeyDictionary()


def _scenarios(shell: Shell) -> tuple[EventScenario, ...]:
    assert shell.state.config is not None
    return shell.state.config.household.scenarios


def _store(
    shell: Shell, scenarios: tuple[EventScenario, ...], selected: str, redraw: bool = True
) -> None:
    state = shell.state
    assert state.config is not None
    household = replace(state.config.household, scenarios=scenarios)
    state.config = replace(state.config, household=household)
    state.selected = selected
    state.error = None
    state.color(selected)
    if redraw:
        shell.refresh_inputs()
    shell.refresh_banner()


def add(shell: Shell, source: str | None = None) -> None:
    """Add a blank scenario or a copy of `source` and select it."""
    scenarios, name = add_scenario(_scenarios(shell), source)
    shell.runner.excluded.discard(name)
    _store(shell, scenarios, name)


def rename(shell: Shell, old: str, new: str, *, redraw: bool = True) -> None:
    """Rename a scenario and carry its settings to the new name."""
    scenarios = rename_scenario(_scenarios(shell), old, new)
    new = new.strip()
    if new == old:
        return
    state, runner = shell.state, shell.runner
    state.colors[new] = state.color(old)
    if old in runner.excluded:
        runner.excluded.discard(old)
        runner.excluded.add(new)
    settings = state.display_settings
    pending = _PENDING.setdefault(shell, {})
    if settings.get(REFERENCE_KEY) == old or pending.get("to") == old:
        if any(run.name == old for run in state.results) and settings.get(REFERENCE_KEY) == old:
            pending.update({"from": old, "to": new})
        elif pending.get("to") == old:
            pending["to"] = new
        else:
            settings[REFERENCE_KEY] = new
    origins = ORIGINS.setdefault(shell, {})
    origins[new] = origins.pop(old, old)
    prefix, moved = f"event.{old}.", f"event.{new}."
    for key in [k for k in state.open_sections if k.startswith(prefix)]:
        state.open_sections[moved + key.removeprefix(prefix)] = state.open_sections.pop(key)
    entries = runner.validation._entries
    for key, path in [slot for slot in entries if slot[0].startswith(prefix)]:
        entries[(moved + key.removeprefix(prefix), path)] = entries.pop((key, path))
    _store(shell, scenarios, new, redraw)


def delete(shell: Shell, name: str) -> None:
    """Delete a scenario and select its neighbour."""
    before = _scenarios(shell)
    index = next(i for i, s in enumerate(before) if s.name == name)
    scenarios = delete_scenario(before, name)
    shell.runner.excluded.discard(name)
    ORIGINS.get(shell, {}).pop(name, None)
    _store(shell, scenarios, scenarios[min(index, len(scenarios) - 1)].name)


def carry_reference(shell: Shell) -> None:
    """Move the reference to a renamed scenario once its new results exist."""
    pending = _PENDING.get(shell)
    if not pending:
        return
    settings = shell.state.display_settings
    names = {run.name for run in shell.state.results}
    if settings.get(REFERENCE_KEY) != pending["from"]:
        pending.clear()
    elif pending["to"] in names:
        settings[REFERENCE_KEY] = pending["to"]
        pending.clear()


def _reset(shell: Shell, previous: Any) -> None:
    if previous is not None:
        previous()
    state = shell.state
    origins = ORIGINS.pop(shell, {})
    excluded = shell.runner.excluded
    for new, old in origins.items():
        if new in excluded:
            excluded.discard(new)
            excluded.add(old)
        if state.selected == new:
            state.selected = old
        if state.display_settings.get(REFERENCE_KEY) == new:
            state.display_settings[REFERENCE_KEY] = old
    _PENDING.pop(shell, None)


def prepare(shell: Shell) -> None:
    """Keep the selection on an existing scenario before the inputs are drawn."""
    state = shell.state
    if _BASELINES.get(shell) is not state.baseline:
        _BASELINES[shell] = state.baseline
        ORIGINS.pop(shell, None)
    names = state.scenario_names
    if state.selected is not None and names and state.selected not in names:
        state.selected = names[0]
    if shell not in _READY:
        _READY.add(shell)
        ON_RESET_ALL[shell] = partial(_reset, shell, ON_RESET_ALL.get(shell))


def _dialog(shell: Shell) -> ui.dialog:
    with shell.root:
        dialog = ui.dialog()
    dialog.on("hide", dialog.delete)
    return dialog


def _choose(shell: Shell, dialog: ui.dialog, source: str | None) -> None:
    dialog.close()
    add(shell, source)


def open_new(shell: Shell) -> None:
    """Ask whether a new scenario is blank or a copy."""
    dialog = _dialog(shell)
    with dialog, box("hp-dialog"):
        text("New scenario", tag="h2")
        text("Every scenario starts from the shared setup.", "hp-muted")
        blank = box("hp-choice", "button").mark("blank-scenario")
        blank.on("click", partial(_choose, shell, dialog, None))
        with blank, box():
            text("Blank scenario")
            text("Only the shared events.", "hp-muted")
        for name in shell.state.scenario_names:
            choice = box("hp-choice", "button").mark(f"copy:{name}")
            choice.on("click", partial(_choose, shell, dialog, name))
            with choice:
                dot(shell.state.color(name))
                text(f"Copy of {name}", tag="span")
        with box("hp-dialog-actions"):
            button("Cancel", dialog.close)
    dialog.open()


def _confirm_delete(shell: Shell, name: str) -> None:
    dialog = _dialog(shell)

    def confirm() -> None:
        dialog.close()
        delete(shell, name)

    with dialog, box("hp-dialog"):
        text(f"Delete {name}?", tag="h2")
        text("This removes the scenario and its own events.", "hp-muted")
        with box("hp-dialog-actions"):
            button("Cancel", dialog.close)
            button("Delete", confirm, "hp-primary").mark("confirm-delete")
    dialog.open()


def render_new(shell: Shell) -> None:
    """Draw the New scenario button."""
    ui.html(CSS, sanitize=False, tag="style")
    button("+ New scenario", partial(open_new, shell), "hp-new").mark("new-scenario")


def _relabel(shell: Shell, old: str, new: str) -> None:
    """Show a renamed scenario in the scenario list without redrawing it."""
    for element in shell.inputs.descendants():
        if "hp-pick" in element.classes:
            for child in element:
                if isinstance(child, ui.label) and child.text == old:
                    child.set_text(new)
                    element.mark(new)
        elif "hp-include" in element.classes:
            if element.props.get("aria-label") == f"Include {old} in the next run":
                element.props["aria-label"] = f"Include {new} in the next run"
        elif isinstance(element, ui.label) and element.text.startswith(f"{old} uses "):
            element.set_text(new + element.text.removeprefix(old))
        elif "hp-inputs-head" in element.classes:
            element.set_visibility(shell.state.edited)
            for child in element:
                if isinstance(child, ui.label) and child.text == "Reset all edits":
                    if shell.state.edited:
                        child.props(remove="disabled")
                    else:
                        child.props("disabled")


def render(shell: Shell) -> None:
    """Draw the name and actions of the selected scenario."""
    name = shell.state.selected
    if name is None:
        return
    with box("hp-scenario"):
        text("Scenario name", "hp-label")
        with box("hp-scenario-row"):
            entry = ui.input(value=name).props("outlined dense").mark("scenario-name")
            entry.props["aria-label"] = "Scenario name"
            button("Duplicate", lambda: act(add)).mark("duplicate-scenario")
            remove = button("Delete", lambda: act(_confirm_delete), "hp-danger")
            remove.mark("delete-scenario")
            if len(shell.state.scenario_names) == 1:
                remove.props("disabled")
                remove.props["title"] = "At least one scenario must remain."
        problem = text("", "hp-problem").props("role=alert")

        start = [name]

        def apply(current: str, wanted: str) -> str:
            rename(shell, current, wanted, redraw=False)
            renamed = shell.state.selected or current
            if renamed != current:
                _relabel(shell, current, renamed)
            return renamed

        def commit() -> str | None:
            current = shell.state.selected
            if entry.is_deleted or current is None:
                return current
            try:
                renamed = apply(current, entry.value or "")
            except ValueError as error:
                problem.set_text(str(error))
                apply(current, start[0])
                return None
            problem.set_text("")
            return renamed

        def begin() -> None:
            if not problem.text and shell.state.selected is not None:
                start[0] = shell.state.selected

        def act(action: Callable[[Shell, str], None]) -> None:
            current = commit()
            if current is None:
                current = shell.state.selected
                if current is None:
                    return
                entry.set_value(current)
            action(shell, current)

        entry.on("focus", begin)
        entry.on_value_change(commit)
