"""Tests for loading saved fits in the app."""

import asyncio
import shutil
from collections.abc import Awaitable, Callable
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app import adapter, main
from app.adapter import ScenarioResult, load_inputs, run_scenarios
from app.fits import (
    FITS_FOLDER,
    driver_label,
    fixed_drivers,
    load_fits,
    registered_drivers,
    supports,
)
from app.layout import Shell
from app.state import AppState
from household_planner import macro
from household_planner.calendar import Calendar, CalendarMonth
from household_planner.config import DEFAULT_CONFIG_FOLDER
from household_planner.engine import run_simulation
from household_planner.events.scenario import resolve_scenarios
from household_planner.fits import DataSource, SavedFit, write_fit
from tests.synthetic_fits import synthetic_fits

CALENDAR = Calendar(CalendarMonth(2030, 1))
SOURCE = DataSource(
    "Synthetic", CalendarMonth(2000, 1), CalendarMonth(2020, 1), date(2020, 2, 1), "s", 21
)


def _fit(driver: str, mean: float = 0.02, model: str = macro.YEARLY_AR1) -> SavedFit:
    """Return a synthetic fit."""
    draws = {"mean": [mean, mean], "persistence": [0.4, 0.4], "shock_scale": [0.01, 0.01]}
    arrays = {name: np.array(values) for name, values in draws.items()}
    return SavedFit(driver, model, (SOURCE,), 3, None, arrays, "limited", (), {driver: mean})


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """Return an external config folder with the synthetic example inputs."""
    shutil.copy(DEFAULT_CONFIG_FOLDER / "example_household.yaml", tmp_path / "household.yaml")
    shutil.copy(DEFAULT_CONFIG_FOLDER / "example_market.yaml", tmp_path / "market.yaml")
    return tmp_path


def _save(folder: Path, *drivers: str, mean: float = 0.02) -> dict[str, SavedFit]:
    """Save synthetic fits for the given drivers, or the complete example set."""
    if drivers:
        fits = {driver: _fit(driver, mean) for driver in drivers}
    else:
        fits = dict(synthetic_fits())
        if mean != 0.02:
            cpi = fits[macro.CPI]
            fits[macro.CPI] = SavedFit(
                cpi.driver,
                cpi.model,
                cpi.data,
                cpi.seed,
                cpi.diagnostics,
                dict(cpi.draws) | {"mean": cpi.draws["mean"] * 0.0 + mean},
                cpi.evidence_strength,
                cpi.validation,
                cpi.initial_state,
            )
    for driver, fit in fits.items():
        write_fit(fit, folder / FITS_FOLDER / f"{driver}.json")
    return fits


def _state(folder: Path) -> AppState:
    """Load an app state from a folder with a small run size."""
    state = main.load_state(folder)
    state.n_paths = 5
    return state


def _visit(state: AppState, check: Callable[[User, Shell], Awaitable[None]]) -> None:
    """Open the shell in a simulated browser and run a check."""
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check(user, shells[-1])

    asyncio.run(visit())


def test_no_saved_fits_stop_the_run(folder: Path) -> None:
    """Check that a folder without fits loads none and a run without them stops."""
    assert not load_fits(None, CALENDAR).used
    loaded = load_fits(folder, CALENDAR)
    assert not loaded.used and loaded.error is None
    (folder / FITS_FOLDER).mkdir()
    assert not load_fits(folder, CALENDAR).used

    config = load_inputs(folder)
    scenario = resolve_scenarios(config.household)[0]
    with pytest.raises(Exception, match="complete saved-fit set"):
        next(run_scenarios(config, [scenario.name], n_paths=5, seed=7, fits=loaded.used))


def test_runs_use_and_record_saved_fits(folder: Path) -> None:
    """Check that runs pass the saved fits to the engine and record them."""
    fits = _save(folder)
    loaded = load_fits(folder, CALENDAR)
    assert loaded.error is None
    assert list(loaded.used) == [driver for driver in registered_drivers() if driver in fits]
    assert set(loaded.used) == set(fits)

    config = load_inputs(folder)
    scenario = resolve_scenarios(config.household)[0]
    (run,) = run_scenarios(config, [scenario.name], n_paths=5, seed=7, fits=loaded.used)
    expected = run_simulation(scenario, config.market, n_paths=5, seed=7, monthly=True, fits=fits)
    assert run.result == expected
    assert run.fits[macro.CPI].file == "cpi.json"
    assert run.fits[macro.CPI].fit == fits[macro.CPI]


class _LaterProcess:
    """A stand-in for a process the engine registers later."""

    name = "later"
    drivers = ("later_driver",)

    def __init__(self, *_: Any) -> None:
        pass


