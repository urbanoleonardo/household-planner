"""The Models tabs and the drivers on the Overview."""

from __future__ import annotations

from collections.abc import Callable

from app.models.driver import Driver, DriverTab, Range
from app.models.inflation import INFLATION
from household_planner.config import ConfigSet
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


def drivers() -> tuple[Driver, ...]:
    """Return every driver on the Overview."""
    return (*(driver for tab in TABS for driver in tab.drivers), *PLANNED)


def tab_of(driver_id: str) -> DriverTab | None:
    """Return the tab holding a driver's page, if there is one."""
    return next((tab for tab in TABS if any(d.id == driver_id for d in tab.drivers)), None)
