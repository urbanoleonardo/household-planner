"""Tests for the fitted house price process on synthetic fits."""

import dataclasses
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml

from household_planner import engine, house_prices, house_prices_model, inflation_model, macro
from household_planner.calendar import Calendar, CalendarMonth
from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    PROPERTY_TYPES,
    ConfigError,
    EventSchema,
    event_household_from_mapping,
    load_market_priors,
)
from household_planner.config_io import event_household_to_mapping
from household_planner.draws import DrawSource
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, Timing
from household_planner.events.scenario import ResolvedScenario, load_scenarios
from household_planner.fits import DataSource, FitError, SavedFit, read_fit, write_fit
from household_planner.house_prices import HousePriceProcess, driver_id
from household_planner.macro import Inflation, Macro
from tests.example_fixture import EARLIER_EXAMPLE
from tests.synthetic_fits import filled

PRIORS = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
HOUSEHOLD_FILE = EARLIER_EXAMPLE
SCENARIO = load_scenarios(HOUSEHOLD_FILE)[0]
SCHEMA = EventSchema(EventConfig, Timing, REGISTRY.config_types())
SOURCE = DataSource(
    "Synthetic", CalendarMonth(2000, 1), CalendarMonth(2020, 1), date(2020, 2, 1), "s", 21
)
CALENDAR = Calendar(CalendarMonth(2030, 1))
AREA = "X00000001"
DRIVER = driver_id(AREA, "flat")


def _fit(
    driver: str = DRIVER,
    mean: float | np.ndarray = 0.0,
    persistence: float = 0.0,
    scale: float = 0.0,
    start: float = 0.0,
    model: str = macro.YEARLY_AR1,
) -> SavedFit:
    """Return a synthetic yearly fit."""
    means = np.atleast_1d(np.asarray(mean, dtype=float))
    draws = {
        "mean": means,
        "persistence": np.full(means.shape, persistence),
        "shock_scale": np.full(means.shape, scale),
    }
    state = "real_growth" if driver.startswith("house_prices.") else driver
    return SavedFit(driver, model, (SOURCE,), 1, None, draws, "limited", (), {state: start})


def _cpi(rate: float) -> dict[str, SavedFit]:
    """Return inflation fits with a constant CPI rate."""
    inflation = {
        d: _fit(d, rate if d == macro.CPI else 0.0) for d in macro.InflationProcess.drivers
    }
    return filled(inflation)


def _home(**values: Any) -> ResolvedScenario:
    """Return the example scenario with changes to its home."""
    mortgage = dataclasses.replace(
        SCENARIO.household.mortgage, **({"area": AREA, "property_type": "flat"} | values)
    )
    return dataclasses.replace(
        SCENARIO, household=dataclasses.replace(SCENARIO.household, mortgage=mortgage)
    )


def _home_values(
    monkeypatch: pytest.MonkeyPatch, scenario: ResolvedScenario, months: int, **kwargs: Any
) -> np.ndarray:
    """Run the engine and return each path's home value at the end of every month."""
    seen: list[np.ndarray] = []
    settle = engine.settle

    def record(state: Any, *args: Any) -> None:
        seen.append(state.home_value.copy())
        settle(state, *args)

    with monkeypatch.context() as patch:
        patch.setattr(engine, "settle", record)
        engine.run_simulation(scenario, PRIORS, n_paths=4, months=months, **kwargs)
    return np.array(seen)


def _process(fit: SavedFit, n_paths: int = 4) -> tuple[DrawSource, HousePriceProcess]:
    draws = DrawSource(7, n_paths)
    return draws, HousePriceProcess({fit.driver: fit}, draws, CALENDAR)


def _years(fit: SavedFit, years: int, n_paths: int = 4) -> np.ndarray:
    """Return the yearly real growth of a process."""
    draws, process = _process(fit, n_paths)
    flat = np.zeros(n_paths)
    inflation = Inflation(flat, flat, flat + 1.0)
    yearly = []
    for month in range(12 * years):
        draws.set_month(month)
        process.step(month, inflation)
        if month % 12 == 0:
            yearly.append(process.real)
    return np.array(yearly)


