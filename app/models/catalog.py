"""The Models tabs and the drivers on the Overview."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from app.fits import driver_label, supports
from app.inputs.fields import readable
from app.models.driver import (
    Driver,
    DriverTab,
    Fitted,
    FuturesRequest,
    FuturesSource,
    Parameter,
    number,
    sources,
    weakest,
)
from app.models.inflation import INFLATION
from app.models.investments import INVESTMENTS
from app.models.rates_housing import RATES_HOUSING
from household_planner.correlations import DRIVER as CORRELATIONS
from household_planner.fits import SavedFit
from household_planner.house_prices import HousePriceProcess

TABS: tuple[DriverTab, ...] = (INFLATION, INVESTMENTS, RATES_HOUSING)
"""The driver tabs after Overview. A later phase adds its tab here."""


OTHER = "other"
NOT_RUN = "The simulation cannot use this saved fit, so it still uses its fixed assumption."


def _group(name: str) -> str:
    if name.startswith(HousePriceProcess.driver_prefix):
        return "housing"
    return name


def _other_driver(driver_id: str) -> Driver:
    plain = "This page shows the data, parameters, and checks stored in this saved fit."
    name = driver_label(driver_id)
    return Driver(driver_id, name, name, name.lower(), "", plain, lambda c: None)


def _other_page(fits: tuple[SavedFit, ...]) -> Fitted:
    several = len(fits) > 1

    def label(fit: SavedFit, name: str) -> str:
        return f"{driver_label(fit.driver)}: {name}" if several else name

    parameters = tuple(
        Parameter.of(label(fit, readable(name)), values, number)
        for fit in fits
        for name, values in fit.draws.items()
        if values.ndim == 1
    )
    checks = tuple(
        replace(check, name=label(fit, check.name)) for fit in fits for check in fit.validation
    )
    note = "" if all(supports(fit.driver) for fit in fits) else NOT_RUN
    return Fitted(sources(fits), weakest(fits), checks, parameters, None, None, "readings", note)


def _others(fits: Mapping[str, SavedFit]) -> dict[str, tuple[SavedFit, ...]]:
    """Group the saved fits that no tab shows by their Overview driver."""
    claimed = {name for tab in TABS for name in (*tab.fits, *(d.id for d in tab.drivers))}
    claimed.add(CORRELATIONS)
    groups: dict[str, tuple[SavedFit, ...]] = {}
    for name, fit in fits.items():
        group = _group(name)
        if name not in claimed and group not in claimed:
            groups[group] = (*groups.get(group, ()), fit)
    return groups


def tabs(fits: Mapping[str, SavedFit] | None = None) -> tuple[DriverTab, ...]:
    """Return the driver tabs, with one more for saved fits no tab shows."""
    extra = tuple(_other_driver(name) for name in _others(fits or {}))
    if not extra:
        return TABS
    return (*TABS, DriverTab(OTHER, "Other saved fits", extra))


def read_pages(request: FuturesRequest, futures: FuturesSource) -> dict[str, Fitted]:
    """Build the contents of every driver page that has saved fits."""
    pages: dict[str, Fitted] = {}
    for tab in TABS:
        pages.update(tab.read(request, futures))
    for name, fits in _others(request.fits).items():
        pages[name] = _other_page(fits)
    return pages


def drivers(shown: tuple[DriverTab, ...] = TABS) -> tuple[Driver, ...]:
    """Return every driver on the Overview."""
    listed = tuple(driver for tab in shown if tab.id != OTHER for driver in tab.drivers)
    others = tuple(driver for tab in shown if tab.id == OTHER for driver in tab.drivers)
    return (*listed, *others)


def tab_of(driver_id: str, shown: tuple[DriverTab, ...] = TABS) -> DriverTab | None:
    """Return the tab holding a driver's page, if there is one."""
    return next((tab for tab in shown if any(d.id == driver_id for d in tab.drivers)), None)
