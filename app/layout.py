"""The app shell: top bar, status banner, columns, and mobile tabs."""

from __future__ import annotations

from functools import partial

from nicegui import ui

from app import inputs, results
from app.adapter import run_scenarios
from app.models import ModelsArea
from app.models.links import add_links, register_pages
from app.models.style import CSS as MODELS_CSS
from app.results.charts import CSS as CHARTS_CSS
from app.run import RunControls
from app.save_dialog import SaveDialog
from app.state import AppState
from app.style import ACCENT, CSS, box, button, text


class Shell:
    """The page for one app session.

    In the top bar, `SaveDialog` fills `save_export` and `RunControls` fills `run_controls`.
    The two planner columns draw the sections in `inputs.SECTIONS` and `results.SECTIONS`.
    """

    def __init__(self, state: AppState) -> None:
        self.state = state
        register_pages()
        ui.colors(primary=ACCENT)
        ui.add_css(CSS + CHARTS_CSS + MODELS_CSS)
        self._run_buttons: list[ui.element] = []
        self.runner = RunControls(self)
        self.root = box("hp")
        with self.root:
            with box("hp-top", "header"):
                with box("hp-bar"):
                    with box("hp-brand"):
                        text("Household Planner", tag="h1")
                        self.set_name = text(state.set_name, "hp-muted")
                    with box("hp-areas hp-desktop", "nav").props('aria-label="Area"'):
                        self._areas = {
                            area: text(label, "hp-tab", "button")
                            .on("click", partial(self.show, area))
                            .mark(f"area:{area}")
                            for area, label in (("inputs", "Planner"), ("models", "Models"))
                        }
                    self.save_export = box("hp-slot")
                    self.saver = SaveDialog(self)
                    self.run_controls = box("hp-slot")
                    self.runner.render_controls()
                    self._run_buttons.append(self.run_button("hp-desktop"))
                self.banner = box("hp-banner").props("role=status")
            with box("hp-layout", "main"):
                self.inputs = box("hp-pane hp-inputs", "aside")
                self.results = box("hp-pane hp-results", "section")
            self.models = ModelsArea(self)
            with box("hp-mobile", "nav"):
                self._tabs = {
                    pane: button(label, partial(self.show, pane)).mark(f"pane:{pane}")
                    for pane, label in (
                        ("inputs", "Inputs"),
                        ("results", "Results"),
                        ("models", "Models"),
                    )
                }
                self._run_buttons.append(self.run_button(label="Run"))
        self.show("inputs")
        self.refresh()

    def run_button(self, classes: str = "", label: str = "Run simulation") -> ui.element:
        """Create a button that starts a run."""
        element = button(label, self.start_run, f"hp-primary {classes}")
        self.runner.enable(element)
        return element

    def show(self, pane: str) -> None:
        """Show the Models area, or the planner with one column on mobile."""
        before = self.root.props.get("data-pane")
        self.root.props(f"data-pane={pane}")
        for name, tab in self._tabs.items():
            tab.props(f"aria-current={'page' if name == pane else 'false'}")
        area = "models" if pane == "models" else "inputs"
        for name, tab in self._areas.items():
            tab.props(f"aria-current={'page' if name == area else 'false'}")
        if pane == "models":
            self.models.open()
        else:
            self.models.leave()
        if before is not None and (before == "models") != (pane == "models"):
            self.root.client.run_javascript("window.scrollTo(0, 0)")

    def select(self, name: str | None) -> None:
        """Select a scenario, or Shared setup for `None`."""
        self.state.selected = name
        if name is None:
            from app.inputs import SETUP, show_shared_tab

            show_shared_tab(self, SETUP)
        self.refresh_inputs()

    def refresh(self) -> None:
        """Redraw the banner and both columns."""
        self.refresh_banner()
        self.refresh_inputs()
        self.refresh_results()

    def refresh_banner(self) -> None:
        """Redraw the status banner and update the Run buttons."""
        for element in self._run_buttons:
            self.runner.enable(element)
        self.runner.render_banner()
        add_links(self)
        if self.root.props.get("data-pane") == "models":
            self.models.refresh()

    def refresh_inputs(self) -> None:
        """Redraw the inputs column."""
        self.inputs.clear()
        with self.inputs:
            inputs.render(self)
            self.runner.add_checkboxes()
            add_links(self)

    def refresh_results(self) -> None:
        """Redraw the results column."""
        self.results.clear()
        with self.results:
            results.render(self)
            self.runner.update_results()
        self.saver.refresh()

    async def start_run(self) -> None:
        """Simulate the included scenarios in the background and show the results."""
        await self.runner.start(run_scenarios)
