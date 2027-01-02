"""House price growth in the engine from saved fits."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, ClassVar

import numpy as np

from household_planner.calendar import MONTHS_PER_YEAR, Calendar
from household_planner.config import PROPERTY_TYPES, LoanConfig
from household_planner.draws import DrawSource
from household_planner.fits import FitError, SavedFit

if TYPE_CHECKING:
    from household_planner.macro import Fits, Inflation, Macro, YearlyRate

HOUSE_PRICES = "house_prices"
DEFAULT_AREA = "K02000001"
"""Area used when the config sets none: the United Kingdom."""
DEFAULT_PROPERTY_TYPE = "all"
"""Property type used when the config sets none."""
MIN_GROWTH = -0.99
"""Lowest yearly real growth."""
MODELS = ("yearly_ar1_normal", "yearly_independent_normal")


def driver_id(area: str, property_type: str) -> str:
    """Return the id of the house price driver for an area and property type."""
    return f"{HOUSE_PRICES}.{area}.{property_type}"


def _rate(fit: SavedFit, draws: DrawSource) -> YearlyRate:
    """Check a house price fit and return its yearly real growth process."""
    from household_planner.macro import YearlyRate

    where = f"fit '{fit.driver}'"
    parts = fit.driver.split(".")
    if len(parts) != 3 or not parts[1] or parts[2] not in PROPERTY_TYPES:
        raise FitError(f"{where}: driver must be house_prices.<area>.<property type>.")
    if fit.model not in MODELS:
        raise FitError(f"{where}: model must be one of {', '.join(MODELS)}.")
    start = fit.initial_state.get("real_growth")
    if start is None or start <= -1.0:
        raise FitError(f"{where}: initial_state.real_growth must be given and above -100%.")
    return YearlyRate(replace(fit, initial_state={fit.driver: start}), draws)


class HousePriceProcess:
    """Yearly mean-reverting real house price growth from saved fits.

    A new real growth rate is drawn at the start of each simulation year and applied evenly
    across its months, together with that month's CPI.
    """

    name: ClassVar[str] = HOUSE_PRICES
    drivers: ClassVar[tuple[str, ...]] = (driver_id(DEFAULT_AREA, DEFAULT_PROPERTY_TYPE),)
    driver_prefix: ClassVar[str] = f"{HOUSE_PRICES}."

    def __init__(self, fits: Fits, draws: DrawSource, calendar: Calendar) -> None:
        self.series = {
            driver: _rate(fit, draws)
            for driver, fit in fits.items()
            if driver.startswith(self.driver_prefix)
        }
        self.driver = next(iter(self.series))
        self.real = self.series[self.driver].value
        self.nominal = np.zeros_like(self.real)
        self._monthly_real = np.zeros_like(self.real)
        self._month = 0

    @property
    def parameters(self) -> dict[str, np.ndarray]:
        """Each path's fitted parameters for the selected series."""
        return self.series[self.driver].parameters

    def select(self, home: LoanConfig) -> None:
        """Follow the series of the home's configured area and property type.

        Raises:
            FitError: If no saved fit describes that series.
        """
        driver = driver_id(home.area or DEFAULT_AREA, home.property_type or DEFAULT_PROPERTY_TYPE)
        if driver not in self.series:
            raise FitError(f"The home's area and property type need the saved fit '{driver}'.")
        self.driver = driver
        self.real = self.series[driver].value

    def step(self, month: int, inflation: Inflation) -> np.ndarray:
        """Return this month's nominal house price growth. Months must be taken in order."""
        if month != self._month:
            raise ValueError(f"The house price process expects month {self._month}, got {month}.")
        self._month += 1
        if month % MONTHS_PER_YEAR == 0:
            rate = self.series[self.driver]
            rate.value = self.real = np.maximum(rate.advance(), MIN_GROWTH)
            self._monthly_real = (1.0 + self.real) ** (1.0 / MONTHS_PER_YEAR) - 1.0
        self.nominal = (1.0 + self._monthly_real) * (1.0 + inflation.monthly) - 1.0
        return self.nominal


def home_growth(macro: Macro, home: LoanConfig | None) -> HousePriceProcess | None:
    """Return the run's house price process, including a later purchase from rent.

    A rent start follows the default area and property type, so a bought home can grow.
    `None` means the run has no saved house-price fit.
    """
    process: HousePriceProcess | None = macro.processes.get(HOUSE_PRICES)
    if process is None:
        return None
    if home is None:
        process.select(LoanConfig(1.0, 0.0, 0.0, 1, 0.0))
    else:
        process.select(home)
    return process


def typical_house_price_index(cpi: SavedFit, houses: SavedFit, month: int) -> float:
    """Return the typical house price index through `month`, including that month's growth.

    Each parameter draw follows its expected yearly growth without shocks. The index is the
    product of the median CPI growth and the median real house price growth.
    """
    from household_planner.growth import typical_carry_forward_factor

    months = month + 1
    mean = np.asarray(houses.draws["mean"], dtype=float)
    persistence = np.asarray(houses.draws["persistence"], dtype=float)
    current = np.full(mean.shape, float(houses.initial_state["real_growth"]))
    index = np.ones(mean.shape)
    for year in range(-(-months // MONTHS_PER_YEAR)):
        current = np.maximum(mean + persistence * (current - mean), MIN_GROWTH)
        held = min(MONTHS_PER_YEAR, months - year * MONTHS_PER_YEAR)
        index = index * (1.0 + current) ** (held / MONTHS_PER_YEAR)
    prices = typical_carry_forward_factor(None, months, cpi)
    return prices * float(np.median(index))
