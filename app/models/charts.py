"""History and simulated-futures charts of a driver page."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from functools import partial
from typing import Any

import numpy as np
import seaborn as sns
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter, MaxNLocator

from app.models.driver import Driver, Futures, History
from app.results.charts import INK, LINE, MUTED, _cached, _figure, _narrow
from app.style import ACCENT, box
from household_planner.calendar import CalendarMonth, SimulationPeriod

OUTER = "#e8f0f8"
INNER = "#c9dbee"
PESSIMISTIC = "#b3261e"
OPTIMISTIC = "#1d6b4f"


def ends(driver: Driver) -> tuple[int, int]:
    """Return the band indexes of the pessimistic and optimistic outcomes."""
    return (4, 0) if driver.high_is_bad else (0, 4)


def _axes(driver: Driver, width: float, xlabel: str) -> tuple[Figure, Axes]:
    figure, axes = _figure(width, 3.0 if _narrow(width) else 3.3)
    axes.grid(axis="y", color=LINE, linewidth=0.6)
    axes.set_axisbelow(True)
    axes.yaxis.set_major_locator(MaxNLocator(5))
    axes.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:.2f}%"))
    axes.xaxis.set_major_locator(MaxNLocator(4 if _narrow(width) else 8, integer=True))
    axes.set_xlabel(xlabel)
    axes.set_ylabel(f"{driver.name}\n({driver.unit})")
    axes.margins(x=0.02, y=0.08)
    return figure, axes


def _line(axes: Axes, x: Sequence[float], y: np.ndarray, **style: Any) -> None:
    sns.lineplot(x=x, y=y, estimator=None, legend=False, ax=axes, **style)


def _shade(axes: Axes, x: Sequence[float], values: np.ndarray) -> None:
    axes.fill_between(x, values[0], values[4], color=OUTER, linewidth=0, gid="outer")
    axes.fill_between(x, values[1], values[3], color=INNER, linewidth=0, gid="inner")


def history_chart(driver: Driver, history: History, width: float) -> Figure:
    """Draw the observed series over the fitted distribution."""
    figure, axes = _axes(driver, width, "Year")
    x = list(history.years)
    _year_ticks(axes, x, x, width)
    _shade(axes, x, history.fitted * 100)
    axes.plot(x, [history.average * 100] * len(x), color=ACCENT, linestyle="--", linewidth=1.3)
    _line(
        axes,
        x,
        history.observed * 100,
        color=INK,
        linewidth=1.5,
        marker="o",
        markersize=3,
        markeredgewidth=0,
    )
    return figure


def _year_ticks(axes: Axes, at: Sequence[float], years: Sequence[int], width: float) -> None:
    """Label whole calendar years at the given positions."""
    step = max(1, math.ceil(len(at) / (4 if _narrow(width) else 8)))
    axes.set_xticks(list(at[::step]), [str(year) for year in years[::step]])


def _position(month: CalendarMonth) -> float:
    return month.year + (month.month - 1) / 12


def futures_chart(
    driver: Driver, futures: Futures, width: float, period: SimulationPeriod | None = None
) -> Figure:
    """Draw the fan of simulated futures over the simulation period."""
    figure, axes = _axes(driver, width, "Calendar year")
    x = [_position(month) for month in futures.months]
    _year_ticks(axes, x, [month.year for month in futures.months], width)
    values = futures.bands * 100
    if len(x) == 1:
        x = [x[0] - 0.5, x[0] + 0.5]
        values = np.repeat(values, 2, axis=1)
    _shade(axes, x, values)
    if driver.marker is not None:
        month, label = driver.marker
        at = _position(month)
        inside = period is None or period.start <= month <= period.end
        if inside and x[0] <= at <= x[-1]:
            axes.axvline(at, color=MUTED, linestyle=":", linewidth=1.2, gid="marker")
            right = at > (x[0] + x[-1]) / 2
            axes.annotate(
                label,
                (at, 1),
                xycoords=axes.get_xaxis_transform(),
                xytext=(0, 3),
                textcoords="offset points",
                ha="right" if right else "left",
                va="bottom",
                color=MUTED,
                fontsize=8,
            )
    bad, good = ends(driver)
    _line(axes, x, values[bad], color=PESSIMISTIC, linestyle="--", linewidth=1.6)
    _line(axes, x, values[good], color=OPTIMISTIC, linestyle=":", linewidth=1.8)
    _line(axes, x, values[2], color=ACCENT, linewidth=2.2)
    return figure


def show(draw: Callable[[float], Figure], title: str, key: tuple[object, ...]) -> None:
    """Show a chart drawn for each container width it may fill."""
    with box("hp-chart-box hp-full"):
        for kind, size in (("wide", 9.0), ("medium", 5.0), ("narrow", 3.4)):
            image = box(f"hp-chart hp-chart-{kind}", "img")
            image.props["src"] = _cached(("models", *key), draw, size)
            image.props["alt"] = title


def show_history(driver: Driver, history: History, title: str) -> None:
    """Show the history and fit chart."""
    key = (driver, history.years, history.observed.tobytes(), history.fitted.tobytes())
    show(partial(history_chart, driver, history), title, key)


def show_futures(driver: Driver, futures: Futures, title: str, period: SimulationPeriod) -> None:
    """Show the simulated futures chart."""
    key = (driver, futures.months, futures.bands.tobytes(), period)
    show(partial(futures_chart, driver, futures, period=period), title, key)
