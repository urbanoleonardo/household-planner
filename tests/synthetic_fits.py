"""Load the synthetic saved-fit set used by engine and app tests."""

from __future__ import annotations

from dataclasses import replace
from functools import cache
from pathlib import Path

import numpy as np

from household_planner.fits import SavedFit, read_fit

FITS_FOLDER = Path(__file__).resolve().parents[1] / "app" / "models" / "example" / "fits"
"""The synthetic Models example fits, labeled synthetic."""


@cache
def synthetic_fits() -> dict[str, SavedFit]:
    """Return the complete synthetic saved-fit set, keyed by driver."""
    fits = {}
    for path in sorted(FITS_FOLDER.glob("*.json")):
        fit = read_fit(path)
        fits[fit.driver] = fit
    return fits


def complete_fits(**changes: SavedFit) -> dict[str, SavedFit]:
    """Return the synthetic set with any driver fits replaced."""
    return filled(changes)


def filled(fits: dict[str, SavedFit] | None = None) -> dict[str, SavedFit]:
    """Return a complete set, keeping the given driver fits and independent shocks."""
    merged = synthetic_fits() | (fits or {})
    link = merged["driver_correlations"]
    draws = dict(link.draws)
    eye = np.eye(draws["correlation"].shape[-1])
    draws["correlation"] = np.broadcast_to(eye, draws["correlation"].shape).copy()
    merged["driver_correlations"] = replace(link, draws=draws)
    return merged
