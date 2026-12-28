"""Tests for the Models area on synthetic saved fits."""

import asyncio
from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user_simulation import user_simulation

from app import adapter
from app.fits import FITS_FOLDER, load_fits
from app.models import catalog, charts, page
from app.models.driver import Futures, FuturesRequest, InputLink, rate
from app.models.inflation import CPI_DRIVER, RPI_DRIVER, EngineFutures, read_inflation
from app.models.licences import SYNTHETIC, UNKNOWN, Licence, licence_of, read_licences
from app.models.saved import example_fits, shown_fits
from household_planner import macro
from household_planner.calendar import Calendar, CalendarMonth, SimulationPeriod
from household_planner.config import ConfigSet
from household_planner.fits import DataSource, FitError, SavedFit, write_fit
from household_planner.inflation_model import Series
from household_planner.macro import CPI
from household_planner.macro import RPI_GAP_POST_REFORM as POST
from household_planner.macro import RPI_GAP_PRE_REFORM as PRE

PERIOD = SimulationPeriod(CalendarMonth(2028, 1), 120)
SECTIONS = (
    "In plain words",
    "Data",
    "History and fit",
    "Simulated futures",
    "Fitted parameters",
    "Checks",
    "Used by",
)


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
    fits = example_fits(PERIOD.start)
    cpi = replace(fits[CPI], data=(_source("A"),))
    pre = replace(fits[PRE], data=(_source("B"), _source("A")), evidence_strength="limited")
    post = replace(fits[POST], data=(_source("C"), _source("A")))
    return {CPI: cpi, PRE: pre, POST: post}


def _save(folder: Path) -> None:
    for name, fit in _fits().items():
        write_fit(fit, folder / FITS_FOLDER / f"{name}.json")


def test_shown_fits_include_unsupported_drivers(tmp_path: Path) -> None:
    """Check that the Models area shows fits the engine does not run yet."""
    calendar = Calendar(PERIOD.start)
    assert shown_fits(load_fits(tmp_path, calendar)) == {}
    _save(tmp_path)
    other = replace(_fits()[CPI], driver="equity", model="other")
    write_fit(other, tmp_path / FITS_FOLDER / "equity.json")
    fits = shown_fits(load_fits(tmp_path, calendar))
    assert set(fits) == {CPI, PRE, POST, "equity"}

    tabs = catalog.tabs(fits)
    assert catalog.tab_of("equity", tabs) is tabs[-1]
    assert [d.id for d in catalog.drivers(tabs)].count("equity") == 1
    pages = catalog.read_pages(FuturesRequest(fits, PERIOD, 10, 1), EngineFutures())
    assert pages["equity"].note == catalog.NOT_RUN and pages["equity"].futures is None

    (tmp_path / FITS_FOLDER / "broken.json").write_text("{", encoding="utf-8")
    with pytest.raises(FitError, match="broken.json"):
        shown_fits(load_fits(tmp_path, calendar))


