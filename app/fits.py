"""Reads saved fits, falling back to the UK historical set stored in the repository."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any

from app.outputs import month_label
from household_planner import macro
from household_planner.calendar import Calendar
from household_planner.config_io import REPOSITORY_ROOT
from household_planner.draws import DrawSource
from household_planner.fits import FitError, SavedFit, read_fit

FITS_FOLDER = "fits"
"""The folder inside a config folder that holds one JSON saved fit per driver."""

UK_FITS_FOLDER = REPOSITORY_ROOT / "fits" / "uk"
"""The committed UK historical saved-fit set used by the ordinary app run."""

LABELS: dict[str, str] = {
    "cpi": "CPI inflation",
    "rpi_gap_pre_reform": "RPI gap before the reform",
    "rpi_gap_post_reform": "RPI gap after the reform",
}
"""Display names of known drivers. Other drivers get a readable form of their id."""


def driver_label(driver: str) -> str:
    """Return the display name of an economic driver."""
    if driver in LABELS:
        return LABELS[driver]
    words = " ".join(driver.replace(".", "_").split("_")).strip()
    return words[:1].upper() + words[1:] or driver


def _process_drivers(process: type[Any], drivers: Iterable[str]) -> tuple[str, ...]:
    """Return the drivers a process takes from the given ones.

    A process with an optional `driver_prefix` takes every driver that starts with it, and
    falls back to its listed drivers when none does.
    """
    prefix = getattr(process, "driver_prefix", None)
    if prefix is None:
        return tuple(process.drivers)
    return tuple(driver for driver in drivers if driver.startswith(prefix)) or tuple(
        process.drivers
    )


def registered_drivers(drivers: Iterable[str] = ()) -> tuple[str, ...]:
    """Return the drivers the engine runs from saved fits, in registry order.

    Args:
        drivers: Drivers of the saved fits at hand. Those in a process's `driver_prefix`
            family replace that process's listed drivers.
    """
    given = tuple(drivers)
    return tuple(
        dict.fromkeys(
            driver
            for process in macro.FITTED_PROCESSES
            for driver in _process_drivers(process, given)
        )
    )


def supports(driver: str) -> bool:
    """Return whether a registered process accepts a saved fit for this driver."""
    return driver in registered_drivers((driver,))


@dataclass(frozen=True)
class LoadedFit:
    """A saved fit and the file it was read from.

    Attributes:
        file: Name of the file.
        fit: The saved fit.
        source_note: Which set the fit came from, when the app chose that set for the user.
    """

    file: str
    fit: SavedFit
    source_note: str = ""

    @property
    def label(self) -> str:
        """Display name of the fit's driver."""
        return driver_label(self.fit.driver)

    @property
    def identity(self) -> str:
        """The file, model, and seed that identify this fit."""
        return f"{self.file} · model {self.fit.model} · fit seed {self.fit.seed}"

    @property
    def sources(self) -> tuple[str, ...]:
        """One line for each data series the fit used."""
        return tuple(
            f"{source.source}, {month_label(source.start)} to {month_label(source.end)}, "
            f"released {source.release_date.isoformat()}"
            for source in self.fit.data
        )


LoadedFits = Mapping[str, LoadedFit]
NO_FITS: LoadedFits = MappingProxyType({})


def engine_fits(fits: LoadedFits) -> dict[str, SavedFit]:
    """Return loaded fits in the form the engine takes."""
    return {driver: loaded.fit for driver, loaded in fits.items()}


@dataclass(frozen=True)
class FitSet:
    """The saved fits found in a config folder.

    Attributes:
        folder: The folder searched for saved fits, or `None` without an external config folder.
        used: Fits the engine supports, by driver.
        unsupported: Fits for drivers the engine cannot run yet, by driver.
        error: Why the saved fits could not be loaded.
    """

    folder: Path | None = None
    used: LoadedFits = NO_FITS
    unsupported: LoadedFits = NO_FITS
    error: str | None = None


def _read(folder: Path) -> dict[str, LoadedFit]:
    """Read every saved fit in a folder, keyed by driver."""
    found: dict[str, LoadedFit] = {}
    for path in sorted(folder.iterdir()):
        if path.suffix != ".json" or path.name.startswith("."):
            continue
        fit = read_fit(path)
        if fit.driver in found:
            raise FitError(
                f"{found[fit.driver].file} and {path.name} both describe driver '{fit.driver}'."
            )
        found[fit.driver] = LoadedFit(path.name, fit)
    return found


