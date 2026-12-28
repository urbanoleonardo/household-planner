"""The Models area: its tabs, Overview, and loading states."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING

from nicegui import background_tasks, run, ui

from app.fits import FITS_FOLDER, FitSet
from app.models import catalog, links, page
from app.models.driver import (
    Driver,
    DriverTab,
    Fitted,
    FuturesRequest,
    FuturesSource,
    InputLink,
    rate,
)
from app.models.inflation import EXAMPLE_NOTE, EngineFutures
from app.models.licences import licence_of
from app.models.rates_housing import inputs_of
from app.models.saved import example_fits, shown_fits
from app.outputs import month_label
from app.style import box, button, text
from household_planner.calendar import SimulationPeriod
from household_planner.fits import SavedFit

if TYPE_CHECKING:
    from app.layout import Shell

_LOG = logging.getLogger(__name__)
OVERVIEW = "overview"
_TOP = "window.scrollTo(0, 0)"


def _read(
    request: FuturesRequest, futures: FuturesSource, saved: FitSet | None
) -> tuple[Mapping[str, SavedFit], dict[str, Fitted]]:
    fits = example_fits(request.period.start) if saved is None else shown_fits(saved)
    request = replace(request, fits=fits)
    return fits, catalog.read_pages(request, futures)


class ModelsArea:
    """The read-only Models area of one app session."""

    def __init__(self, shell: Shell, futures: FuturesSource | None = None) -> None:
        self.shell = shell
        self.futures = EngineFutures() if futures is None else futures
        self._example_futures = EngineFutures(EXAMPLE_NOTE) if futures is None else futures
        self.tab = OVERVIEW
        self.chosen = {tab.id: tab.drivers[0].id for tab in catalog.TABS}
        self.back: InputLink | None = None
        self.state = "idle"
        self.error = ""
        self.example = False
        self.fits: Mapping[str, SavedFit] = {}
        self.pages: dict[str, Fitted] = {}
        self._request: FuturesRequest | None = None
        self._saved: FitSet | None = None
        self.shown: tuple[DriverTab, ...] = catalog.TABS
        self._tabs: dict[str, ui.element] = {}
        self._chips: dict[str, ui.element] = {}
        ui.add_css(links.CSS)
        self.root = box("hp-models", "section").props('aria-label="Models"')

    def period(self) -> SimulationPeriod:
        """Return the simulation period the Models area covers."""
        state = self.shell.state
        assert state.config is not None
        if state.results and not state.stale:
            return state.results[0].period
        return state.period

    def open(self) -> None:
        """Draw the area, reading the saved fits when needed."""
        state = self.shell.state
        if state.config is None:
            self._draw()
            return
        if self.state == "idle" or self._changed():
            self.load()
        elif self.state != "loading":
            self._draw()

    def _current(self) -> FuturesRequest:
        state = self.shell.state
        config = state.config
        return FuturesRequest(
            {}, self.period(), state.n_paths, state.seed, config, inputs_of(config)
        )

    def _changed(self) -> bool:
        if self.state not in ("ready", "error"):
            return False
        return self._current() != self._request or self.shell.state.fits is not self._saved

    def refresh(self) -> None:
        """Read the models again if the saved fits, simulation period, or size changed."""
        if self.shell.state.config is not None and self._changed():
            self.load()

    def show_example(self, example: bool) -> None:
        """Switch between the saved fits and the synthetic example fits."""
        self.example = example
        self.load()

    def retry(self) -> None:
        """Read the saved fits from the config folder again."""
        self.state = "idle"
        self.shell.runner.reload_fits()
        self.load()

    def load(self) -> None:
        """Build the driver pages from the saved fits in the background."""
        self._request = self._current()
        self._saved = self.shell.state.fits
        if self.example and (self._saved.used or self._saved.unsupported or self._saved.error):
            self.example = False
        self.state = "loading"
        self._draw()
        background_tasks.create(self._load(self._request, self._saved), name="models")

    async def _load(self, request: FuturesRequest, saved: FitSet) -> None:
        source = self._example_futures if self.example else self.futures
        try:
            fits, pages = await run.io_bound(
                _read, request, source, None if self.example else saved
            )
        except Exception as error:  # noqa: BLE001 - the area reports any unreadable fit
            _LOG.exception("The saved models could not be read.")
            if request is not self._request:
                return
            self.error = str(error) or type(error).__name__
            self.state = "error"
        else:
            if request is not self._request:
                return
            self.fits, self.pages = fits, pages
            self.shown = catalog.tabs(fits)
            self.state = "ready"
        if not self.root.is_deleted:
            with self.root.client:
                self._draw()
                self.refresh()

    def open_driver(self, driver_id: str, back: InputLink | None = None) -> None:
        """Open a driver's page, remembering the input it was opened from."""
        tab = catalog.tab_of(driver_id, self.shown)
        if tab is None:
            raise ValueError(f"No Models tab holds '{driver_id}'.")
        self.tab = tab.id
        self.chosen[tab.id] = driver_id
        self.back = back
        self.shell.show("models")
        self.shell.root.client.run_javascript(_TOP)

    def leave(self) -> None:
        """Forget the input the area was opened from."""
        self.back = None

    def _draw(self) -> None:
        self.root.clear()
        self._tabs, self._chips = {}, {}
        with self.root:
            with box("hp-mhead"):
                with box():
                    text("Models", tag="h2")
                    text(
                        "How the economy is simulated. This area is read-only, and models are "
                        "fitted outside the app.",
                        "hp-muted",
                    )
                if self.back is not None:
                    button(
                        f"Back to {self.back.label}",
                        partial(links.return_to, self.shell, self.back),
                    )
            if self.shell.state.config is None:
                text("No inputs are loaded, so there are no models to show.", "hp-muted")
            elif self.state == "loading":
                self._loading()
            elif self.state == "error":
                with box("hp-card"):
                    text(f"Could not read the saved models. {self.error}", "hp-mnote hp-fail")
                    with box():
                        button("Try again", self.retry, "hp-primary").mark("models-retry")
            elif self.state == "ready":
                self._ready()

    def _loading(self) -> None:
        text("Loading saved models…", "hp-muted").props("role=status")
        with box("hp-mcards"):
            for _ in range(6):
                with box("hp-card"):
                    for width in (100, 60, 100):
                        box("hp-mskeleton").style(f"width: {width}%")

    def _ready(self) -> None:
        ids = {tab.id: tab for tab in self.shown}
        if self.tab not in (OVERVIEW, links.TAB) and self.tab not in ids:
            self.tab = OVERVIEW
        for tab in self.shown:
            if self.chosen.get(tab.id) not in {driver.id for driver in tab.drivers}:
                self.chosen[tab.id] = tab.drivers[0].id
        if not self.fits:
            with box("hp-card"):
                text("No saved models yet", tag="h3")
                folder = self.shell.state.fits.folder
                where = folder or f"the {FITS_FOLDER} folder of your config folder"
                text(
                    "Every driver uses fixed values. Fit the models outside the app and save "
                    f"them in {where} to see them here.",
                    "hp-muted",
                ).style("overflow-wrap: anywhere")
                with box():
                    button("View synthetic example", partial(self.show_example, True))
        if self.example:
            with box("hp-mnote hp-warn hp-mhead"):
                text("These are synthetic example models, not saved fits.")
                button("Back to saved models", partial(self.show_example, False))
        with box("hp-mtabs", "nav").props('role=tablist aria-label="Models"'):
            tabs = ((OVERVIEW, "Overview"), *((t.id, t.label) for t in self.shown))
            for tab_id, label in (*tabs, (links.TAB, links.LABEL)):
                element = text(label, "hp-tab", "button").props("role=tab")
                element.on("click", partial(self._choose_tab, tab_id)).mark(f"tab:{tab_id}")
                self._tabs[tab_id] = element
        self._body = box("hp-mbody").props("role=tabpanel")
        self._fill()

    def _choose_tab(self, tab_id: str) -> None:
        self.tab = tab_id
        self._fill()

    def _choose_driver(self, tab: DriverTab, driver_id: str) -> None:
        self.chosen[tab.id] = driver_id
        self._page(tab)

    def _fill(self) -> None:
        for tab_id, element in self._tabs.items():
            element.props(f"aria-selected={'true' if tab_id == self.tab else 'false'}")
        self._body.clear()
        self._chips = {}
        with self._body:
            if self.tab == links.TAB:
                config = self.shell.state.config
                assert config is not None
                links.render(
                    config,
                    self.fits,
                    self.pages,
                    catalog.drivers(self.shown),
                    self.open_driver,
                    partial(links.return_to, self.shell),
                )
                return
            tab = next((t for t in self.shown if t.id == self.tab), None)
            if tab is None:
                self._overview()
                return
            with box("hp-mchips").props('role=group aria-label="Driver"'):
                for driver in tab.drivers:
                    chip = text(driver.name, "hp-tab", "button")
                    chip.on("click", partial(self._choose_driver, tab, driver.id))
                    self._chips[driver.id] = chip.mark(f"driver:{driver.id}")
            self._holder = box("hp-mbody")
            self._page(tab)

    def _page(self, tab: DriverTab) -> None:
        config = self.shell.state.config
        assert config is not None and self._request is not None
        chosen = self.chosen[tab.id]
        for driver_id, chip in self._chips.items():
            chip.props(f"aria-pressed={'true' if driver_id == chosen else 'false'}")
        driver = next(d for d in tab.drivers if d.id == chosen)
        self._holder.clear()
        with self._holder:
            page.render(
                driver,
                self.pages.get(driver.id),
                driver.fixed(config),
                self._request.period,
                links.users_of(config, driver.id),
                partial(links.return_to, self.shell),
                driver.fixed_detail(config) if driver.fixed_detail else "",
            )

    def _overview(self) -> None:
        assert self._request is not None
        drivers = catalog.drivers(self.shown)
        period = self._request.period
        short = any(f.futures is not None and f.futures.span != 12 for f in self.pages.values())
        shorter = ", unless a card names a shorter length" if short else ""
        text(
            f"{len(self.pages)} of {len(drivers)} drivers are fitted to data. Fitted values "
            f"are the average yearly rate from {month_label(period.start)} to "
            f"{month_label(period.end)}{shorter}. Typical is the median, and the range runs from "
            "the 10th to the 90th percentile. Other drivers show their fixed assumptions.",
            "hp-muted",
        )
        with box("hp-mcards"):
            for driver in drivers:
                self._card(driver)

    def _card(self, driver: Driver) -> None:
        config = self.shell.state.config
        assert config is not None
        fitted = self.pages.get(driver.id)
        opens = catalog.tab_of(driver.id, self.shown) is not None
        classes = "hp-card hp-mcard" + ("" if fitted else " hp-mfixed")
        card = box(classes, "button" if opens else "div").mark(f"card:{driver.id}")
        if opens:
            card.on("click", partial(self.open_driver, driver.id))
        with card:
            with box("hp-mhead"):
                text(driver.name, tag="h3")
                page.status(fitted)
            if fitted is not None:
                if fitted.futures is not None:
                    overall = fitted.futures.overall
                    with box():
                        text(rate(overall.typical), "hp-mvalue")
                        basis = page.fitted_basis(driver, fitted.futures.span)
                        if basis:
                            text(basis, "hp-muted")
                        text(f"Typical · range {page.range_text(overall)}", "hp-muted hp-mnum")
                elif fitted.note:
                    text("Saved fit that the simulation cannot use", "hp-muted")
                else:
                    text("The simulation uses this fitted model", "hp-muted")
                page.evidence(fitted.evidence)
                with box():
                    text(", ".join(source.source for source in fitted.data), "hp-muted")
                    for licence in dict.fromkeys(licence_of(source) for source in fitted.data):
                        text(licence.attribution, "hp-muted")
            else:
                fixed = driver.fixed(config)
                with box():
                    if fixed is None:
                        text("No separate assumption", "hp-muted")
                    else:
                        text(rate(fixed.typical), "hp-mvalue")
                        basis = driver.fixed_basis or driver.basis
                        if basis:
                            text(basis, "hp-muted")
                        limits = "" if fixed.low is None else f" · {page.range_text(fixed)}"
                        text(f"Fixed assumption{limits}", "hp-muted hp-mnum")
                text("No fitted model", "hp-muted")
                text(f"Data source for a fitted model: {driver.source}", "hp-muted")
            if opens:
                text("View driver ›", "hp-mopen")
            elif driver.fixed(config) is not None:
                text("Set in Market assumptions (advanced) under Shared setup.", "hp-muted")
