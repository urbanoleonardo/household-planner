"""Give engine and app tests a complete synthetic fit set unless they pass one."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from functools import wraps
from pathlib import Path
from typing import Any

import pytest

from household_planner import config, engine, household_sheet
from tests.example_fixture import EARLIER_EXAMPLE
from tests.synthetic_fits import synthetic_fits

_ORIGINAL_RUN = engine.run_simulation
_ORIGINAL_CONFIG_FILE = config._config_file


def _earlier_config_file(folder: Path, kind: str) -> Path:
    """Serve the earlier example household in place of the repository's default."""
    path = _ORIGINAL_CONFIG_FILE(folder, kind)
    if kind == "household" and folder.resolve() == config.DEFAULT_CONFIG_FOLDER:
        return EARLIER_EXAMPLE
    return path


# Test modules load the default config set at import time, so this applies at once.
config._config_file = _earlier_config_file
household_sheet.EXAMPLE_HOUSEHOLD = EARLIER_EXAMPLE


@wraps(_ORIGINAL_RUN)
def _run_with_fits(*args: Any, **kwargs: Any) -> Any:
    """Call `run_simulation`, supplying the synthetic set when no fits are given."""
    if _FILL_FITS and not kwargs.get("fits"):
        kwargs["fits"] = synthetic_fits()
    return _ORIGINAL_RUN(*args, **kwargs)


def _rebind(original: object, replacement: object) -> None:
    """Point every imported alias of `original` at `replacement`."""
    for module in list(sys.modules.values()):
        namespace = getattr(module, "__dict__", None)
        if not namespace or getattr(module, "__name__", "") == __name__:
            continue
        for name, value in list(namespace.items()):
            if value is original:
                setattr(module, name, replacement)


_FILL_FITS = True


def pytest_runtest_setup(item: pytest.Item) -> None:
    """Leave the golden baseline and the missing-fit checks on the real engine."""
    global _FILL_FITS
    config._config_file = (
        _ORIGINAL_CONFIG_FILE
        if item.path.name in {"test_config_scenarios.py", "test_example_household.py"}
        else _earlier_config_file
    )
    _FILL_FITS = item.path.name not in {
        "test_golden_baseline.py",
        "test_complete_fits.py",
        "test_app_fits.py",
    }


@pytest.fixture(scope="session", autouse=True)
def complete_fit_set() -> Iterator[None]:
    """Supply the synthetic fit set unless the current test turns that off."""
    engine.run_simulation = _run_with_fits  # type: ignore[method-assign]
    _rebind(_ORIGINAL_RUN, _run_with_fits)
    try:
        yield
    finally:
        engine.run_simulation = _ORIGINAL_RUN  # type: ignore[method-assign]
        _rebind(_run_with_fits, _ORIGINAL_RUN)


@pytest.fixture
def fits() -> dict[str, Any]:
    """Return the complete synthetic saved-fit set."""
    return synthetic_fits()