def _complete_error(used: LoadedFits) -> str | None:
    """Return why a loaded set cannot quote a range, or `None` when it is complete."""
    if not used:
        return "A run needs a complete saved-fit set."
    missing = [driver for driver in registered_drivers(used) if driver not in used]
    if missing:
        return "A run needs a complete saved-fit set. Missing " + ", ".join(missing) + "."
    return None


def _load_folder(folder: Path, calendar: Calendar) -> FitSet:
    """Load every saved fit in a folder of JSON files."""
    try:
        if not folder.exists():
            return FitSet(folder)
        if not folder.is_dir():
            raise FitError(f"{folder}: expected a folder of saved fits.")
        found = _read(folder)
        drivers = registered_drivers(found)
        used = {driver: found[driver] for driver in drivers if driver in found}
        unsupported = {driver: fit for driver, fit in found.items() if driver not in used}
        macro.build_processes(engine_fits(used), DrawSource(0, 1), calendar)
    except (ValueError, OSError, RecursionError) as error:
        return FitSet(folder, error=str(error) or type(error).__name__)
    return FitSet(folder, MappingProxyType(used), MappingProxyType(unsupported))


def load_fits(config_folder: str | Path | None, calendar: Calendar) -> FitSet:
    """Load the saved fits in a config folder's `fits` folder.

    Every fit for a driver the engine registers is used. Fits for other drivers are set aside.
    A missing or empty folder gives no fits. Invalid fits are reported in `error`.
    """
    if config_folder is None:
        return FitSet()
    return _load_folder(Path(config_folder).expanduser() / FITS_FOLDER, calendar)


def load_ordinary_fits(calendar: Calendar) -> FitSet:
    """Load the committed UK historical fit set for a checkout with no external folder.

    The synthetic Models fits are not used. A missing, incomplete, invalid, or synthetic set
    is reported in `error`.
    """
    folder = UK_FITS_FOLDER
    if not folder.is_dir():
        return FitSet(
            folder,
            error="fits/uk: UK historical fits not found. Restore that stored set.",
        )
    loaded = _load_folder(folder, calendar)
    if loaded.error:
        return loaded
    if any(
        source.version == "synthetic-1" for fit in loaded.used.values() for source in fit.fit.data
    ):
        return FitSet(
            folder,
            error="The ordinary run needs the UK historical fits, not the synthetic Models fits.",
        )
    error = _complete_error(loaded.used)
    if error:
        return FitSet(folder, loaded.used, loaded.unsupported, error=error)
    return loaded


def _has_no_fits(folder: Path) -> bool:
    """Return whether a fits folder is missing or holds nothing but hidden files."""
    try:
        if not folder.exists() and not folder.is_symlink():
            return True
        return folder.is_dir() and all(path.name.startswith(".") for path in folder.iterdir())
    except OSError:
        return False


def load_run_fits(config_folder: str | Path | None, calendar: Calendar) -> FitSet:
    """Load the saved fits for the next app run.

    A config folder's own `fits` folder is used whenever it holds files, even an incomplete or
    invalid set. When that folder is missing or empty, the committed UK historical set is used
    and each fit says so in `source_note`.
    """
    if config_folder is None:
        return load_ordinary_fits(calendar)
    own = Path(config_folder).expanduser() / FITS_FOLDER
    if not _has_no_fits(own):
        return _load_folder(own, calendar)
    loaded = load_ordinary_fits(calendar)
    if loaded.error:
        return replace(
            loaded,
            error=f"No saved fits in {own}. The built-in UK fits in fits/uk failed: {loaded.error}",
        )
    note = "Using the built-in UK historical saved fits in fits/uk, as the config folder has none."
    used = {driver: replace(fit, source_note=note) for driver, fit in loaded.used.items()}
    return replace(loaded, used=MappingProxyType(used))


def source_note(fits: LoadedFits) -> str:
    """Return the note on where a set of fits came from, or an empty string."""
    return next((fit.source_note for fit in fits.values()), "")


def fixed_drivers(fits: LoadedFits) -> tuple[str, ...]:
    """Return the registered drivers that have no fit and so use fixed values."""
    return tuple(driver for driver in registered_drivers(fits) if driver not in fits)
