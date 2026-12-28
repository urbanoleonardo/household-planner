"""Tests for the Models area on synthetic saved fits."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app import adapter, inputs
from app.fits import FITS_FOLDER, load_fits
from app.inputs.editor import open_event
from app.inputs.household import FORMS
from app.layout import Shell
from app.models import catalog, charts, links, page
from app.models.driver import Futures, FuturesRequest, InputLink, rate
from app.models.inflation import CPI_DRIVER, RPI_DRIVER, EngineFutures, read_inflation
from app.models.licences import SYNTHETIC, UNKNOWN, Licence, licence_of, read_licences
from app.models.saved import example_fits, shown_fits
from app.state import AppState
from household_planner import macro
from household_planner.calendar import Calendar, CalendarMonth, SimulationPeriod
from household_planner.config import ConfigSet, GrowthSetting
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


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """Return a config folder with an empty folder of saved fits."""
    (tmp_path / FITS_FOLDER).mkdir()
    return tmp_path


def _visit(
    config: ConfigSet, check: Callable[[User, Shell], Awaitable[None]], folder: Path
) -> None:
    shells: list[Shell] = []

    async def visit() -> None:
        state = AppState(config, "Baseline example", n_paths=200, config_folder=folder)
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check(user, shells[-1])

    asyncio.run(visit())


def test_users_of_inflation(config: ConfigSet) -> None:
    """Check which inputs follow CPI and RPI."""
    cpi = [user.label for user in links.users_of(config, "cpi")]
    assert "Living costs" in cpi and "Emergency fund target" in cpi
    assert any(label.endswith("Early childcare fee") for label in cpi)
    assert [user.path for user in links.users_of(config, "rpi")] == [
        ("estate_charge", "index_type")
    ]


def test_no_saved_fits_shows_fixed_values(config: ConfigSet, folder: Path) -> None:
    """Check the empty state and the Overview cards."""

    async def check(user: User, shell: Shell) -> None:
        user.find(marker="area:models").click()
        await user.should_see("No saved models yet", retries=100)
        for driver in catalog.drivers():
            user.find(marker=f"card:{driver.id}")
        await user.should_see("Uses fixed values")
        user.find(marker="card:cpi").click()
        await user.should_see("This driver uses fixed values.", retries=100)
        for section in SECTIONS:
            user.find(marker=f"section:{section}")
        user.find("View synthetic example").click()
        await user.should_see("These are synthetic example models", retries=100)
        await user.should_see("Long-run average")
        user.find("Back to saved models").click()
        await user.should_see("No saved models yet", retries=100)
        user.find(marker="area:inputs").click()
        assert shell.root.props["data-pane"] == "inputs"

    _visit(config, check, folder)


def test_inflation_tab(config: ConfigSet, folder: Path) -> None:
    """Check the fitted Overview and both inflation pages."""
    _save(folder)

    async def check(user: User, shell: Shell) -> None:
        user.find(marker="pane:models").click()
        await user.should_see("2 of 9 drivers are fitted to data.", retries=100)
        assert shell.models.period() == shell.state.period
        user.find(marker="tab:inflation").click()
        await user.should_see("Long-run average")
        await user.should_see("Pessimistic")
        await user.should_see("Based on 200 simulated futures.")
        await user.should_see("The planner's simulation uses this same inflation process")
        for section in SECTIONS:
            user.find(marker=f"section:{section}")
        user.find(marker="driver:rpi").click()
        await user.should_see("Gap above CPI before Feb 2030")
        await user.should_see("Limited evidence")

    _visit(config, check, folder)


def test_unreadable_fit_can_be_retried(config: ConfigSet, folder: Path) -> None:
    """Check the error state and Try again."""
    (folder / FITS_FOLDER / "cpi.json").write_text("{", encoding="utf-8")

    async def check(user: User, shell: Shell) -> None:
        shell.show("models")
        assert shell.models.state == "loading"
        await user.should_see("Could not read the saved models.", retries=100)
        _save(folder)
        user.find(marker="models-retry").click()
        await user.should_see("2 of 9 drivers are fitted to data.", retries=100)

    _visit(config, check, folder)


def test_how_this_is_modeled(config: ConfigSet, folder: Path) -> None:
    """Check the link from an input to its driver and back."""
    _save(folder)

    async def check(user: User, shell: Shell) -> None:
        shell.select(None)
        user.find(marker="model:spending.living_monthly_gbp").click()
        await user.should_see("Long-run average", retries=100)
        user.find("Back to Living costs").click()
        assert shell.root.props["data-pane"] == "inputs"
        assert shell.state.selected is None and shell.models.back is None

        child = next(e for e in config.household.shared_events if e.type == "child")
        open_event(shell, child.id)
        user.find(marker="model:config.childcare_early_monthly_gbp").click()
        await user.should_see(f"Back to {child.name}: Early childcare fee", retries=100)

    _visit(config, check, folder)


def test_estate_charge_link_follows_its_index(config: ConfigSet, folder: Path) -> None:
    """Check that the estate charge link follows the chosen index."""

    async def check(user: User, shell: Shell) -> None:
        shell.select(None)
        form = next(f for f in FORMS[shell] if f.key == "household")
        path = ("estate_charge", "index_type")
        link = next(iter(user.find(marker="model:estate_charge.index_type").elements))
        widget = list(form._controls[path].element)[1]
        widget.set_value("fixed_pct")
        assert not link.visible
        widget.set_value("cpi")
        assert link.visible
        user.find(marker="model:estate_charge.index_type").click()
        assert shell.models.chosen["inflation"] == "cpi"

    _visit(config, check, folder)


def test_links_follow_growth_settings(config: ConfigSet) -> None:
    """Check that growth settings decide which inputs follow CPI."""
    household = config.household.household
    spending = replace(
        household.spending,
        living_growth=GrowthSetting("fixed", 0.02),
        shock_growth=GrowthSetting("linked", 0.0),
    )
    changed = replace(
        config, household=replace(config.household, household=replace(household, spending=spending))
    )
    labels = [user.label for user in links.users_of(changed, "cpi")]
    assert "Living costs" not in labels and "One-off costs" in labels


def test_links_survive_a_redraw(config: ConfigSet, folder: Path) -> None:
    """Check that redrawn input sections keep their links."""

    async def check(user: User, shell: Shell) -> None:
        shell.select(None)
        inputs.redraw_around(shell, inputs._period)
        shell.refresh_banner()
        assert len(user.find(marker="model:spending.living_monthly_gbp").elements) == 1

    _visit(config, check, folder)


def test_unsupported_fit_has_a_page(config: ConfigSet, folder: Path) -> None:
    """Check that a fit the engine does not run yet appears in the Models area."""
    other = replace(_fits()[CPI], driver="custom_driver", model="other")
    write_fit(other, folder / FITS_FOLDER / "custom.json")

    async def check(user: User, shell: Shell) -> None:
        shell.show("models")
        await user.should_see("Saved fit that the simulation cannot use", retries=100)
        user.find(marker="card:custom_driver").click()
        await user.should_see(catalog.NOT_RUN, retries=100)
        await user.should_see("Other saved fits")

    _visit(config, check, folder)


def test_older_load_is_ignored(config: ConfigSet, folder: Path) -> None:
    """Check that a finished load does not replace a newer one."""
    _save(folder)

    async def check(user: User, shell: Shell) -> None:
        shell.show("models")
        await user.should_see("2 of 9 drivers are fitted to data.", retries=100)
        area = shell.models
        pages = area.pages
        await area._load(FuturesRequest({}, PERIOD, 5, 1), shell.state.fits)
        assert area.pages is pages

    _visit(config, check, folder)


def test_growth_setting_shows_one_link(config: ConfigSet, folder: Path) -> None:
    """Check that a growth setting that is on opens the driver page with its own link."""
    household = config.household.household
    spending = replace(household.spending, living_growth=GrowthSetting("linked", 0.0))
    changed = replace(
        config, household=replace(config.household, household=replace(household, spending=spending))
    )

    async def check(user: User, shell: Shell) -> None:
        shell.select(None)
        await user.should_not_see(marker="model:spending.living_monthly_gbp")
        user.find(marker="modeled:spending.living_growth").click()
        assert shell.root.props["data-pane"] == "models"
        assert shell.models.tab == "inflation" and shell.models.chosen["inflation"] == "cpi"

    _visit(changed, check, folder)


def test_overview_shows_each_engine_driver_once() -> None:
    """Check that the engine's other saved fits mark their Overview drivers as fitted."""
    base = _fits()[CPI]
    names = [
        name
        for process in macro.FITTED_PROCESSES
        if process not in (macro.InflationProcess, macro.CorrelationProcess)
        for name in process.drivers
    ]
    fits = {name: replace(base, driver=name) for name in names}
    fits["house_prices.E92000001.flat"] = replace(base, driver="house_prices.E92000001.flat")
    tabs = catalog.tabs(fits)
    ids = [driver.id for driver in catalog.drivers(tabs)]
    assert ids == [driver.id for driver in catalog.drivers()]
    pages = catalog.read_pages(FuturesRequest(fits, PERIOD, 5, 1), EngineFutures())
    assert set(pages) == {driver.id for driver in catalog.PLANNED}
    assert all(page.note == "" for page in pages.values())
