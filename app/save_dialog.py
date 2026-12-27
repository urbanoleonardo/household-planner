"""The Save & export dialog."""

from __future__ import annotations

import copy
from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING

from nicegui import ui

from app.storage import (
    STORAGE_ERRORS,
    Store,
    clean_name,
    household_yaml,
    market_yaml,
    results_csv,
)
from app.style import box, button, text
from household_planner.calendar import local_month
from household_planner.config import ConfigSet

if TYPE_CHECKING:
    from app.layout import Shell

EMPTY_LIST = "No saved sets yet. Enter a name above and choose Save to keep these inputs."

CSS = """
.hp.hp-dialog {
  min-height: 0; width: min(520px, calc(100vw - 24px)); max-width: none;
  max-height: calc(100dvh - 32px); overflow-y: auto; gap: 16px; padding: 20px;
  background: var(--surface); color: var(--ink); border-radius: 12px; overflow-wrap: anywhere;
}
.hp-dialog-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.hp-dialog-part { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.hp-save-row { display: flex; gap: 8px; align-items: center; }
.hp-save-row .q-field { flex: 1; min-width: 0; }
.hp-save-row .q-field__control, .hp-save-row .q-field__native { min-height: 40px; }
.hp-saved {
  display: flex; align-items: center; gap: 8px; padding: 8px 0;
  border-bottom: 1px solid var(--line);
}
.hp-saved-name { flex: 1; min-width: 0; }
.hp-saved .hp-btn { flex: none; padding: 6px 12px; }
.hp button.hp-danger { color: var(--err); }
.hp button.hp-danger-fill { background: var(--err); border-color: var(--err); color: #fff; }
.hp-exports { display: flex; flex-wrap: wrap; gap: 8px; }
.hp-dialog-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 8px; }
.hp-dialog-status { border-radius: 8px; padding: 8px 10px; background: var(--accent-soft); color: var(--accent); }
.hp-dialog-status.hp-error { background: var(--err-soft); color: var(--err); }
.hp-dialog-status:empty { display: none; }
@media (max-width: 860px) {
  .hp.hp-dialog { padding: 14px; gap: 14px; }
  .hp-save-row .q-field__native { font-size: 16px; }
  .hp-bar:has(.hp-save-open) { flex-wrap: nowrap; }
  .hp-bar .hp-save-open { padding: 6px 10px; font-size: 14px; white-space: nowrap; }
  .hp-exports .hp-btn { flex: 1 1 auto; }
}
"""


