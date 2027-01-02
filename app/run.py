"""Run controls: simulation size, included scenarios, progress, Cancel, and Try again."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterator
from dataclasses import replace
from typing import TYPE_CHECKING, Any, cast

from nicegui import run, ui
from nicegui.events import GenericEventArguments

from app.adapter import (
    DEFAULT_PATHS,
    ScenarioResult,
    StressOutcome,
    missing_stress_cases,
    run_one_stress,
    stress_sources_folder,
)
from app.fits import FITS_FOLDER, LoadedFits, driver_label, fixed_drivers, source_note
from app.inputs.scenarios import carry_reference
from app.inputs.validation import Validation
from app.outputs import stress_label
from app.style import box, button, text
from household_planner.stress_cases import CASES

if TYPE_CHECKING:
    from app.layout import Shell

_LOG = logging.getLogger(__name__)

FULL_PATHS = 50_000
SIZES: dict[int, str] = {
    DEFAULT_PATHS: f"Quick · {DEFAULT_PATHS:,} simulated futures",
    FULL_PATHS: f"Full · {FULL_PATHS:,} simulated futures",
}
"""The simulation sizes a user can choose."""

NONE_INCLUDED = "Tick at least one scenario under In run to run the simulation."

CSS = """
.hp-size { display: flex; align-items: center; gap: 8px; }
.hp select.hp-size-select {
  min-height: 40px; max-width: 100%; padding: 6px 10px; border: 1px solid #c4c9d0;
  border-radius: 8px; background: var(--surface); color: var(--ink); font: inherit;
  font-variant-numeric: tabular-nums; cursor: pointer;
}
.hp select.hp-size-select:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.hp-size-mobile { display: none; }
.hp-results.hp-dim > .hp-size-mobile { opacity: 1; }
.hp-scope-head { display: flex; justify-content: space-between; gap: 8px; }
.hp-scope-head > :last-child { min-width: 40px; text-align: center; white-space: nowrap; }
.hp-scope { display: flex; align-items: center; gap: 4px; }
.hp-scope > button.hp-pick { flex: 1; min-width: 0; }
.hp-include { flex: none; min-width: 40px; min-height: 40px; justify-content: center; }
.hp-include-none { color: #8a5a00; font-size: 13px; }
.hp-banner.hp-run {
  flex-direction: row; align-items: center; justify-content: space-between; gap: 12px;
}
.hp-run-body { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 6px; }
.hp-run-body .q-linear-progress { border-radius: 99px; }
.hp-banner.hp-run .hp-btn { flex: none; }
.hp-run-line { display: flex; justify-content: space-between; flex-wrap: wrap; gap: 2px 12px; }
.hp-progress { font-variant-numeric: tabular-nums; white-space: nowrap; }
.hp-fits { padding: 0; gap: 0; overflow-wrap: anywhere; }
.hp-fits > summary {
  display: list-item; list-style: disclosure-closed inside; padding: 10px 14px;
  cursor: pointer; min-height: 40px;
}
.hp-fits[open] > summary { list-style-type: disclosure-open; }
.hp-fits > summary:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.hp-fits-title { font-weight: 650; }
.hp-fits-line { display: block; font-size: 13px; color: var(--muted); }
.hp-fits-body {
  display: flex; flex-direction: column; gap: 8px; padding: 0 14px 12px; font-size: 13px;
}
.hp-fits-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.hp-fits-list strong { font-weight: 650; }
.hp-fits-body .hp-btn { align-self: flex-start; box-sizing: border-box; }
@media (max-width: 860px) {
  .hp-fits > summary { padding: 10px 12px; }
  .hp-fits-body { padding: 0 12px 12px; }
  .hp-size-mobile { display: flex; }
  .hp-size-mobile .hp-muted { white-space: nowrap; }
  .hp .hp-size-mobile select.hp-size-select { flex: 1; min-width: 0; font-size: 16px; }
  .hp-include { min-width: 44px; }
  .hp-banner.hp-run { padding: 6px 12px; font-size: 13px; line-height: 1.3; }
  .hp-banner.hp-run .hp-btn { padding: 6px 10px; }
}
"""

KEEP_STRESS_IN_PLACE = """
<script>
(() => {
  // Hold the stress section still while its content and the progress banner change.
  let held = null, top = 0, active = false, release = 0;
  const remember = () => {
    held = document.querySelector('.hp-stress');
    if (held) top = held.getBoundingClientRect().top;
  };
  document.addEventListener('scroll', remember, true);
  document.addEventListener('click', (event) => {
    if (event.target.closest?.('.hp-stress button')) { clearTimeout(release); remember(); active = true; }
  }, true);
  new MutationObserver((changes) => {
    if (!held?.isConnected) { remember(); return; }
    const inside = changes.some((c) => held.contains(c.target));
    const banner = changes.some((c) => c.target.closest?.('.hp-banner'));
    const running = !!document.querySelector('.hp-banner.hp-run');
    if (inside && running) active = true;
    if (active && (inside || banner) && held.offsetParent) {
      const change = held.getBoundingClientRect().top - top;
      if (change) window.scrollBy(0, change);
      clearTimeout(release);
      if (!running) release = setTimeout(() => { active = false; }, 300);
    }
    remember();
  }).observe(document, {childList: true, subtree: true});
})();
</script>
"""

Simulate = Callable[..., Iterator[ScenarioResult]]


def _children(element: ui.element) -> list[ui.element]:
    """Return the direct children of an element."""
    return list(element.default_slot.children)


def _label(element: ui.element) -> str | None:
    """Return the text of a label, or `None` for other elements."""
    return element.text if isinstance(element, ui.label) else None


def _log_leftover(task: asyncio.Future[Any]) -> None:
    """Report an error from a scenario that finished after its run was cancelled."""
    if not task.cancelled() and task.exception() is not None:
        _LOG.warning("A cancelled run ended with an error.", exc_info=task.exception())


def _driver_lines(fits: LoadedFits) -> tuple[str, ...]:
    """Summarize which drivers use fitted models."""
    if not fits:
        return ("No complete saved-fit set. A wealth range needs saved fits.",)
    fitted = ", ".join(loaded.label for loaded in fits.values())
    fixed = ", ".join(driver_label(driver) for driver in fixed_drivers(fits))
    if fixed:
        return (f"Fitted models: {fitted}.", f"Missing fits: {fixed}.")
    return (f"Fitted models: {fitted}.",)


class RunControls:
    """The run settings and the run itself for one app session."""

    def __init__(self, shell: Shell) -> None:
        self.shell = shell
        self.state = shell.state
        self.excluded: set[str] = set()
        self.ran_paths: int | None = None
        self.ran_names: tuple[str, ...] | None = None
        self.total = 0
        self.stressing = False
        self._stress_views: list[tuple[ui.element, Callable[[], None]]] = []
        self._cancel: asyncio.Event | None = None
        self._leftover: asyncio.Future[Any] | None = None
        self._sizes: list[ui.element] = []
        self._none_note: ui.label | None = None
        self._empty_note: ui.label | None = None
        self._empty_button: ui.element | None = None
        self._progress_body: ui.element | None = None
        self.validation = Validation(shell)
        ui.add_css(CSS)
        ui.add_head_html(KEEP_STRESS_IN_PLACE)

    def move_to(self, shell: Shell) -> None:
        """Show these run controls on a newer page, keeping a run in progress."""
        entries = self.validation._entries
        self.shell = shell
        self._sizes = []
        self._stress_views = []
        self._none_note = self._empty_note = self._empty_button = self._progress_body = None
        self.validation = Validation(shell)
        self.validation._entries = entries
        ui.add_css(CSS)
        ui.add_head_html(KEEP_STRESS_IN_PLACE)

    @property
    def included(self) -> tuple[str, ...]:
        """Names of the scenarios in the next run, in config order."""
        return tuple(name for name in self.state.scenario_names if name not in self.excluded)

    @property
    def stale_reason(self) -> str | None:
        """Why the results are out of date, or `None` while they are current."""
        state = self.state
        if not state.results:
            return None
        reasons = []
        if state.stale:
            reasons.append("Inputs")
        if self.ran_paths is not None and state.n_paths != self.ran_paths:
            reasons.append("The simulation size")
        if self.ran_names is not None and self.included != self.ran_names:
            reasons.append("The included scenarios")
        if state.fits.error is None and dict(state.fits.used) != dict(state.results[0].fits):
            reasons.append("The saved fits")
        if not reasons:
            return None
        if len(reasons) > 1:
            return "Inputs or run settings changed since the last run."
        return f"{reasons[0]} changed since the last run."

    def enable(self, element: ui.element) -> None:
        """Disable a Run button while a run is active or nothing can run."""
        if self.state.running or not self.included:
            element.props("disabled")
        else:
            element.props(remove="disabled")

    def render_controls(self) -> None:
        """Draw the simulation size in the top bar."""
        if self.state.config is None:
            return
        with self.shell.run_controls, box("hp-size hp-desktop"):
            self._size_picker("run-size")

    def _size_picker(self, marker: str) -> ui.element:
        """Create a picker for the simulation size."""
        options = dict(SIZES)
        current = self.state.n_paths
        options.setdefault(current, f"{current:,} simulated futures")
        if marker == "run-size-mobile":
            options = {
                size: label.removesuffix(" simulated futures") for size, label in options.items()
            }
        picker = box("hp-size-select", "select").props('aria-label="Simulation size"')
        with picker:
            for size, label in options.items():
                text(label, tag="option").props(f"value={size}")
        picker.props["value"] = str(current)
        picker.on("change", self._choose_size, js_handler="(e) => emit(e.target.value)")
        self._sizes = [other for other in self._sizes if not other.is_deleted]
        self._sizes.append(picker)
        return picker.mark(marker)

    def _choose_size(self, event: GenericEventArguments) -> None:
        """Use the chosen simulation size for the next run."""
        self.set_size(int(event.args))

    def set_size(self, n_paths: int) -> None:
        """Set the number of paths for the next run."""
        if n_paths == self.state.n_paths:
            return
        self.state.n_paths = n_paths
        for picker in self._sizes:
            if not picker.is_deleted:
                picker.props["value"] = str(n_paths)
        self._changed()

    def include(self, name: str, included: bool) -> None:
        """Include a scenario in the next run or leave it out."""
        if included:
            self.excluded.discard(name)
        else:
            self.excluded.add(name)
        self._changed()

    def _changed(self) -> None:
        """Show the effect of a changed run setting."""
        self.state.error = None
        if self._none_note is not None and not self._none_note.is_deleted:
            self._none_note.set_visibility(not self.included)
        self._update_empty()
        self.shell.refresh_banner()

    def add_checkboxes(self) -> None:
        """Add an In run checkbox beside each scenario in the inputs column."""
        pane = self.shell.inputs
        children = _children(pane)
        listing = next((child for child in children if "hp-list" in child.classes), None)
        if listing is None:
            return
        index = children.index(listing)
        heading = children[index - 1] if index else None
        if heading is not None and _label(heading) == "Choose what to edit":
            with pane, box("hp-scope-head") as head:
                heading.move(head)
                text("In run", "hp-muted")
            head.move(pane, target_index=index - 1)
        names = set(self.state.scenario_names)
        for position, pick in enumerate(_children(listing)):
            labels = [t for t in map(_label, _children(pick)) if t is not None]
            name = labels[0] if labels else None
            if position == 0 or name not in names or "hp-pick" not in pick.classes:
                continue
            with listing, box("hp-scope") as row:
                pick.move(row)
                self._checkbox(name, position)
            row.move(listing, target_index=position)
        with pane:
            self._none_note = text(NONE_INCLUDED, "hp-include-none")
        self._none_note.move(pane, target_index=_children(pane).index(listing) + 1)
        self._none_note.set_visibility(not self.included)
        self.validation.attach()
        self.validation.refresh(self.included)

    def _checkbox(self, name: str, position: int) -> None:
        """Create the checkbox that includes one scenario."""
        check = ui.checkbox(
            value=name not in self.excluded,
            on_change=lambda event: self.include(
                self.state.scenario_names[position - 1], bool(event.value)
            ),
        )
        check.classes("hp-include").mark(f"include-{position}")
        check.props["aria-label"] = f"Include {name} in the next run"
        check.props["title"] = "Include in the next run"

    def update_results(self) -> None:
        """Add the mobile size picker and match the results text to the run settings."""
        state, pane = self.state, self.shell.results
        self._empty_note = self._empty_button = None
        if state.config is None:
            return
        shown = f"Based on {state.n_paths:,} simulated futures per scenario"
        for element in pane.descendants():
            label = _label(element)
            if label is None:
                continue
            if label == shown and self.ran_paths is not None:
                cast(ui.label, element).set_text(
                    f"Based on {self.ran_paths:,} simulated futures per scenario"
                )
            elif label.startswith("Run the simulation to compare"):
                self._empty_note = cast(ui.label, element)
            elif label == "Run simulation" and "hp-btn" in element.classes:
                self._empty_button = element
        self._update_empty()
        with pane:
            self._drivers()
        with pane, box("hp-size hp-size-mobile") as mobile:
            text("Simulated futures", "hp-muted")
            self._size_picker("run-size-mobile")
        mobile.move(pane, target_index=0)

    def _drivers(self) -> None:
        """Draw which economic drivers use fitted models and which use fixed values."""
        state, pane = self.state, self.shell.results
        shown: LoadedFits = state.results[0].fits if state.results else state.fits.used
        if state.results:
            title = "Economic drivers used for these results"
        elif state.running:
            title = "Economic drivers for this run"
        else:
            title = "Economic drivers for the next run"
        key = "economic-drivers"
        panel = box("hp-card hp-fits", "details").mark(key)
        if state.open_sections.get(key, False):
            panel.props("open")
        panel.on(
            "toggle",
            lambda event: state.open_sections.__setitem__(key, bool(event.args)),
            js_handler="(e) => emit(e.currentTarget.open)",
        )
        with panel:
            with box(tag="summary"):
                text(title, "hp-fits-title", "span")
                if state.fits.error and not state.results:
                    if state.config_folder is None:
                        text(
                            "The UK historical saved fits in fits/uk could not be read.",
                            "hp-fits-line",
                            "span",
                        )
                    else:
                        text("The saved fits could not be read.", "hp-fits-line", "span")
                else:
                    if note := source_note(shown):
                        text(note, "hp-fits-line", "span")
                    for line in _driver_lines(shown):
                        text(line, "hp-fits-line", "span")
                skipped = len(state.fits.unsupported)
                if skipped:
                    noun = "saved fit" if skipped == 1 else "saved fits"
                    text(
                        f"Left out {skipped} {noun} the engine cannot use yet.",
                        "hp-fits-line",
                        "span",
                    )
            with box("hp-fits-body"):
                if shown:
                    with box("hp-fits-list", "ul"):
                        for loaded in shown.values():
                            with box(tag="li"):
                                text(loaded.label, tag="strong")
                                text(loaded.identity)
                                for source in loaded.sources:
                                    text(source, "hp-muted")
                if state.fits.unsupported:
                    names = ", ".join(fit.label for fit in state.fits.unsupported.values())
                    text(f"Left out: {names}.", "hp-muted")
                if state.config_folder is None:
                    if state.fits.error:
                        text(
                            "Restore the UK historical saved fits in fits/uk.",
                            "hp-muted",
                        )
                    else:
                        text("The ordinary run uses the UK historical saved fits.", "hp-muted")
                elif state.fits.folder is None:
                    text(
                        f"A config folder with a {FITS_FOLDER} folder can supply its own fits.",
                        "hp-muted",
                    )
                else:
                    if source_note(state.fits.used):
                        own = state.config_folder.expanduser() / FITS_FOLDER
                        text(f"To use your own fits, save a complete set in {own}.", "hp-muted")
                    else:
                        text(f"Saved fits are read from {state.fits.folder}.", "hp-muted")
                    reload = button("Reload saved fits", self.reload_fits)
                    if state.running:
                        reload.props("disabled")
        panel.move(pane, target_index=1)

    def reload_fits(self) -> None:
        """Read the saved fits again and show whether the results are out of date."""
        if self.state.running:
            return
        self.state.reload_fits()
        self.state.error = None
        self.shell.refresh_banner()
        self.shell.refresh_results()

    def _update_empty(self) -> None:
        """Describe the included scenarios in the empty results state."""
        note, action = self._empty_note, self._empty_button
        if note is None or note.is_deleted:
            return
        count = len(self.included)
        noun = "scenario" if count == 1 else "scenarios"
        note.set_text(f"Run the simulation to compare {count} {noun}." if count else NONE_INCLUDED)
        if action is not None and not action.is_deleted:
            self.enable(action)

    def render_banner(self) -> None:
        """Draw the status banner and dim out-of-date results."""
        state, banner = self.state, self.shell.banner
        reason = self.stale_reason
        body = self._progress_body
        if state.running and body is not None and not body.is_deleted:
            # Keep the same Cancel button so a click during a progress update is not lost.
            body.clear()
            with body:
                self._progress_lines()
            return
        self._progress_body = None
        banner.clear()
        banner.classes(remove="hp-error hp-stale hp-run hp-problems")
        if not state.running:
            self.validation.refresh(self.included)
        if reason:
            self.shell.results.classes("hp-dim")
        else:
            self.shell.results.classes(remove="hp-dim")
        with banner:
            if state.running:
                self._progress(banner)
            elif state.load_error:
                banner.classes("hp-error")
                text(f"Could not load the inputs: {state.load_error}")
            elif self.validation.showing:
                self.validation.render_summary(banner)
            elif state.fits.error:
                banner.classes("hp-error hp-run")
                with box("hp-run-body"):
                    text(f"Could not load the saved fits: {state.fits.error}")
                    if state.config_folder is None:
                        text("Restore the UK historical saved fits in fits/uk, then try again.")
                    else:
                        text("Fix the saved fits in the config folder, then try again.")
                self.shell.run_button(label="Try again")
            elif state.error:
                banner.classes("hp-error hp-run")
                kept = "inputs and previous results are" if state.results else "inputs are"
                with box("hp-run-body"):
                    text(f"The run failed: {state.error}")
                    text(f"Your {kept} kept.")
                self.shell.run_button(label="Try again")
            elif reason:
                banner.classes("hp-stale")
                if self.included:
                    text(f"Results are out of date. {reason}")
                    self.shell.run_button(label="Run again")
                else:
                    text(f"Results are out of date. {NONE_INCLUDED}")

    def _progress(self, banner: ui.element) -> None:
        """Draw the current scenario, the overall progress, and Cancel."""
        banner.classes("hp-run")
        with box("hp-run-body") as self._progress_body:
            self._progress_lines()
        button("Cancel", self.cancel)

    def _progress_lines(self) -> None:
        """Draw the current scenario and the overall progress."""
        state = self.state
        total = self.total
        share = state.completed / total
        with box("hp-run-line"):
            text(f"Running {state.current} ({state.completed + 1} of {total})")
            text(f"Overall progress: {share:.2%}", "hp-progress")
        bar = ui.linear_progress(share, show_value=False)
        bar.props('aria-label="Overall progress"')

    def cancel(self) -> None:
        """Stop the current run and keep the previous results."""
        if self._cancel is not None:
            self._cancel.set()

    async def _until_cancelled(self, task: asyncio.Future[Any], cancel: asyncio.Event) -> bool:
        """Wait for a task or for Cancel, and return whether the run goes on."""
        waiter = asyncio.ensure_future(cancel.wait())
        try:
            await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            waiter.cancel()
        return not cancel.is_set()

    async def start(self, simulate: Simulate) -> None:
        """Simulate the included scenarios in the background and show the results."""
        state = self.state
        names = self.included
        if state.running or state.config is None or not names:
            return
        self.validation.refresh(names)
        if self.validation.problems:
            self.validation.showing = True
            self.shell.refresh_banner()
            return
        state.reload_fits()
        if state.fits.error or not state.fits.used:
            if not state.fits.error:
                state.fits = replace(state.fits, error="A run needs a complete saved-fit set.")
            state.error = None
            self.shell.refresh_banner()
            self.shell.refresh_results()
            return
        fits = state.fits.used
        state.running, state.error = True, None
        config, n_paths, seed = state.config, state.n_paths, state.seed
        cancel = self._cancel = asyncio.Event()
        self.total = len(names)
        self.shell.show("results")
        try:
            finished: list[ScenarioResult] = []
            household = replace(config.household, start_month=str(state.period.start))
            pinned = replace(config, household=household)
            runs = simulate(pinned, names, n_paths=n_paths, seed=seed, fits=fits)
            for index, name in enumerate(names):
                state.current, state.completed = name, index
                self.shell.refresh_banner()
                if index == 0:
                    self.shell.refresh_results()
                if self._leftover is not None:
                    if not await self._until_cancelled(self._leftover, cancel):
                        return
                    self._leftover = None
                task = asyncio.ensure_future(run.io_bound(next, runs))
                if not await self._until_cancelled(task, cancel):
                    task.add_done_callback(_log_leftover)
                    self._leftover = task
                    return
                finished.append(task.result())
            state.results, state.ran_with = tuple(finished), config
            state.stress = ()
            carry_reference(self.shell)
            self.ran_paths, self.ran_names = n_paths, names
        except Exception as error:  # noqa: BLE001 - the banner reports any failed run
            _LOG.exception("The simulation run failed.")
            state.error = str(error) or type(error).__name__
        finally:
            self._cancel = None
            state.running = False
            self.shell.refresh_banner()
            self.shell.refresh_results()

    def missing_stress(self) -> tuple[str, ...]:
        """Return the stress cases that cannot run because their market data is missing."""
        return missing_stress_cases(stress_sources_folder(self.state.config_folder))

    def on_stress_change(self, element: ui.element, redraw: Callable[[], None]) -> None:
        """Call `redraw` when stress cases change, for as long as `element` exists."""
        self._stress_views = [view for view in self._stress_views if not view[0].is_deleted]
        self._stress_views.append((element, redraw))

    def _refresh_stress(self) -> None:
        """Redraw only what stress cases affect, so the page keeps its scroll position."""
        self.shell.refresh_banner()
        for element, redraw in self._stress_views:
            if not element.is_deleted:
                redraw()
        for element in self.shell.results.descendants():
            if "extend-run" in element._markers:
                self.enable(element)
        self.shell.saver.refresh()

    async def run_stress(self) -> None:
        """Run the available stress cases for the results shown, keeping the Monte Carlo range."""
        state = self.state
        if state.running or state.config is None or not state.results:
            return
        names = tuple(item.name for item in state.results)
        fits = state.results[0].fits
        n_paths = self.ran_paths if self.ran_paths is not None else state.n_paths
        source = state.ran_with or state.config
        household = replace(source.household, start_month=str(state.results[0].period.start))
        pinned = replace(source, household=household)
        sources = stress_sources_folder(state.config_folder)
        missing = missing_stress_cases(sources)
        steps = tuple((case, name) for name in names for case in CASES if case not in missing)
        earlier = state.stress
        state.running, state.stress = True, ()
        self.stressing, self.total = True, len(steps)
        cancel = self._cancel = asyncio.Event()
        try:
            for index, (case, name) in enumerate(steps):
                state.current = f"{stress_label(case)} · {name}"
                state.completed = index
                self._refresh_stress()
                if self._leftover is not None:
                    if not await self._until_cancelled(self._leftover, cancel):
                        state.stress = earlier
                        return
                    self._leftover = None
                task = asyncio.ensure_future(
                    run.io_bound(
                        run_one_stress,
                        pinned,
                        name,
                        case,
                        n_paths=n_paths,
                        seed=state.seed,
                        fits=fits,
                        sources=sources,
                    )
                )
                if not await self._until_cancelled(task, cancel):
                    task.add_done_callback(_log_leftover)
                    self._leftover = task
                    state.stress = earlier
                    return
                try:
                    outcome = task.result()
                except Exception as error:  # noqa: BLE001 - the case's card reports any failure
                    _LOG.exception("A stress case failed.")
                    outcome = StressOutcome(case, name, error=str(error) or type(error).__name__)
                state.stress = (*state.stress, outcome)
            state.completed = self.total
        finally:
            self._cancel = None
            state.running = self.stressing = False
            self._refresh_stress()
