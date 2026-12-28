"""The Models tabs and the drivers on the Overview."""

from __future__ import annotations

from collections.abc import Callable, Mapping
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
    Range,
    number,
    sources,
    weakest,
)
from app.models.inflation import INFLATION
from household_planner.config import BOND_INDEX, EQUITY_INDICES, ConfigSet
from household_planner.fits import SavedFit
from household_planner.house_prices import HousePriceProcess
from household_planner.investments import EQUITY_CORRELATION, USD_GBP
from household_planner.macro import cash_isa_monthly_rate
from household_planner.rates import BANK_RATE, LTV_PREMIUM, MORTGAGE_SPREAD, SAVINGS_SPREAD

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
NOT_RUN = "The simulation cannot use this saved fit, so it still uses its fixed assumption."


FIT_GROUPS: dict[str, str] = {
    **dict.fromkeys((*EQUITY_INDICES, EQUITY_CORRELATION), "equity"),
    BOND_INDEX: "bonds",
    USD_GBP: "fx",
    BANK_RATE: "policy",
    MORTGAGE_SPREAD: "mortgage",
    LTV_PREMIUM: "mortgage",
    SAVINGS_SPREAD: "savings",
}
"""The Overview driver that each saved fit of the engine's other processes belongs to."""


def _group(name: str) -> str:
    if name.startswith(HousePriceProcess.driver_prefix):
        return "housing"
    return FIT_GROUPS.get(name, name)


def _other_driver(driver_id: str) -> Driver:
    planned = next((d for d in PLANNED if d.id == driver_id), None)
    plain = "This page shows the data, parameters, and checks stored in this saved fit."
    if planned is not None:
        return replace(planned, plain=plain)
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
    others = {driver.id: driver for tab in shown if tab.id == OTHER for driver in tab.drivers}
    planned = tuple(others.pop(driver.id, driver) for driver in PLANNED)
    return (*listed, *planned, *others.values())


def tab_of(driver_id: str, shown: tuple[DriverTab, ...] = TABS) -> DriverTab | None:
    """Return the tab holding a driver's page, if there is one."""
    return next((tab for tab in shown if any(d.id == driver_id for d in tab.drivers)), None)