def test_worked_example(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check the worked example from the house price modeling note."""
    fit = _fit(mean=0.02, persistence=0.5, start=0.06)
    np.testing.assert_allclose(_years(fit, 1)[0], 0.04)

    fits = _cpi(0.02) | {DRIVER: fit}
    values = _home_values(monkeypatch, _home(purchase_price_gbp=300_000.0), 12, fits=fits)
    np.testing.assert_allclose(values[11], 318_240.0)


def test_one_process_covers_the_whole_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that the home grows steadily before, at, and after the remortgage."""
    fits = _cpi(0.02) | {DRIVER: _fit(mean=0.03)}
    values = _home_values(monkeypatch, _home(purchase_price_gbp=300_000.0), 60, fits=fits)

    monthly = (1.03 * 1.02) ** (1 / 12)
    expected = 300_000.0 * monthly ** np.arange(1, 61)
    np.testing.assert_allclose(values, np.repeat(expected[:, None], 4, axis=1))


def test_process_runs_without_a_housing_event(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that the home follows the process even when no housing event is active."""
    scenario = _home(purchase_price_gbp=300_000.0)
    events = tuple(e for e in scenario.events if e.type != "new_home")
    fits = _cpi(0.0) | {DRIVER: _fit(mean=0.05)}
    values = _home_values(monkeypatch, dataclasses.replace(scenario, events=events), 12, fits=fits)

    np.testing.assert_allclose(values[11], 315_000.0)


def test_configured_area_and_type_choose_the_fit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that the home follows its own series among several saved fits."""
    default = HousePriceProcess.drivers[0]
    fits = _cpi(0.0) | {default: _fit(default, 0.01), DRIVER: _fit(mean=0.05)}
    chosen = _home_values(monkeypatch, _home(purchase_price_gbp=100.0), 12, fits=fits)
    fallback = _home_values(
        monkeypatch, _home(purchase_price_gbp=100.0, area=None, property_type=None), 12, fits=fits
    )

    np.testing.assert_allclose(chosen[11], 105.0)
    np.testing.assert_allclose(fallback[11], 101.0)
    with pytest.raises(FitError, match=driver_id(AREA, "terraced")):
        engine.run_simulation(_home(property_type="terraced"), PRIORS, n_paths=2, fits=fits)


def test_real_growth_combines_with_fixed_cpi(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that the home follows the simulated CPI together with real growth."""
    seen: list[Inflation] = []
    original = Macro.inflation

    def recording(self: Macro, month: int) -> Inflation:
        seen.append(original(self, month))
        return seen[-1]

    monkeypatch.setattr(Macro, "inflation", recording)
    fits = filled({DRIVER: _fit(mean=0.04)})
    values = _home_values(monkeypatch, _home(purchase_price_gbp=100.0), 12, fits=fits)

    np.testing.assert_allclose(values[11], 104.0 * seen[11].cumulative)


def test_each_path_keeps_one_parameter_set() -> None:
    """Check that a path's parameters stay joint and start from the latest growth."""
    means = np.array([0.01, 0.02, 0.03, 0.04])
    fit = _fit(mean=means, start=0.05)
    fit = dataclasses.replace(fit, draws=dict(fit.draws) | {"persistence": means * 10})
    _, process = _process(fit, 200)
    mean, persistence = process.parameters["mean"], process.parameters["persistence"]

    np.testing.assert_allclose(persistence, mean * 10)
    assert set(mean) == set(means)
    first = mean + persistence * (0.05 - mean)
    yearly = _years(fit, 2, 200)
    np.testing.assert_allclose(yearly[0], first)
    np.testing.assert_allclose(yearly[1], mean + persistence * (first - mean))


def test_process_uses_its_own_named_streams() -> None:
    """Check the parameter and shock streams of a house price driver."""
    fit = _fit(mean=np.array([0.01, 0.02, 0.03]), scale=0.01)
    _, process = _process(fit)
    reference = DrawSource(7, 4)
    index = (reference.random(f"macro.{DRIVER}.parameters") * 3).astype(int)
    shock = reference.normal(f"macro.{DRIVER}.shock", 0.0, 1.0)

    np.testing.assert_array_equal(process.parameters["mean"], fit.draws["mean"][index])
    np.testing.assert_allclose(_years(fit, 1)[0], fit.draws["mean"][index] + 0.01 * shock)


def test_growth_is_floored() -> None:
    """Check that real growth never falls below the floor."""
    yearly = _years(_fit(mean=-3.0, persistence=0.5), 2)

    np.testing.assert_allclose(yearly, house_prices.MIN_GROWTH)


def test_spread_and_persistence_match_the_parameters() -> None:
    """Check that simulated yearly growth has the configured spread and persistence."""
    mean, persistence, scale = 0.02, 0.5, 0.06
    yearly = _years(_fit(mean=mean, persistence=persistence, scale=scale, start=mean), 12, 20_000)
    yearly = yearly[4:]

    stationary = scale / np.sqrt(1 - persistence**2)
    assert yearly.mean() == pytest.approx(mean, abs=0.002)
    assert yearly.std() == pytest.approx(stationary, rel=0.03)
    before, after = yearly[:-1] - mean, yearly[1:] - mean
    assert (before * after).sum() / (before * before).sum() == pytest.approx(persistence, abs=0.02)


def test_any_simulation_period(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that a run ending mid-year matches the start of a longer run."""
    fits = filled({DRIVER: _fit(mean=0.02, persistence=0.5, scale=0.06)})
    short = _home_values(monkeypatch, _home(), 17, fits=fits)
    long = _home_values(monkeypatch, _home(), 150, fits=fits)

    np.testing.assert_array_equal(short, long[:17])
    assert np.all(np.isfinite(long)) and np.all(long > 0)


def test_without_a_fit_the_fixed_dynamics_stay(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that a complete fit set grows the home, including with area settings."""
    fitted = _home_values(monkeypatch, SCENARIO, 40, fits=filled())
    configured = _home_values(monkeypatch, _home(), 40, fits=filled({DRIVER: _fit(mean=0.05)}))

    assert not np.array_equal(configured, fitted)
    assert np.all(fitted > 0)


def test_settings_load_and_round_trip() -> None:
    """Check that the area and property type load from a household mapping."""
    raw = yaml.safe_load(HOUSEHOLD_FILE.read_text(encoding="utf-8"))
    raw["mortgage"] |= {"area": AREA, "property_type": "semi_detached"}
    household = event_household_from_mapping(raw, SCHEMA)

    mortgage = household.household.mortgage
    assert (mortgage.area, mortgage.property_type) == (AREA, "semi_detached")
    assert event_household_from_mapping(event_household_to_mapping(household), SCHEMA) == household


@pytest.mark.parametrize(("key", "value"), [("area", "a.b"), ("property_type", "castle")])
def test_invalid_settings_are_rejected(key: str, value: str) -> None:
    """Check that unusable area and property type settings raise a clear error."""
    raw = yaml.safe_load(HOUSEHOLD_FILE.read_text(encoding="utf-8"))
    raw["mortgage"][key] = value

    with pytest.raises(ConfigError, match=f"mortgage.{key}"):
        event_household_from_mapping(raw, SCHEMA)


def test_registered_process_matches_the_fitting_code(tmp_path: Path) -> None:
    """Check that the engine registers and accepts what the house price fit saves."""
    assert HousePriceProcess in macro.FITTED_PROCESSES
    assert HousePriceProcess.drivers == (f"house_prices.{house_prices_model.UNITED_KINGDOM}.all",)
    assert PROPERTY_TYPES == tuple(house_prices_model.PROPERTY_TYPES)
    assert house_prices.MIN_GROWTH == house_prices_model.MIN_GROWTH
    assert house_prices.MODELS == (inflation_model.AR1_NORMAL, inflation_model.INDEPENDENT)

    driver = HousePriceProcess.drivers[0]
    fit = read_fit(write_fit(_fit(driver, 0.02, model=macro.YEARLY_INDEPENDENT), tmp_path / "f"))
    assert engine.run_simulation(SCENARIO, PRIORS, n_paths=4, months=13, fits=filled({driver: fit}))


@pytest.mark.parametrize(
    ("fit", "message"),
    [
        (_fit("house_prices.only"), "driver must be"),
        (_fit(driver_id(AREA, "castle")), "driver must be"),
        (_fit(model=macro.YEARLY_AR1_FAT), "model must be"),
        (dataclasses.replace(_fit(), initial_state={}), "initial_state.real_growth"),
        (_fit(start=-1.0), "initial_state.real_growth"),
        (_fit(persistence=1.0), "persistence"),
    ],
)
def test_invalid_fits_are_rejected(fit: SavedFit, message: str) -> None:
    """Check that unusable house price fits raise a clear error."""
    with pytest.raises(FitError, match=message):
        _process(fit)


def test_months_must_be_ordered() -> None:
    """Check that the process needs consecutive months."""
    _, process = _process(_fit())
    flat = np.zeros(4)
    with pytest.raises(ValueError, match="expects month 0"):
        process.step(1, Inflation(flat, flat, flat + 1.0))


def test_engine_does_not_import_pymc() -> None:
    """Check that importing the process and the engine loads no PyMC or ArviZ."""
    code = (
        "import sys\n"
        "import household_planner.house_prices\n"
        "import household_planner.engine\n"
        "assert not {'pymc', 'arviz', 'pytensor'} & set(sys.modules)\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
