"""Load the synthetic saved-fit set used by engine and app tests."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np

from household_planner.fits import SavedFit, read_fit

FITS_FOLDER = Path(__file__).resolve().parents[1] / "app" / "models" / "example" / "fits"
"""The synthetic Models example fits, labeled synthetic."""
FITS_FOLDER_ID = "app/models/example/fits"
SYNTHETIC_VERSION = "synthetic-1"


@cache
def synthetic_fits() -> dict[str, SavedFit]:
    """Return the complete synthetic saved-fit set, keyed by driver."""
    fits = {}
    for path in sorted(FITS_FOLDER.glob("*.json")):
        fit = read_fit(path)
        fits[fit.driver] = fit
    return fits


def fit_set_identity() -> dict[str, Any]:
    """Return the recorded identity of the synthetic golden fit set."""
    files = []
    for path in sorted(FITS_FOLDER.glob("*.json")):
        fit = read_fit(path)
        files.append(
            {
                "file": path.name,
                "driver": fit.driver,
                "model": fit.model,
                "seed": fit.seed,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "data": [
                    {
                        "source": source.source,
                        "version": source.version,
                        "start": str(source.start),
                        "end": str(source.end),
                    }
                    for source in fit.data
                ],
            }
        )
    return {
        "label": "synthetic",
        "folder": FITS_FOLDER_ID,
        "version": SYNTHETIC_VERSION,
        "files": files,
    }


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
