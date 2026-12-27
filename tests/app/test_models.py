"""Tests for the Models area on synthetic saved fits."""

from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("nicegui")

from app import adapter
from app.models import catalog
from app.models.driver import Futures, FuturesRequest, rate
from app.models.inflation import EngineFutures, read_inflation
from household_planner.calendar import CalendarMonth, SimulationPeriod
from household_planner.config import ConfigSet
from household_planner.fits import DataSource, FitError, SavedFit, write_fit
from household_planner.inflation_model import Series
from household_planner.macro import CPI
from household_planner.macro import RPI_GAP_POST_REFORM as POST
from household_planner.macro import RPI_GAP_PRE_REFORM as PRE

PERIOD = SimulationPeriod(CalendarMonth(2028, 1), 120)


@pytest.fixture(scope="module")
def config() -> ConfigSet:
    """Return the synthetic example inputs."""
    return adapter.load_inputs()


def _series(name: str, growth: float) -> Series:
    index = 100.0 * (1.0 + growth) ** (np.arange(72) / 12)
    months = tuple(f"{2024 + i // 12}-{i % 12 + 1:02d}" for i in range(72))
    return Series(months, index, name, date(2030, 1, 15), "synthetic-1")


def _source(name: str) -> DataSource:
    return DataSource(
        name, CalendarMonth(2025, 12), CalendarMonth(2029, 12), date(2030, 1, 15), "synthetic-1", 5
    )


def _fits() -> dict[str, SavedFit]:
    fits = adapter.load_fits(adapter.EXAMPLE_FITS)
    cpi = replace(fits[CPI], data=(_source("A"),))
    pre = replace(fits[PRE], data=(_source("B"), _source("A")), evidence_strength="limited")
    post = replace(fits[POST], data=(_source("C"), _source("A")))
    return {CPI: cpi, PRE: pre, POST: post}


def _save(folder: Path) -> None:
    for name, fit in _fits().items():
        write_fit(fit, folder / f"{name}.json")


def test_load_fits(tmp_path: Path) -> None:
    """Check reading a folder of saved fits."""
    assert adapter.load_fits(tmp_path / "missing") == {}
    _save(tmp_path)
    assert set(adapter.load_fits(tmp_path)) == {CPI, PRE, POST}
    write_fit(_fits()[CPI], tmp_path / "copy.json")
    with pytest.raises(FitError, match="second saved fit"):
        adapter.load_fits(tmp_path)


def test_inflation_pages_read_saved_fits() -> None:
    """Check the CPI and RPI contents built from saved fits and stored history."""
    series = {"A": _series("A", 0.02), "B": _series("B", 0.03)}
    pages = read_inflation(FuturesRequest(_fits(), PERIOD, 100, 1), EngineFutures(), series)

    cpi, rpi = pages["cpi"], pages["rpi"]
    assert cpi.status == "warn"
    assert cpi.history is not None and cpi.history.years == (2025, 2026, 2027, 2028, 2029)
    np.testing.assert_allclose(cpi.history.observed, 0.02)
    assert rpi.evidence == "limited"
    assert [source.source for source in rpi.data] == ["B", "A", "C"]
    assert rpi.history is not None
    np.testing.assert_allclose(rpi.history.observed, 0.03)
    assert rpi.checks[0].name.startswith("Before reform")
    assert [p.label for p in rpi.parameters if "Carry-over" in p.label] == [
        "Carry-over from last year after the reform"
    ]


def test_missing_or_incomplete_fits() -> None:
    """Check that no fits leave drivers unfitted and incomplete ones fail."""
    fits = _fits()
    request = FuturesRequest({}, PERIOD, 10, 1)
    assert read_inflation(request, EngineFutures(), {}) == {}
    with pytest.raises(FitError, match="also needs"):
        read_inflation(replace(request, fits={CPI: fits[CPI]}), EngineFutures(), {})
    broken = fits | {CPI: replace(fits[CPI], initial_state={})}
    with pytest.raises(FitError, match="initial_state"):
        read_inflation(replace(request, fits=broken), EngineFutures(), {})
    assert read_inflation(replace(request, fits=fits), EngineFutures(), {})["cpi"].history is None


def test_example_fits_run_in_the_engine() -> None:
    """Check that the synthetic example fits fill both inflation pages."""
    fits = adapter.load_fits(adapter.EXAMPLE_FITS)
    pages = read_inflation(FuturesRequest(fits, PERIOD, 20, 1), EngineFutures(), {})
    for page in pages.values():
        assert page.history is not None and page.futures is not None


def test_futures_cover_the_period() -> None:
    """Check that futures span the simulation period."""
    request = FuturesRequest(_fits(), SimulationPeriod(CalendarMonth(2029, 6), 30), 50, 3)
    source = EngineFutures()
    futures = source("rpi", request)

    assert futures is not None
    assert futures.months == (
        CalendarMonth(2029, 6),
        CalendarMonth(2030, 6),
        CalendarMonth(2031, 6),
    )
    assert futures.bands.shape == (5, 3)
    again = EngineFutures()("rpi", request)
    assert again is not None
    np.testing.assert_array_equal(futures.bands, again.bands)
    assert source("equity", request) is None


def test_futures_source_can_be_replaced() -> None:
    """Check that the pages take their futures from the given source."""
    calls: list[str] = []

    def source(driver: str, request: FuturesRequest) -> Futures | None:
        calls.append(driver)
        return None

    pages = read_inflation(FuturesRequest(_fits(), PERIOD, 10, 1), source, {})
    assert calls == ["cpi", "rpi"] and pages["cpi"].futures is None


def test_catalog(config: ConfigSet) -> None:
    """Check the drivers on the Overview and their fixed assumptions."""
    drivers = catalog.drivers()
    assert len(drivers) == 9
    assert catalog.tab_of("rpi") is catalog.TABS[0] and catalog.tab_of("equity") is None
    fixed = {driver.id: driver.fixed(config) for driver in drivers}
    assert fixed["cpi"] is not None and fixed["rpi"] is not None
    assert fixed["rpi"].typical > fixed["cpi"].typical
    assert rate(-0.00001) == "0.00%"