class SaveDialog:
    """Saves, loads, deletes, and exports sets for one app session."""

    def __init__(self, shell: Shell) -> None:
        self.shell = shell
        self.state = shell.state
        self.store = Store()
        self.baseline: ConfigSet | None = self.state.baseline
        self.baseline_name = self.state.set_name
        self._baseline_settings = copy.deepcopy(self.state.display_settings)
        self._deleted = False
        self._name = ""
        ui.add_css(CSS)
        with shell.root, ui.dialog() as self._dialog:
            self._body = box("hp hp-dialog").props('aria-label="Save & export"')
        if self.baseline is not None:
            with shell.save_export:
                button("Save & export", self.open, "hp-save-open")

    @property
    def unsaved(self) -> bool:
        """Whether loading another set would lose changes."""
        return self._deleted or self.state.edited

    def open(self) -> None:
        """Open the dialog."""
        current = self.state.set_name
        self._name = "My plan" if current == self.baseline_name else current
        self._show_main()
        self._dialog.open()

    def _report(self, message: str, *, error: bool = False) -> None:
        self._status.set_text(message)
        self._status.classes(replace=f"hp-dialog-status {'hp-error' if error else ''}")

    def _attempt(self, action: Callable[[], None], failure: str) -> None:
        """Run an action and show any storage error in the dialog."""
        try:
            action()
        except STORAGE_ERRORS as error:
            self._show_main()
            self._report(f"{failure}: {error}", error=True)

    def _show_main(self) -> None:
        self._body.clear()
        with self._body:
            with box("hp-dialog-head"):
                text("Save & export", tag="h2")
                button("Close", self._dialog.close)
            self._status = text("", "hp-dialog-status").props("role=status")
            self._save_part()
            self._sets = box("hp-dialog-part")
            self._exports = box("hp-dialog-part")
        self._show_run_parts()

    def _show_run_parts(self) -> None:
        for part, draw in ((self._sets, self._sets_part), (self._exports, self._export_part)):
            part.clear()
            with part:
                draw()

    def refresh(self) -> None:
        """Update an open dialog after the run state changes."""
        if self._dialog.value and not self._sets.is_deleted:
            self._show_run_parts()

    def _save_part(self) -> None:
        with box("hp-dialog-part"):
            text("Save these inputs as", tag="h3")
            with box("hp-save-row"):
                entry = ui.input(
                    value=self._name, on_change=lambda e: setattr(self, "_name", e.value or "")
                )
                entry.props('outlined dense aria-label="Set name"').mark("set-name")
                entry.on("keydown.enter", self.save)
                button("Save", self.save, "hp-primary").mark("save-set")
            text(
                f"Saves inputs, scenarios, and display settings. {self.baseline_name} is never "
                "overwritten.",
                "hp-muted",
            )

    def _sets_part(self) -> None:
        text("Saved sets", tag="h3")
        with box():
            self._row(self.baseline_name, "Baseline")
            try:
                entries = self.store.sets()
            except STORAGE_ERRORS as error:
                text(f"Could not read the saved sets: {error}", "hp-dialog-status hp-error")
                return
            for index, entry in enumerate(entries):
                when = f"Saved {entry.saved_at:%d %b %Y, %H:%M}"
                self._row(entry.name, when, str(index))
            if not entries:
                text(EMPTY_LIST, "hp-muted").style("padding-top: 8px")
        if self.state.running:
            text("Wait for the run to finish before loading a set.", "hp-muted")

    def _row(self, name: str, detail: str, key: str | None = None) -> None:
        with box("hp-saved"):
            with box("hp-saved-name"):
                text(name)
                text(detail, "hp-muted")
            load = button("Load", partial(self.load, None if key is None else name))
            load.props["aria-label"] = f"Load {name}"
            load.mark(f"load-{key or 'baseline'}")
            if self.state.running:
                load.props("disabled")
            if key is not None:
                remove = button("Delete", partial(self.delete, name), "hp-danger")
                remove.props["aria-label"] = f"Delete {name}"
                remove.mark(f"delete-{key}")

    def _export_part(self) -> None:
        text("Export", tag="h3")
        with box("hp-exports"):
            self._export(
                "Household (YAML)", "household.yaml", lambda: household_yaml(self._config())
            )
            self._export("Market (YAML)", "market.yaml", lambda: market_yaml(self._config()))
            results = self._export(
                "Results (CSV)", "results.csv", lambda: results_csv(self.state.results)
            )
        if not self.state.results:
            results.props("disabled")
            hint = "Results can be exported once the run finishes."
            text(
                hint if self.state.running else "Run a simulation to export results.",
                "hp-muted",
            )
        elif self.shell.runner.stale_reason:
            text("Results are out of date. The export holds the results shown.", "hp-muted")

    def _confirm(self, title: str, message: str, label: str, action: Callable[[], None]) -> None:
        self._body.clear()
        with self._body:
            text(title, tag="h2")
            text(message)
            with box("hp-dialog-actions"):
                button("Cancel", self._show_main)
                button(label, action, "hp-danger-fill").mark("confirm")

    def _config(self) -> ConfigSet:
        if self.state.config is None:
            raise ValueError("No inputs are loaded.")
        return self.state.config

    def save(self) -> None:
        """Save the current inputs, asking before overwriting a set."""
        try:
            name = clean_name(self._name)
            if name.casefold() == self.baseline_name.casefold():
                raise ValueError(f"Choose another name. {self.baseline_name} is read-only.")
            existing = self.store.find(name)
        except STORAGE_ERRORS as error:
            self._report(str(error), error=True)
            return
        if existing is None:
            self._save(name, False)
            return
        self._confirm(
            f"Overwrite {existing.name}?",
            "The saved inputs and display settings will be replaced by the current ones.",
            "Overwrite",
            partial(self._save, name, True),
        )

    def _save(self, name: str, overwrite: bool) -> None:
        def write() -> None:
            config = self._config()
            self.store.save(name, config, self.state.display_settings, overwrite=overwrite)
            self._keep(name, config)
            self.shell.refresh_inputs()
            self._name = name
            self._show_main()
            self._report(f"Saved {name}.")

        self._attempt(write, "Could not save the set")

    def _keep(self, name: str, config: ConfigSet) -> None:
        """Make a set the current one, which Reset all edits restores."""
        state = self.state
        state.baseline = config
        state.set_name = name
        self.shell.set_name.set_text(name)
        self._deleted = False

    def load(self, name: str | None) -> None:
        """Load a saved set or the baseline, asking before losing unsaved edits."""
        label = self.baseline_name if name is None else name
        if not self.unsaved:
            self._load(name)
            return
        self._confirm(
            f"Load {label}?",
            "Your unsaved changes will be lost.",
            "Load",
            partial(self._load, name),
        )

    def _load(self, name: str | None) -> None:
        def read() -> None:
            state = self.state
            if state.running:
                raise ValueError("Wait for the run to finish before loading a set.")
            if name is None and self.baseline is not None:
                label, config = self.baseline_name, self.baseline
                settings = copy.deepcopy(self._baseline_settings)
            else:
                label = name or self.baseline_name
                config, settings = self.store.load(label)
            state.config = config
            state.current_month = local_month()
            state.display_settings = settings
            state.error = None
            names = state.scenario_names
            for scenario in names:
                state.color(scenario)
            if state.selected is not None and state.selected not in names:
                state.selected = names[0] if names else None
            self._keep(label, config)
            self.shell.refresh()
            self._dialog.close()

        self._attempt(read, "Could not load the set")

    def delete(self, name: str) -> None:
        """Ask before deleting a saved set."""
        self._confirm(
            f"Delete {name}?",
            "This saved set will be removed. The inputs you have open stay as they are.",
            "Delete",
            partial(self._delete, name),
        )

    def _delete(self, name: str) -> None:
        def remove() -> None:
            self.store.delete(name)
            if name.casefold() == self.state.set_name.casefold():
                self._deleted = True
            self._show_main()
            self._report(f"Deleted {name}.")

        self._attempt(remove, "Could not delete the set")

    def _export(self, label: str, filename: str, content: Callable[[], str]) -> ui.element:
        def download() -> None:
            media_type = "text/csv" if filename.endswith(".csv") else "application/yaml"
            ui.download.content(content(), filename, media_type)
            self._report(f"Exported {filename}.")

        return button(label, download)
