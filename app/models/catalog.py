"""The Models tabs and the drivers on the Overview."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace

from app.fits import driver_label, registered_drivers
from app.inputs.fields import readable
from app.models.driver import (
    Driver,
    DriverTab,
    Fitted,
    FuturesRequest,
    FuturesSource,
    Parameter,
    Range,
    number,
)
from app.models.inflation import INFLATION
from household_planner.config import ConfigSet
from household_planner.fits import SavedFit
from household_planner.macro import cash_isa_monthly_rate

TABS: tuple[DriverTab, ...] = (INFLATION,)
"""The driver tabs after Overview. A later phase adds its tab here."""


def _savings(config: ConfigSet) -> Range:
    return Range((1.0 + cash_isa_monthly_rate(config.market)) ** 12 - 1.0)


def _mortgage(config: ConfigSet) -> Range:
    low, typical, high = config.market.mortgage_rate_triangle
    return Range(typical, low, high)


def _planned(
    driver_id: str, name: str, source: str, fixed: Callable[[ConfigSet], Range | None]
) -> Driver:
    return Driver(driver_id, name, name, name.lower(), source, "", fixed)


PLANNED: tuple[Driver, ...] = (
    _planned(
        "equity",
        "Equity returns",
        "Total-return history of the chosen index",
        lambda c: Range(c.market.isa_return_mean),
    ),
    _planned("bonds", "Bond returns", "Bank of England gilt yields", lambda c: None),
    _planned("fx", "Exchange rate", "Bank of England USD/GBP spot rate (XUDLUSS)", lambda c: None),
    _planned(
        "policy",
        "Policy rate",
        "Bank of England Bank Rate (IUDBEDR)",
        lambda c: Range(c.market.central_bank_rate_initial),
    ),
    _planned("mortgage", "Mortgage rates", "Bank of England quoted 2-year fixed rates", _mortgage),
    _planned(
        "savings",
        "Cash savings rate",
        "Bank of England variable cash ISA rate (IUMB6VL)",
        _savings,
    ),
    _planned(
        "housing",
        "House prices",
        "UK House Price Index",
        lambda c: Range(c.market.home_value_growth_mean - 1.0),
    ),
)
"""Drivers whose Models tab arrives in a later phase."""


OTHER = "other"
NOT_RUN = (
    "The engine does not run this saved fit yet, so the simulation still uses its fixed assumption."
)


def _other_driver(driver_id: str) -> Driver:
    planned = next((d for d in PLANNED if d.id == driver_id), None)
    plain = "A saved fit for this driver is available. Its Models page is still to come."
    if planned is not None:
        return replace(planned, plain=plain)
    name = driver_label(driver_id)
    return Driver(driver_id, name, name, name.lower(), "", plain, lambda c: None)


def _other_page(fit: SavedFit) -> Fitted:
    parameters = tuple(
        Parameter.of(readable(name), values, number)
        for name, values in fit.draws.items()
        if values.ndim == 1
    )
    note = "" if fit.driver in registered_drivers() else NOT_RUN
    return Fitted(
        fit.data, fit.evidence_strength, fit.validation, parameters, None, None, "readings", note
    )


def _claimed() -> set[str]:
    return {name for tab in TABS for name in (*tab.fits, *(d.id for d in tab.drivers))}


def tabs(fits: Mapping[str, SavedFit] | None = None) -> tuple[DriverTab, ...]:
    """Return the driver tabs, with one more for saved fits no tab shows."""
    claimed = _claimed()
    extra = tuple(_other_driver(name) for name in fits or {} if name not in claimed)
    if not extra:
        return TABS
    return (*TABS, DriverTab(OTHER, "Other saved fits", extra))


def read_pages(request: FuturesRequest, futures: FuturesSource) -> dict[str, Fitted]:
    """Build the contents of every driver page that has saved fits."""
    pages: dict[str, Fitted] = {}
    for tab in TABS:
        pages.update(tab.read(request, futures))
    claimed = _claimed()
    for name, fit in request.fits.items():
        if name not in claimed:
            pages[name] = _other_page(fit)
    return pages


def drivers(shown: tuple[DriverTab, ...] = TABS) -> tuple[Driver, ...]:
    """Return every driver on the Overview."""
    listed = tuple(driver for tab in shown for driver in tab.drivers)
    ids = {driver.id for driver in listed}
    return (*listed, *(driver for driver in PLANNED if driver.id not in ids))


def tab_of(driver_id: str, shown: tuple[DriverTab, ...] = TABS) -> DriverTab | None:
    """Return the tab holding a driver's page, if there is one."""
    return next((tab for tab in shown if any(d.id == driver_id for d in tab.drivers)), None)
