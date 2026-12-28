"""The saved fits the Models area shows."""

from __future__ import annotations

from app.fits import FitSet, engine_fits, load_fits
from app.models.inflation import EXAMPLE_FOLDER
from household_planner.calendar import Calendar, CalendarMonth
from household_planner.fits import FitError, SavedFit


def shown_fits(fits: FitSet) -> dict[str, SavedFit]:
    """Return every saved fit, including those the engine does not run yet.

    Raises:
        FitError: If the saved fits could not be loaded.
    """
    if fits.error is not None:
        raise FitError(fits.error)
    return engine_fits(fits.used) | engine_fits(fits.unsupported)


def example_fits(start: CalendarMonth) -> dict[str, SavedFit]:
    """Return the synthetic example fits."""
    return shown_fits(load_fits(EXAMPLE_FOLDER, Calendar(start)))