def test_prefixed_driver_counts_as_supported(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that a driver matched by a process's prefix is not marked as unsupported."""

    class Family:
        drivers: tuple[str, ...] = ()
        driver_prefix = "index."

    monkeypatch.setattr(macro, "FITTED_PROCESSES", (*macro.FITTED_PROCESSES, Family))
    fit = replace(_fits()[CPI], driver="index.world")
    pages = catalog.read_pages(FuturesRequest({fit.driver: fit}, PERIOD, 5, 1), EngineFutures())
    assert pages["index.world"].note == ""


def test_licences(tmp_path: Path) -> None:
    """Check that each stored source's licence attribution is found."""
    (tmp_path / "set").mkdir()
    (tmp_path / "set" / "metadata.yaml").write_text(
        "series:\n  X1:\n    source: {publisher: Example}\n"
        "    licence: {copyright: '© Example.', attribution: Open licence., url: 'https://e.org'}\n"
        "datasets:\n  D:\n    source: {publisher: Other}\n    version: d-1\n    licence: {name: Open}\n"
        "local:\n  L: {source: Local series, licence: Restricted.}\n",
        encoding="utf-8",
    )
    found = read_licences(tmp_path)
    assert found["Example X1"] == Licence("© Example. Open licence.", "https://e.org")
    assert found["d-1"] == Licence("Open") and found["Local series"] == Licence("Restricted.")
    assert licence_of(_source("A")).attribution == UNKNOWN
    example = example_fits(PERIOD.start)[CPI].data[0]
    assert licence_of(example).attribution == SYNTHETIC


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
    fits = example_fits(PERIOD.start)
    pages = read_inflation(FuturesRequest(fits, PERIOD, 20, 1), EngineFutures(), {})
    for fitted in pages.values():
        assert fitted.history is not None and fitted.futures is not None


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


def test_charts_have_units_and_mark_the_reform() -> None:
    """Check chart labels, the reform marker, and a one-year period."""
    futures = EngineFutures()("rpi", FuturesRequest(_fits(), PERIOD, 50, 1))
    assert futures is not None
    axes = charts.futures_chart(RPI_DRIVER, futures, 5.0).axes[0]
    assert axes.get_xlabel() == "Calendar year"
    assert "% per year" in axes.get_ylabel()
    assert any(line.get_gid() == "marker" for line in axes.lines)
    assert charts.ends(CPI_DRIVER) == (4, 0)

    short = EngineFutures()("cpi", FuturesRequest(_fits(), SimulationPeriod(PERIOD.start, 6), 5, 1))
    assert short is not None
    charts.futures_chart(CPI_DRIVER, short, 3.4)


@pytest.mark.parametrize("months", [1, 12, 13, 24, 120, 600])
def test_futures_axis_shows_whole_years(months: int) -> None:
    """Check that the fan chart labels whole calendar years for any period."""
    period = SimulationPeriod(CalendarMonth(2030, 6), months)
    futures = EngineFutures()("rpi", FuturesRequest(_fits(), period, 5, 1))
    assert futures is not None
    for width in (3.4, 9.0):
        axes = charts.futures_chart(RPI_DRIVER, futures, width, period).axes[0]
        labels = [tick.get_text() for tick in axes.get_xticklabels()]
        years = {str(month.year) for month in futures.months}
        assert labels and set(labels) <= years
        assert axes.yaxis.get_major_formatter()(2.0, 0) == "2.00%"


def test_reform_marker_stays_inside_the_period() -> None:
    """Check that a period ending before the reform does not mark it."""
    period = SimulationPeriod(CalendarMonth(2030, 1), 1)
    futures = EngineFutures()("rpi", FuturesRequest(_fits(), period, 5, 1))
    assert futures is not None
    axes = charts.futures_chart(RPI_DRIVER, futures, 5.0, period).axes[0]
    assert not any(line.get_gid() == "marker" for line in axes.lines)


def test_driver_page_sections() -> None:
    """Check that a driver page draws its seven sections."""
    fits = example_fits(PERIOD.start)
    fitted = read_inflation(FuturesRequest(fits, PERIOD, 20, 1), EngineFutures(), {})["cpi"]
    fitted = replace(fitted, note=catalog.NOT_RUN)
    user_link = InputLink("Living costs", "cpi", None, None, "household", ("spending",))
    opened: list[InputLink] = []

    async def visit() -> None:
        def root() -> None:
            page.render(CPI_DRIVER, fitted, None, PERIOD, [user_link], opened.append)

        async with user_simulation(root) as user:
            await user.open("/")
            for section in SECTIONS:
                user.find(marker=f"section:{section}")
            await user.should_see("Pessimistic")
            await user.should_see(catalog.NOT_RUN)
            await user.should_see(SYNTHETIC)
            user.find("Edit in Inputs").click()
            assert opened == [user_link]

    asyncio.run(visit())
