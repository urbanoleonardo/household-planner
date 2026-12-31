"""Build historical and resampled market paths from public monthly series."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from household_planner.calendar import MONTHS_PER_YEAR
from household_planner.config import ConfigError
from household_planner.draws import DrawSource
from household_planner.macro import CPI
from household_planner.market_paths import (
    GILT_YIELD,
    HOUSE_PRICES_NOMINAL,
    REFERENCE_MORTGAGE_RATE,
    RPI,
    SAVINGS_RATE,
    USD_TO_GBP,
)
from household_planner.rates import BANK_RATE
from household_planner.stress_cases import (
    EQUITY_DEVELOPED,
    EQUITY_US,
    HistoricalSeries,
    MarketStarts,
)

RATE_FLOOR = 0.0
BLOCK_MONTHS = 12
REFERENCE_START = "1997-01"
SAVINGS_START = "2011-01"


@dataclass(frozen=True)
class MonthDrivers:
    """One historical month of the drivers a wealth replay supplies."""

    month: str
    cpi: float
    rpi: float
    bank_rate: float
    mortgage_rate: float
    savings_rate: float | None
    gilt_yield: float
    house_growth: float
    equity_developed: float
    equity_us_large_cap: float
    fx_change: float


@dataclass(frozen=True)
class AlignedHistory:
    """Joint monthly history that can be replayed or resampled."""

    months: tuple[MonthDrivers, ...]

    def by_month(self) -> dict[str, MonthDrivers]:
        """Return the months keyed by `YYYY-MM`."""
        return {row.month: row for row in self.months}


def shift_month(month: str, delta: int) -> str:
    """Return the calendar month `delta` months from `month`."""
    year, number = (int(part) for part in month.split("-"))
    index = year * MONTHS_PER_YEAR + number - 1 + delta
    year, number = divmod(index, MONTHS_PER_YEAR)
    return f"{year:04d}-{number + 1:02d}"


def aligned_history(series: HistoricalSeries) -> AlignedHistory:
    """Return months that have every driver a replay needs, from 1997 onward.

    Raises:
        ConfigError: If fewer than two usable months remain.
    """
    rows: list[MonthDrivers] = []
    for month in sorted(series.house_prices):
        if month < REFERENCE_START:
            continue
        row = _month_drivers(series, month)
        if row is not None:
            rows.append(row)
    if len(rows) < 2:
        raise ConfigError("History has too few joint months to replay.", key="sources")
    return AlignedHistory(tuple(rows))


def window_starts(
    history: AlignedHistory, months: int, *, step: int = MONTHS_PER_YEAR
) -> tuple[str, ...]:
    """Return overlapping window starts, `step` months apart, that fit in history."""
    lookup = history.by_month()
    starts = []
    for row in history.months:
        if step == MONTHS_PER_YEAR and row.month[5:] != "01":
            continue
        if _window_months(lookup, row.month, months) is not None:
            starts.append(row.month)
    return tuple(starts)


def independent_starts(history: AlignedHistory, months: int) -> tuple[str, ...]:
    """Return non-overlapping window starts from 1997-01.

    A missing 1997-01 month yields no independent windows. Later gaps stop the
    sequence, so a window never starts on a shifted grid.
    """
    lookup = history.by_month()
    if REFERENCE_START not in lookup:
        return ()
    starts = []
    cursor = REFERENCE_START
    last = history.months[-1].month
    while True:
        window = _window_months(lookup, cursor, months)
        if window is None:
            break
        starts.append(cursor)
        cursor = shift_month(cursor, months)
        if cursor > last:
            break
    return tuple(starts)


def replay_paths(
    history: AlignedHistory,
    start: str,
    months: int,
    n_paths: int,
    starts: MarketStarts,
) -> dict[str, np.ndarray]:
    """Return supplied paths that replay one historical window.

    Rates, inflation, equity, and house-price growth use the historical values of that
    window. USD/GBP follows the historical monthly changes from the run's starting rate.
    """
    lookup = history.by_month()
    labels = _window_months(lookup, start, months)
    if labels is None:
        raise ConfigError(f"History has no complete window from {start}.", key="sources")
    rows = [lookup[month] for month in labels]
    return _paths_from_rows([rows] * n_paths, starts, months, n_paths)


def bootstrap_paths(
    history: AlignedHistory,
    months: int,
    n_paths: int,
    starts: MarketStarts,
    *,
    seed: int,
    block: int = BLOCK_MONTHS,
) -> dict[str, np.ndarray]:
    """Return supplied paths from a circular block bootstrap of joint history."""
    if block < 1:
        raise ConfigError("block must be at least 1.", key="block")
    draws = DrawSource(seed, n_paths)
    length = len(history.months)
    blocks = (months + block - 1) // block
    origins = []
    for index in range(blocks):
        draws.set_month(index)
        origins.append(np.floor(draws.random("evaluation.bootstrap") * length).astype(int))
    columns: list[list[MonthDrivers]] = []
    for path in range(n_paths):
        drawn: list[MonthDrivers] = []
        for origin in origins:
            start = int(origin[path]) % length
            for offset in range(block):
                drawn.append(history.months[(start + offset) % length])
                if len(drawn) == months:
                    break
            if len(drawn) == months:
                break
        columns.append(drawn)
    return _paths_from_rows(columns, starts, months, n_paths)


def _month_drivers(series: HistoricalSeries, month: str) -> MonthDrivers | None:
    previous = shift_month(month, -1)
    year_ago = shift_month(month, -MONTHS_PER_YEAR)
    needed = (
        (series.cpi, month),
        (series.cpi, year_ago),
        (series.rpi, month),
        (series.rpi, previous),
        (series.bank_rate, month),
        (series.mortgage_rate, month),
        (series.gilt_yield, month),
        (series.house_prices, month),
        (series.house_prices, previous),
        (series.equity_developed, month),
        (series.equity_us_large_cap, month),
        (series.usd_to_gbp, month),
        (series.usd_to_gbp, previous),
    )
    if any(key not in values or not math.isfinite(values[key]) for values, key in needed):
        return None
    savings = series.savings_rate.get(month)
    if savings is not None and not math.isfinite(savings):
        savings = None
    if month < SAVINGS_START:
        savings = None
    previous_price = series.house_prices[previous]
    previous_fx = series.usd_to_gbp[previous]
    if (
        previous_price <= 0
        or previous_fx <= 0
        or series.cpi[year_ago] <= 0
        or series.rpi[previous] <= 0
    ):
        return None
    return MonthDrivers(
        month=month,
        cpi=series.cpi[month] / series.cpi[year_ago] - 1.0,
        rpi=series.rpi[month] / series.rpi[previous] - 1.0,
        bank_rate=series.bank_rate[month],
        mortgage_rate=series.mortgage_rate[month],
        savings_rate=savings,
        gilt_yield=series.gilt_yield[month],
        house_growth=series.house_prices[month] / previous_price - 1.0,
        equity_developed=series.equity_developed[month],
        equity_us_large_cap=series.equity_us_large_cap[month],
        fx_change=series.usd_to_gbp[month] / previous_fx - 1.0,
    )


def _window_months(
    lookup: Mapping[str, MonthDrivers], start: str, months: int
) -> tuple[str, ...] | None:
    labels = tuple(shift_month(start, offset) for offset in range(months))
    if any(month not in lookup for month in labels):
        return None
    return labels


def _paths_from_rows(
    columns: Sequence[Sequence[MonthDrivers]],
    starts: MarketStarts,
    months: int,
    n_paths: int,
) -> dict[str, np.ndarray]:
    cpi = np.empty((months, n_paths))
    rpi = np.empty((months, n_paths))
    bank = np.empty((months, n_paths))
    mortgage = np.empty((months, n_paths))
    gilt = np.empty((months, n_paths))
    houses = np.empty((months, n_paths))
    developed = np.empty((months, n_paths))
    us = np.empty((months, n_paths))
    fx = np.empty((months, n_paths))
    savings = np.empty((months, n_paths))
    supply_savings = True
    for path, rows in enumerate(columns):
        level = starts.usd_to_gbp
        for month, row in enumerate(rows):
            cpi[month, path] = row.cpi
            rpi[month, path] = row.rpi
            bank[month, path] = max(RATE_FLOOR, row.bank_rate)
            mortgage[month, path] = max(RATE_FLOOR, row.mortgage_rate)
            gilt[month, path] = max(RATE_FLOOR, row.gilt_yield)
            houses[month, path] = row.house_growth
            developed[month, path] = row.equity_developed
            us[month, path] = row.equity_us_large_cap
            level *= 1.0 + row.fx_change
            fx[month, path] = level
            if row.savings_rate is None:
                supply_savings = False
            else:
                savings[month, path] = max(RATE_FLOOR, row.savings_rate)
    paths = {
        CPI: cpi,
        RPI: rpi,
        BANK_RATE: bank,
        REFERENCE_MORTGAGE_RATE: mortgage,
        GILT_YIELD: gilt,
        HOUSE_PRICES_NOMINAL: houses,
        EQUITY_DEVELOPED: developed,
        EQUITY_US: us,
        USD_TO_GBP: fx,
    }
    if supply_savings:
        paths[SAVINGS_RATE] = savings
    if not all(np.isfinite(values).all() for values in paths.values()):
        raise ConfigError("A historical path is not finite.", key="sources")
    return paths
