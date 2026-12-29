"""Fixed and driver-linked growth of household amounts."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

import numpy as np

from household_planner.config import GrowthSetting, MarketPriors
from household_planner.draws import DrawSource
from household_planner.fits import FitError, SavedFit

MONTHS_PER_YEAR = 12


class DriverPath(Protocol):
    """One economic driver's simulated path in one month.

    Attributes:
        monthly: This month's growth of the driver on each path.
        cumulative: The driver's index since the start of the simulation, including this month.
    """

    @property
    def monthly(self) -> np.ndarray: ...

    @property
    def cumulative(self) -> np.ndarray: ...


DRIVERS: dict[str, Callable[[Any], DriverPath]] = {"cpi": lambda inflation: inflation}
"""Readers of each driver's path from the month's inflation. Add later drivers here."""


def driver_path(setting: GrowthSetting, inflation: Any) -> DriverPath:
    """Return this month's path of the driver a setting follows."""
    return DRIVERS[setting.driver](inflation)


def carry_forward_factor(inflation: Any) -> np.ndarray:
    """Return the CPI factor that carries today's money to this month.

    The factor is the CPI index accumulated over the months before this one. It is 1 in
    month 0. Callers take it once, in the month that uses the amount.
    """
    return inflation.cumulative / (1.0 + inflation.monthly)


def carry_forward(amount: np.ndarray | float, inflation: Any) -> np.ndarray:
    """Scale an amount in today's money by this month's carry-forward factor."""
    return np.asarray(amount, dtype=float) * carry_forward_factor(inflation)


def _monthly_rate(annual: np.ndarray) -> np.ndarray:
    """Return the monthly rate that compounds to each annual rate."""
    return (1.0 + annual) ** (1.0 / MONTHS_PER_YEAR) - 1.0


def _compound_cpi(annual: np.ndarray) -> np.ndarray:
    """Return the CPI index after each path's yearly rates, held across that year's months."""
    if np.any(annual <= -1.0):
        raise FitError("CPI fell to -100% or below. Check the saved inflation fits.")
    return np.prod(1.0 + _monthly_rate(annual), axis=0)


def _fixed_cpi(market: MarketPriors, months: int) -> np.ndarray:
    """Return the clipped fixed CPI assumption for each of `months`."""
    last = len(market.cpi_path) - 1
    rates = [
        float(np.clip(market.cpi_path[min(month // MONTHS_PER_YEAR, last)], *market.cpi_bounds))
        for month in range(months)
    ]
    return np.asarray(rates, dtype=float)[:, None]


def _expected_cpi(fit: SavedFit, months: int) -> np.ndarray:
    """Return each draw's expected yearly CPI, held across the months of that year."""
    try:
        mean = np.asarray(fit.draws["mean"], dtype=float)
        persistence = np.asarray(fit.draws["persistence"], dtype=float)
        current = np.full(mean.shape, float(fit.initial_state["cpi"]))
    except KeyError as error:
        raise FitError(f"fit '{fit.driver}': missing {error.args[0]}.") from error
    years = -(-months // MONTHS_PER_YEAR)
    yearly = np.empty((years, mean.size))
    for year in range(years):
        current = mean + persistence * (current - mean)
        yearly[year] = current
    index = np.arange(months) // MONTHS_PER_YEAR
    return yearly[index]


def typical_carry_forward_factor(
    market: MarketPriors, start: int, fit: SavedFit | None = None
) -> float:
    """Return the typical CPI factor that carries today's money to `start`.

    With the fixed assumptions, the factor compounds `cpi_path`, limited to `cpi_bounds`,
    over months `0` to `start - 1`. With a saved CPI fit, each parameter draw follows its
    expected yearly CPI without shocks, and the factor is the median of those compounded
    paths. The factor is 1 at month 0.
    """
    if start <= 0:
        return 1.0
    annual = _fixed_cpi(market, start) if fit is None else _expected_cpi(fit, start)
    return float(np.median(_compound_cpi(annual)))


def growth_index(setting: GrowthSetting, month: int, inflation: Any) -> np.ndarray | float:
    """Return the growth of an amount from the start of the simulation through `month`.

    Fixed growth compounds the set yearly rate. Linked growth compounds the driver's yearly
    growth over the same months plus the margin.
    """
    years = (month + 1) / MONTHS_PER_YEAR
    if setting.mode == "fixed":
        return (1.0 + setting.rate) ** years
    cumulative = driver_path(setting, inflation).cumulative
    if setting.rate == 0.0:
        return cumulative
    yearly = cumulative ** (1.0 / years) - 1.0 + setting.rate
    return np.maximum(0.0, 1.0 + yearly) ** years


def around_level(
    level: np.ndarray | float, setting: GrowthSetting, draws: DrawSource, source: str
) -> np.ndarray | float:
    """Return this month's amount, varied around `level` when variation is on."""
    if setting.variation_std == 0.0:
        return level
    noise = draws.normal(source, 0.0, setting.variation_std)
    return level * np.maximum(0.0, 1.0 + noise)


def spending_index(
    setting: GrowthSetting, month: int, inflation: Any, draws: DrawSource, source: str
) -> np.ndarray | float:
    """Return the factor that scales a spending amount in `month`, with any variation."""
    return around_level(growth_index(setting, month, inflation), setting, draws, source)


class YearlyGrowth:
    """Yearly raises of an amount on each anniversary of its start.

    Args:
        setting: The growth setting.
        draws: The draws used for personal variation.
        source: Name of the variation draw.
    """

    def __init__(self, setting: GrowthSetting, draws: DrawSource, source: str) -> None:
        self._setting = setting
        self._draws = draws
        self._source = source
        self._base: np.ndarray | float = 1.0

    def step(self, elapsed: int, inflation: Any) -> np.ndarray | float:
        """Return the factor for the month `elapsed` months after the start.

        On each anniversary the factor is 1 plus the yearly raise. A linked raise follows the
        driver's growth over the 12 months before the anniversary. Other months return 1.
        """
        setting = self._setting
        if elapsed % MONTHS_PER_YEAR:
            return 1.0
        rate: np.ndarray | float = setting.rate
        if setting.mode == "linked":
            path = driver_path(setting, inflation)
            opening = path.cumulative / (1.0 + path.monthly)
            rate = opening / self._base - 1.0 + setting.rate
            self._base = opening
        if elapsed == 0:
            return 1.0
        if setting.variation_std > 0.0:
            rate = rate + self._draws.normal(self._source, 0.0, setting.variation_std)
        return np.maximum(0.0, 1.0 + rate)