def test_later_drivers_load_without_new_code(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that any registered driver's fit is loaded and passed on."""
    _save(folder, "later_driver")
    before = load_fits(folder, CALENDAR)
    assert not before.used and list(before.unsupported) == ["later_driver"]

    monkeypatch.setattr(macro, "FITTED_PROCESSES", (*macro.FITTED_PROCESSES, _LaterProcess))
    loaded = load_fits(folder, CALENDAR)
    assert "later_driver" in registered_drivers()
    assert list(loaded.used) == ["later_driver"] and not loaded.unsupported
    expected = tuple(driver for driver in registered_drivers() if driver not in loaded.used)
    assert fixed_drivers(loaded.used) == expected
    assert set(macro.InflationProcess.drivers) <= set(expected)
    assert driver_label("later_driver") == "Later driver"

    passed: list[Any] = []

    def recording_run(*args: Any, **kwargs: Any) -> Any:
        passed.append(kwargs["fits"])
        return run_simulation(*args, **(kwargs | {"fits": synthetic_fits() | dict(kwargs["fits"])}))

    monkeypatch.setattr(adapter, "run_simulation", recording_run)
    config = load_inputs(folder)
    name = config.household.scenarios[0].name
    (run,) = run_scenarios(config, [name], n_paths=5, fits=loaded.used)
    assert list(passed[0]) == ["later_driver"] and "later_driver" in run.fits


class _FamilyProcess:
    """A stand-in for a process that accepts a family of drivers by prefix."""

    name = "family"
    drivers = ("family.default",)
    driver_prefix = "family."

    def __init__(self, *_: Any) -> None:
        pass


def test_prefix_drivers_load_and_are_passed_on(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that a driver in a process's `driver_prefix` family is loaded and passed on."""
    _save(folder, "family.other")
    assert list(load_fits(folder, CALENDAR).unsupported) == ["family.other"]

    monkeypatch.setattr(macro, "FITTED_PROCESSES", (*macro.FITTED_PROCESSES, _FamilyProcess))
    checked: list[list[str]] = []
    with monkeypatch.context() as loading:
        loading.setattr(macro, "build_processes", lambda fits, *_: checked.append(list(fits)))
        loaded = load_fits(folder, CALENDAR)

    assert loaded.error is None and not loaded.unsupported
    assert list(loaded.used) == ["family.other"] and checked == [["family.other"]]
    assert supports("family.other") and not supports("unrelated")
    assert "family.default" in registered_drivers()
    assert "family.default" not in fixed_drivers(loaded.used)

    passed: list[Any] = []

    def recording_run(*args: Any, **kwargs: Any) -> Any:
        fits = kwargs.pop("fits")
        passed.append(fits)
        return run_simulation(*args, fits=synthetic_fits() | dict(fits), **kwargs)

    monkeypatch.setattr(adapter, "run_simulation", recording_run)
    config = load_inputs(folder)
    name = config.household.scenarios[0].name
    (run,) = run_scenarios(config, [name], n_paths=5, fits=loaded.used)
    assert list(passed[0]) == ["family.other"] and "family.other" in run.fits


@pytest.mark.parametrize(
    ("content", "message"),
    [("{", "not a valid JSON file"), ('{"format_version": 1}', "missing")],
)
def test_invalid_files_are_reported(folder: Path, content: str, message: str) -> None:
    """Check that a malformed saved fit gives a clear error naming the file."""
    (folder / FITS_FOLDER).mkdir()
    (folder / FITS_FOLDER / "cpi.json").write_text(content, encoding="utf-8")
    loaded = load_fits(folder, CALENDAR)
    assert loaded.error and "cpi.json" in loaded.error and message in loaded.error
    assert not loaded.used


def test_unusable_fits_are_reported(folder: Path) -> None:
    """Check incomplete, repeated, and unsupported-model fits."""
    _save(folder, macro.CPI)
    assert "also needs" in (load_fits(folder, CALENDAR).error or "")

    write_fit(_fit(macro.CPI), folder / FITS_FOLDER / "copy.json")
    assert "both describe driver 'cpi'" in (load_fits(folder, CALENDAR).error or "")
    (folder / FITS_FOLDER / "copy.json").unlink()

    _save(folder)
    write_fit(_fit(macro.CPI, model="unknown"), folder / FITS_FOLDER / "cpi.json")
    assert "model must be one of" in (load_fits(folder, CALENDAR).error or "")


def test_app_runs_with_fits_and_names_them(folder: Path) -> None:
    """Check that the app shows the drivers, runs with the fits, and identifies them."""
    _save(folder)
    state = _state(folder)

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("Economic drivers for the next run")
        await user.should_see("Fitted models:")
        user.find("Run simulation").click()
        await user.should_see("Economic drivers used for these results", retries=100)
        assert all(set(run.fits) == set(synthetic_fits()) for run in state.results)
        await user.should_see("cpi.json")

        earlier: tuple[ScenarioResult, ...] = state.results
        _save(folder, mean=0.03)
        user.find("Reload saved fits").click()
        await user.should_see("The saved fits changed since the last run.")
        assert "hp-dim" in shell.results.classes and state.results is earlier

        user.find("Run again").click()
        for _ in range(200):
            if state.results is not earlier:
                break
            await asyncio.sleep(0.02)
        assert state.results[0].fits[macro.CPI].fit.draws["mean"][0] == 0.03
        assert "hp-dim" not in shell.results.classes

    _visit(state, check)


def test_app_without_fits_says_fixed_values(folder: Path) -> None:
    """Check the empty state when no saved fits exist."""

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("No fitted models. Every economic driver uses fixed values.")

    _visit(_state(folder), check)
    _visit(AppState(load_inputs(), "Example"), check)


def test_app_shows_fit_errors_and_retries(folder: Path) -> None:
    """Check that an invalid fit blocks the run until it is fixed."""
    _save(folder, macro.CPI)
    state = _state(folder)

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("Could not load the saved fits: The inflation process also needs")
        user.find("Run simulation").click()
        await user.should_see("Fix the saved fits in the config folder, then try again.")
        assert not state.results and not state.running

        _save(folder)
        user.find("Try again").click()
        await user.should_see("Economic drivers used for these results", retries=100)
        assert state.fits.error is None and state.results[0].fits

    _visit(state, check)
