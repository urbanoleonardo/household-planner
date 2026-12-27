"""Mapping between simulation month offsets and calendar months."""

from __future__ import annotations

from dataclasses import dataclass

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
