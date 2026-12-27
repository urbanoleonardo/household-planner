"""Mapping between simulation month offsets and calendar months, and the simulation period."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from household_planner.config import (
    MAX_SIMULATION_MONTHS,
    check_simulation_months,
    located_error,
)

MONTHS_PER_YEAR = 12


def _check_integer(value: object, name: str) -> None:
    """Raise if a value is not an integer."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer.")


@dataclass(frozen=True, order=True)
class CalendarMonth:
    """One month of one year.

    Attributes:
        year: The year.
        month: The month, from 1 for January to 12 for December.
    """

    year: int
    month: int

    def __post_init__(self) -> None:
        _check_integer(self.year, "year")
        _check_integer(self.month, "month")
        if not 1 <= self.month <= MONTHS_PER_YEAR:
            raise ValueError("month must be between 1 and 12.")

    def __str__(self) -> str:
        return f"{self.year:04d}-{self.month:02d}"

    def _index(self) -> int:
        """Return the number of months since January of year 0."""
        return self.year * MONTHS_PER_YEAR + self.month - 1


@dataclass(frozen=True)
class Calendar:
    """The calendar of a simulation whose month 0 is `start`."""

    start: CalendarMonth

    def month_at(self, offset: int) -> CalendarMonth:
        """Return the calendar month `offset` months after the start.

        The offset may be negative or past the end of the simulation.
        """
        _check_integer(offset, "offset")
        year, month = divmod(self.start._index() + offset, MONTHS_PER_YEAR)
        return CalendarMonth(year, month + 1)

    def offset_of(self, month: CalendarMonth) -> int:
        """Return how many months after the start a calendar month falls.

        The result is negative for months before the start.
        """
        return month._index() - self.start._index()


def local_month() -> CalendarMonth:
    """Return the month of today's local date."""
    today = date.today()
    return CalendarMonth(today.year, today.month)


@dataclass(frozen=True)
class SimulationPeriod:
    """The months a simulation covers.

    Attributes:
        start: The first simulated month.
        months: The number of simulated months.
    """

    start: CalendarMonth
    months: int

    def __post_init__(self) -> None:
        check_simulation_months(self.months)

    @property
    def end(self) -> CalendarMonth:
        """The last simulated month."""
        return Calendar(self.start).month_at(self.months - 1)

    def months_through(self, end: CalendarMonth) -> int:
        """Return the length of a period from this start through `end`.

        Raises:
            ConfigError: If `end` is before the start or beyond the longest simulation.
        """
        months = Calendar(self.start).offset_of(end) + 1
        if months < 1:
            raise located_error(
                "config", "simulation_months", f"the end must be {self.start} or later."
            )
        if months > MAX_SIMULATION_MONTHS:
            latest = Calendar(self.start).month_at(MAX_SIMULATION_MONTHS - 1)
            raise located_error(
                "config",
                "simulation_months",
                f"the end must be {latest} or earlier, at most {MAX_SIMULATION_MONTHS} months.",
            )
        return months
