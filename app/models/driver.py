"""What the Models area shows about one economic driver."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

import numpy as np

from household_planner.calendar import CalendarMonth, SimulationPeriod
from household_planner.config import ConfigSet
from household_planner.fits import EVIDENCE_STRENGTHS, DataSource, SavedFit, ValidationResult

PERCENTILES = (10, 25, 50, 75, 90)


def rate(value: float) -> str:
    """Format a decimal rate as a percentage with two decimals."""
    shown = round(value * 100, 2) + 0.0
    return f"{shown:.2f}%"


def points(value: float) -> str:
    """Format a decimal difference of rates in percentage points."""
    shown = round(value * 100, 2) + 0.0
    return f"{shown:.2f} pp"


def number(value: float) -> str:
    """Format a plain number with two decimals."""
    return f"{value:.2f}"


@dataclass(frozen=True)
class Range:
    """A typical value and the ends of its range."""

    typical: float
    low: float | None = None
    high: float | None = None


@dataclass(frozen=True)
class Parameter:
    """One fitted parameter's estimate and uncertainty."""

    label: str
    values: Range
    unit: Callable[[float], str] = rate

    @classmethod
    def of(cls, label: str, draws: np.ndarray, unit: Callable[[float], str] = rate) -> Parameter:
        """Summarize draws as their median and 10th to 90th percentile range."""
        return cls(label, summarize(draws), unit)


@dataclass(frozen=True, eq=False)
class History:
    """Observed values and the fitted distribution over the same years.

    Attributes:
        years: Calendar year of each observation.
        observed: Observed values.
        fitted: Fitted percentiles, shaped (len(PERCENTILES), years).
        average: The fitted long-run average.
    """

    years: tuple[int, ...]
    observed: np.ndarray
    fitted: np.ndarray
    average: float


@dataclass(frozen=True)
class FuturesRequest:
    """What a source of simulated futures needs.

    `config` holds the inputs the futures depend on, and `inputs` is the part of them that
    makes a changed request.
    """

    fits: Mapping[str, SavedFit]
    period: SimulationPeriod
    n_paths: int
    seed: int
    config: ConfigSet | None = field(default=None, compare=False, repr=False)
    inputs: object = None


@dataclass(frozen=True, eq=False)
class Futures:
    """Simulated futures of one driver over a simulation period.

    Attributes:
        months: The month each step starts in.
        bands: Percentiles of each step, shaped (len(PERCENTILES), steps).
        overall: The average over the whole period.
        n_paths: Number of simulated futures.
        note: Where the futures come from.
        span: Number of months each step covers.
    """

    months: tuple[CalendarMonth, ...]
    bands: np.ndarray
    overall: Range
    n_paths: int
    note: str = ""
    span: int = 12


FuturesSource = Callable[[str, FuturesRequest], Futures | None]
"""Returns the simulated futures of a driver id, or `None` when it has none."""


@dataclass(frozen=True)
class Driver:
    """An economic driver as the Models area describes it.

    Attributes:
        id: Driver id.
        name: Name for display.
        subject: Name used at the start of a chart title.
        phrase: Name used inside a sentence.
        source: Planned data source.
        plain: What is modeled and what the model cannot capture.
        fixed: Returns the configured assumption the simulation uses without a fit.
        high_is_bad: Whether the pessimistic outcome is the high end.
        unit: Unit of the chart's value axis.
        marker: A month to mark on the simulated futures, with its label.
        basis: What the driver's figures measure, shown beside them.
        fixed_basis: Where the fixed assumption comes from, shown beside it.
        fixed_detail: Returns more about the assumptions the simulation uses without a fit.
        needs_fit: Whether inputs follow the driver only once it has a saved fit.
    """

    id: str
    name: str
    subject: str
    phrase: str
    source: str
    plain: str
    fixed: Callable[[ConfigSet], Range | None]
    high_is_bad: bool = False
    unit: str = "% per year"
    marker: tuple[CalendarMonth, str] | None = None
    basis: str = ""
    fixed_basis: str = ""
    fixed_detail: Callable[[ConfigSet], str] | None = None
    needs_fit: bool = False


@dataclass(frozen=True)
class Fitted:
    """The contents of a driver page read from saved fits."""

    data: tuple[DataSource, ...]
    evidence: str
    checks: tuple[ValidationResult, ...]
    parameters: tuple[Parameter, ...]
    history: History | None
    futures: Futures | None
    observations: str = "yearly readings"
    note: str = ""

    @property
    def status(self) -> str:
        """The worst validation status, or an empty string before validation."""
        found = {check.status for check in self.checks}
        return next((s for s in ("fail", "warn", "pass") if s in found), "")


@dataclass(frozen=True)
class InputLink:
    """An input that follows a driver.

    Attributes:
        label: Name of the input.
        driver: Id of the driver it follows.
        scope: The scenario holding the input, or `None` for Shared setup.
        event_id: The event holding the input, if any.
        form: Key of the input's form.
        path: Path of the input in its form.
    """

    label: str
    driver: str
    scope: str | None
    event_id: str | None
    form: str
    path: tuple[str | int, ...]


@dataclass(frozen=True)
class DriverTab:
    """A Models tab that holds driver pages.

    Attributes:
        id: Tab id.
        label: Tab label.
        drivers: The drivers on the tab.
        read: Builds the fitted contents of each driver that has saved fits.
        fits: Ids of the saved fits the tab reads.
    """

    id: str
    label: str
    drivers: tuple[Driver, ...]
    read: Callable[[FuturesRequest, FuturesSource], Mapping[str, Fitted]] = field(
        default=lambda request, futures: {}
    )
    fits: tuple[str, ...] = ()


def summarize(values: np.ndarray) -> Range:
    """Return the median and the 10th to 90th percentile range of values."""
    low, mid, high = (float(v) for v in np.percentile(values, [10, 50, 90]))
    return Range(mid, low, high)


def bands(paths: np.ndarray) -> np.ndarray:
    """Return the percentiles of paths shaped (steps, paths)."""
    return np.percentile(paths, PERCENTILES, axis=1)


def weakest(fits: tuple[SavedFit, ...]) -> str:
    """Return the weakest evidence strength among fits."""
    return max((fit.evidence_strength for fit in fits), key=EVIDENCE_STRENGTHS.index)


def sources(fits: tuple[SavedFit, ...]) -> tuple[DataSource, ...]:
    """Return the data sources of fits without repeats."""
    return tuple(dict.fromkeys(source for fit in fits for source in fit.data))
