"""The app shell: top bar, status banner, columns, and mobile tabs."""

from __future__ import annotations

import logging
from functools import partial

from nicegui import run, ui

from app import inputs, results
from app.adapter import run_scenarios
from app.state import AppState
from app.style import ACCENT, CSS, box, button, text

_LOG = logging.getLogger(__name__)


class Shell:
    """The page for one app session.

    Later areas fill `save_export` and `run_controls` in the top bar, and add sections to
    `inputs.SECTIONS` and `results.SECTIONS`.
    """

    def __init__(self, state: AppState) -> None:
        self.state = state
        ui.colors(primary=ACCENT)
        ui.add_css(CSS)
        self._run_buttons: list[ui.element] = []
        self.root = box("hp")
        with self.root:
            with box("hp-top", "header"):
                with box("hp-bar"):
                    with box("hp-brand"):
                        text("Household Planner", tag="h1")
                        text(state.set_name, "hp-muted")
                    self.save_export = box("hp-slot")
                    self.run_controls = box("hp-slot")
                    self._run_buttons.append(self.run_button("hp-desktop"))
                self.banner = box("hp-banner").props("role=status")
            with box("hp-layout", "main"):
                self.inputs = box("hp-pane hp-inputs", "aside")
                self.results = box("hp-pane hp-results", "section")
            with box("hp-mobile", "nav"):
                self._tabs = {
                    pane: button(label, partial(self.show, pane))
                    for pane, label in (("inputs", "Inputs"), ("results", "Results"))
                }
                self._run_buttons.append(self.run_button(label="Run"))
        self.show("inputs")
        self.refresh()

    def run_button(self, classes: str = "", label: str = "Run simulation") -> ui.element:
        """Create a button that starts a run."""
        element = button(label, self.start_run, f"hp-primary {classes}")
        self._enable(element)
        return element

    def _enable(self, element: ui.element) -> None:
        """Disable a Run button while a run is active or nothing can run."""
        if self.state.running or not self.state.scenario_names:
            element.props("disabled")
        else:
            element.props(remove="disabled")

    def show(self, pane: str) -> None:
        """Show the inputs or results column on mobile."""
        self.root.props(f"data-pane={pane}")
        for name, tab in self._tabs.items():
            tab.props(f"aria-current={'page' if name == pane else 'false'}")

    def select(self, name: str | None) -> None:
        """Select a scenario, or Shared setup for `None`."""
        self.state.selected = name
        self.refresh_inputs()

    def refresh(self) -> None:
        """Redraw the banner and both columns."""
        self.refresh_banner()
        self.refresh_inputs()
        self.refresh_results()

    def refresh_banner(self) -> None:
        """Redraw the status banner and update the Run buttons."""
        state = self.state
        for element in self._run_buttons:
            self._enable(element)
        self.banner.clear()
        self.banner.classes(remove="hp-error hp-stale")
        if state.stale:
            self.results.classes("hp-dim")
        else:
            self.results.classes(remove="hp-dim")
        with self.banner:
            if state.running:
                total = len(state.scenario_names)
                text(f"Running {state.current} ({state.completed + 1} of {total})")
                ui.linear_progress(state.completed / total, show_value=False)
            elif state.load_error or state.error:
                self.banner.classes("hp-error")
                prefix = "Could not load the inputs" if state.load_error else "The run failed"
                text(f"{prefix}: {state.load_error or state.error}")
            elif state.stale:
                self.banner.classes("hp-stale")
                text("Results are out of date. Inputs changed since the last run.")
                self.run_button(label="Run again")

    def refresh_inputs(self) -> None:
        """Redraw the inputs column."""
        self.inputs.clear()
        with self.inputs:
            inputs.render(self)

    def refresh_results(self) -> None:
        """Redraw the results column."""
        self.results.clear()
        with self.results:
            results.render(self)

    async def start_run(self) -> None:
        """Simulate every scenario in the background and show the results."""
        state = self.state
        if state.running or state.config is None or not state.scenario_names:
            return
        state.running, state.error = True, None
        names = state.scenario_names
        config = state.config
        self.show("results")
        try:
            finished = []
            runs = run_scenarios(config, names, n_paths=state.n_paths, seed=state.seed)
            for index, name in enumerate(names):
                state.current, state.completed = name, index
                self.refresh_banner()
                if index == 0:
                    self.refresh_results()
                finished.append(await run.io_bound(next, runs))
            state.results, state.ran_with = tuple(finished), config
        except Exception as error:  # noqa: BLE001 - the banner reports any failed run
            _LOG.exception("The simulation run failed.")
            state.error = str(error) or type(error).__name__
        finally:
            state.running = False
            self.refresh_banner()
            self.refresh_results()
