"""The saved format for fitted models and their parameter draws.

A fit is one JSON file. Reading and writing it need only NumPy, so the engine and the app can
use fits without PyMC.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields
from datetime import date
from pathlib import Path
from types import MappingProxyType
from typing import Any

import numpy as np

from household_planner.calendar import CalendarMonth
from household_planner.config import ConfigError, parse_start_month
from household_planner.config_io import REPOSITORY_ROOT

FORMAT_VERSION = 1
EVIDENCE_STRENGTHS = ("strong", "moderate", "limited")
VALIDATION_STATUSES = ("pass", "warn", "fail")


class FitError(ValueError):
    """Raised when a saved fit is invalid, incomplete, or cannot be written."""


def _text(value: object, key: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise FitError(f"{key} must be a non-empty string.")
    return value


def _choice(value: object, key: str, options: tuple[str, ...]) -> str:
    if value not in options:
        raise FitError(f"{key} must be one of {', '.join(options)}.")
    return str(value)


def _integer(value: object, key: str, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int | np.integer) or value < minimum:
        raise FitError(f"{key} must be a whole number of {minimum} or more.")
    return int(value)


def _number(value: object, key: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float | np.integer | np.floating):
        raise FitError(f"{key} must be a finite number.")
    if not math.isfinite(value):
        raise FitError(f"{key} must be a finite number.")
    return float(value)


def _optional_number(value: object, key: str) -> float | None:
    return None if value is None else _number(value, key)


def _month(value: object, key: str) -> CalendarMonth:
    if isinstance(value, CalendarMonth):
        value = str(value)
    try:
        return CalendarMonth(*parse_start_month(value))
    except ConfigError as error:
        raise FitError(f"{key} must be a month written as YYYY-MM.") from error


def _date(value: object, key: str) -> date:
    if type(value) is date:
        return value
    try:
        parsed = date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        parsed = None
    if parsed is None or parsed.isoformat() != value:
        raise FitError(f"{key} must be a date written as YYYY-MM-DD.")
    return parsed


def _array(value: object, key: str) -> np.ndarray:
    """Return a read-only float copy of a non-empty array of finite numbers."""
    try:
        array = np.asarray(value)
    except ValueError as error:
        raise FitError(f"{key} must be a rectangular array of numbers.") from error
    if array.dtype.kind not in "iuf" or array.ndim == 0 or array.size == 0:
        raise FitError(f"{key} must be a non-empty array of numbers.")
    array = np.array(array, dtype=float)
    if not np.all(np.isfinite(array)):
        raise FitError(f"{key} must hold only finite numbers.")
    array.flags.writeable = False
    return array


def _named[T](value: object, key: str, parse: Callable[[object, str], T]) -> Mapping[str, T]:
    """Return a read-only mapping of names to parsed values."""
    if not isinstance(value, Mapping):
        raise FitError(f"{key} must be a mapping of names to values.")
    return MappingProxyType(
        {_text(name, key): parse(item, f"{key}.{name}") for name, item in value.items()}
    )


def _items[T: (DataSource, ValidationResult)](
    value: object, key: str, cls: type[T]
) -> tuple[T, ...]:
    if not isinstance(value, tuple | list):
        raise FitError(f"{key} must be a list.")
    return tuple(_section(cls, item, f"{key}[{i}]") for i, item in enumerate(value))


def _section[T: (DataSource, ValidationResult, Diagnostics, SavedFit)](
    cls: type[T], value: object, key: str
) -> T:
    """Build a section from a mapping whose keys match its fields."""
    if isinstance(value, cls):
        return value
    if not isinstance(value, Mapping):
        raise FitError(f"{key} must be a mapping.")
    names = [f.name for f in fields(cls)]
    missing = [name for name in names if name not in value]
    if missing:
        raise FitError(f"{key}: missing {', '.join(missing)}.")
    unknown = sorted(str(name) for name in value if name not in names)
    if unknown:
        raise FitError(f"{key}: unknown {', '.join(unknown)}.")
    try:
        return cls(**value)
    except FitError as error:
        raise FitError(f"{key}.{error}") from error


def _set(target: object, **values: Any) -> None:
    for name, value in values.items():
        object.__setattr__(target, name, value)


@dataclass(frozen=True)
class DataSource:
    """One data series a fit used.

    Attributes:
        source: Name of the source, such as a publisher and series id.
        start: First month of the data used.
        end: Last month of the data used.
        release_date: Date the data was released.
        version: Version of the data.
        observations: Number of observations used from it.
    """

    source: str
    start: CalendarMonth
    end: CalendarMonth
    release_date: date
    version: str
    observations: int

    def __post_init__(self) -> None:
        _set(
            self,
            source=_text(self.source, "source"),
            start=_month(self.start, "start"),
            end=_month(self.end, "end"),
            release_date=_date(self.release_date, "release_date"),
            version=_text(self.version, "version"),
            observations=_integer(self.observations, "observations", 1),
        )
        if self.end < self.start:
            raise FitError("end must be on or after start.")


@dataclass(frozen=True)
class Diagnostics:
    """Sampler diagnostics of a fit, summarized over its parameters."""

    max_r_hat: float
    min_effective_sample_size: float
    divergences: int

    def __post_init__(self) -> None:
        _set(
            self,
            max_r_hat=_number(self.max_r_hat, "max_r_hat"),
            min_effective_sample_size=_number(
                self.min_effective_sample_size, "min_effective_sample_size"
            ),
            divergences=_integer(self.divergences, "divergences"),
        )
        if self.max_r_hat <= 0 or self.min_effective_sample_size < 0:
            raise FitError("max_r_hat must be above 0 and min_effective_sample_size 0 or more.")


@dataclass(frozen=True)
class ValidationResult:
    """The outcome of one validation check.

    `value` and `threshold` are `None` for checks without a single number.
    """

    name: str
    status: str
    detail: str
    value: float | None
    threshold: float | None

    def __post_init__(self) -> None:
        _set(
            self,
            name=_text(self.name, "name"),
            status=_choice(self.status, "status", VALIDATION_STATUSES),
            detail=_text(self.detail, "detail"),
            value=_optional_number(self.value, "value"),
            threshold=_optional_number(self.threshold, "threshold"),
        )


@dataclass(frozen=True, eq=False)
class SavedFit:
    """A fitted model of one economic driver.

    Attributes:
        driver: Id of the economic driver, such as `cpi`.
        model: Id of the model that was fitted.
        data: The data series the fit used.
        seed: Seed of the fit.
        diagnostics: Sampler diagnostics, or `None` for a fit computed without a sampler.
        draws: Draws of each parameter in the engine's units. The first axis is the draw, and
            the same index across parameters is one joint set of parameters.
        evidence_strength: One of `EVIDENCE_STRENGTHS`.
        validation: Results of the validation checks. May be empty before validation.
        initial_state: Latest observed values a simulation starts from. May be empty.
    """

    driver: str
    model: str
    data: tuple[DataSource, ...]
    seed: int
    diagnostics: Diagnostics | None
    draws: Mapping[str, np.ndarray]
    evidence_strength: str
    validation: tuple[ValidationResult, ...]
    initial_state: Mapping[str, float]

    def __post_init__(self) -> None:
        _set(
            self,
            driver=_text(self.driver, "driver"),
            model=_text(self.model, "model"),
            data=_items(self.data, "data", DataSource),
            seed=_integer(self.seed, "seed"),
            diagnostics=(
                None
                if self.diagnostics is None
                else _section(Diagnostics, self.diagnostics, "diagnostics")
            ),
            draws=_named(self.draws, "draws", _array),
            evidence_strength=_choice(
                self.evidence_strength, "evidence_strength", EVIDENCE_STRENGTHS
            ),
            validation=_items(self.validation, "validation", ValidationResult),
            initial_state=_named(self.initial_state, "initial_state", _number),
        )
        if not self.data:
            raise FitError("data must list at least one data source.")
        if not self.draws:
            raise FitError("draws must hold at least one parameter.")
        if len({values.shape[0] for values in self.draws.values()}) != 1:
            raise FitError("draws must have the same number of draws for every parameter.")

    @property
    def draw_count(self) -> int:
        """Number of draws of each parameter."""
        return next(iter(self.draws.values())).shape[0]

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, SavedFit):
            return NotImplemented
        return _to_plain(self) == _to_plain(other)


def _to_plain(value: Any) -> Any:
    """Convert a fit value to its JSON form."""
    if isinstance(value, SavedFit | DataSource | Diagnostics | ValidationResult):
        return {f.name: _to_plain(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, Mapping):
        return {name: _to_plain(item) for name, item in value.items()}
    if isinstance(value, tuple):
        return [_to_plain(item) for item in value]
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, CalendarMonth | date):
        return str(value)
    return value


def read_fit(path: str | Path) -> SavedFit:
    """Read a saved fit from a JSON file.

    Raises:
        FitError: If the file is missing, is not valid JSON, or holds an invalid fit.
    """
    path = Path(path).expanduser()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise FitError(f"{path}: saved fit not found.") from error
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise FitError(f"{path}: not a valid JSON file.") from error
    if not isinstance(raw, dict):
        raise FitError(f"{path}: expected a mapping of fit keys.")
    version = raw.pop("format_version", None)
    if type(version) is not int or version != FORMAT_VERSION:
        raise FitError(f"{path}: format_version must be {FORMAT_VERSION}.")
    try:
        return _section(SavedFit, raw, "fit")
    except FitError as error:
        raise FitError(f"{path}: {error}") from error


def write_fit(fit: SavedFit, path: str | Path) -> Path:
    """Write a fit to a JSON file outside the repository.

    The folder is created if needed, and an existing file is replaced.

    Returns:
        The path of the written file.

    Raises:
        FitError: If the path is inside the repository.
    """
    path = Path(path).expanduser()
    if path.resolve().is_relative_to(REPOSITORY_ROOT):
        raise FitError(
            f"{path}: fits cannot be written inside the repository {REPOSITORY_ROOT}. "
            "Choose a path outside it."
        )
    text = json.dumps({"format_version": FORMAT_VERSION} | _to_plain(fit), indent=2)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n", encoding="utf-8")
    return path
