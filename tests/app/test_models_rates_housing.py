"""Tests for the Rates and housing tab on synthetic saved fits."""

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

from app import adapter
from app.fits import FITS_FOLDER
from app.inputs.editor import open_event
from app.layout import Shell
from app.models import catalog, charts, links, page
from app.models.driver import Futures, FuturesRequest, rate
from app.models.inflation import EXAMPLE_NOTE, EngineFutures
from app.models.licences import SYNTHETIC, licence_of
from app.models.rates_housing import (
    BANK_RATE_DRIVER,
    HOUSING_DRIVER,
    MORTGAGE_DRIVER,
    NOTE,
    RATES_HOUSING,
    REFERENCE,
    SAVINGS_DRIVER,
    RatesFutures,
    Stored,
    read_rates_housing,
)
from app.models.saved import example_fits
from app.state import AppState
from household_planner.calendar import Calendar, CalendarMonth, SimulationPeriod
from household_planner.config import ConfigSet
from household_planner.draws import DrawSource
from household_planner.fits import DataSource, FitError, SavedFit, write_fit
from household_planner.house_prices import HousePriceProcess
from household_planner.house_prices_model import HouseSeries
from household_planner.inflation_model import Series
from household_planner.interest_rates_model import RateSeries
from household_planner.macro import InflationProcess, Macro
from household_planner.rates import BANK_RATE, LTV_PREMIUM, MORTGAGE_SPREAD, SAVINGS_SPREAD

PERIOD = SimulationPeriod(CalendarMonth(2030, 1), 120)
HOME = HousePriceProcess.drivers[0]
IDS = ("policy", "mortgage", "savings", "housing")
RELEASE = date(2030, 1, 15)
EMPTY = Stored({}, {}, {})


@pytest.fixture(scope="module")
def config() -> ConfigSet:
    """Return the synthetic example inputs."""
    return adapter.load_inputs()


def _source(name: str) -> DataSource:
    return DataSource(name, CalendarMonth(2025, 12), CalendarMonth(2029, 12), RELEASE, "v1", 5)


def _fits() -> dict[str, SavedFit]:
    fits = example_fits(PERIOD.start)
    fits.pop("driver_correlations", None)
    for name in (BANK_RATE, MORTGAGE_SPREAD, LTV_PREMIUM, SAVINGS_SPREAD, HOME):
        fits[name] = replace(fits[name], data=(_source(name), _source("prices")))
    return fits


def _stored() -> Stored:
    months = tuple(f"{2024 + i // 12}-{i % 12 + 1:02d}" for i in range(72))
    rates = {
        name: RateSeries(months, np.full(72, value), name, RELEASE, "v1")
        for name, value in ((BANK_RATE, 0.03), (MORTGAGE_SPREAD, 0.045), (SAVINGS_SPREAD, 0.02))
    }
    prices = Series(months, 100.0 * 1.02 ** (np.arange(72) / 12), "prices", RELEASE, "v1")
    years = tuple(f"{year}-12" for year in range(2024, 2030))
    house = HouseSeries(
        "K02000001", "all", years, 100.0 * 1.05 ** np.arange(6), HOME, RELEASE, "v1"
    )
    return Stored(rates, {"home": house}, {"prices": prices})


def _with_home(config: ConfigSet, area: str, kind: str) -> ConfigSet:
    household = config.household.household
    home = replace(household.mortgage, area=area, property_type=kind)
    return replace(
        config, household=replace(config.household, household=replace(household, mortgage=home))
    )


def test_tab_and_overview_drivers(config: ConfigSet) -> None:
    """Check that the tab holds the four drivers and the Overview lists each once."""
    assert RATES_HOUSING in catalog.TABS and RATES_HOUSING.label == "Rates and housing"
    assert tuple(driver.id for driver in RATES_HOUSING.drivers) == IDS
    listed = [driver.id for driver in catalog.drivers()]
    assert all(listed.count(driver) == 1 for driver in IDS)
    for driver in RATES_HOUSING.drivers:
        assert driver.fixed(config) is not None
    assert charts.ends(BANK_RATE_DRIVER) == charts.ends(MORTGAGE_DRIVER) == (4, 0)
    assert charts.ends(SAVINGS_DRIVER) == charts.ends(HOUSING_DRIVER) == (0, 4)


def test_fixed_figures_state_their_basis(config: ConfigSet) -> None:
    """Check that fixed mortgage and house price figures say what they measure."""
    mortgage = page.fixed_text(MORTGAGE_DRIVER.fixed(config), MORTGAGE_DRIVER.basis)
    housing = page.fixed_text(HOUSING_DRIVER.fixed(config), HOUSING_DRIVER.basis)
    assert f"at {REFERENCE}, from" in mortgage
    assert housing.endswith("growth after inflation.")
    assert page.fixed_text(BANK_RATE_DRIVER.fixed(config)).endswith("%.")


def test_pages_read_saved_fits(config: ConfigSet) -> None:
    """Check the contents built from saved fits and stored history."""
    request = FuturesRequest(_fits(), PERIOD, 50, 1, config)
    pages = read_rates_housing(request, EngineFutures(), _stored())

    assert tuple(pages) == IDS
    expected = {"policy": 0.03, "mortgage": 0.045, "savings": 0.02, "housing": 1.05 / 1.02 - 1}
    for name, value in expected.items():
        history, futures = pages[name].history, pages[name].futures
        assert history is not None and history.years == (2025, 2026, 2027, 2028, 2029)
        np.testing.assert_allclose(history.observed, value)
        assert futures is not None and futures.note.endswith(NOTE)
    response = next(p for p in pages["policy"].parameters if p.label.startswith("Response"))
    assert response.values.typical < 0.01
    mortgage = pages["mortgage"]
    assert mortgage.evidence == "limited"
    assert mortgage.checks[-1].name.startswith("Loan-to-value premium")
    assert any("95.00% loan-to-value" in p.label for p in mortgage.parameters)
    assert REFERENCE in MORTGAGE_DRIVER.subject and REFERENCE in MORTGAGE_DRIVER.plain
    assert mortgage.futures is not None and REFERENCE in mortgage.futures.note


def test_futures_match_the_engine(config: ConfigSet) -> None:
    """Check that futures cover the period and equal the engine's processes."""
    fits = _fits()
    period = SimulationPeriod(CalendarMonth(2029, 6), 30)
    request = FuturesRequest(fits, period, 40, 3, config)
    source = RatesFutures()

    draws = DrawSource(3, 40)
    macro = Macro(config.market, draws, 40, fits, Calendar(period.start))
    housing = macro.processes[HousePriceProcess.name]
    expected: dict[str, list[np.ndarray]] = {name: [] for name in IDS}
    for month in range(period.months):
        draws.set_month(month)
        housing.step(month, macro.inflation(month))
        if month % 12 == 0:
            assert macro.interest_rates is not None
            expected["policy"].append(macro.interest_rates.bank_rate)
            expected["mortgage"].append(macro.interest_rates.reference_mortgage_rate)
            expected["savings"].append(macro.interest_rates.savings_rate)
            expected["housing"].append(housing.real)
    for name in IDS:
        futures = source(name, request)
        assert futures is not None
        assert futures.months == tuple(CalendarMonth(2029 + i, 6) for i in range(3))
        np.testing.assert_allclose(futures.bands[2], np.median(expected[name], axis=1))


def test_missing_and_partial_fits(config: ConfigSet) -> None:
    """Check drivers without fits, rates without inflation fits, and incomplete fits."""
    fits = _fits()
    request = FuturesRequest({}, PERIOD, 20, 1, config)
    assert read_rates_housing(request, EngineFutures(), EMPTY) == {}

    rates = {n: f for n, f in fits.items() if n not in (*InflationProcess.drivers, HOME)}
    pages = read_rates_housing(replace(request, fits=rates), EngineFutures(), EMPTY)
    assert set(pages) == {"policy", "mortgage", "savings"}
    assert pages["policy"].history is None and pages["policy"].futures is not None

    alone = read_rates_housing(replace(request, fits={HOME: fits[HOME]}), EngineFutures(), EMPTY)
    assert set(alone) == {"housing"}
    with pytest.raises(FitError, match="also needs"):
        read_rates_housing(replace(request, fits={BANK_RATE: fits[BANK_RATE]}), EngineFutures())


def test_house_prices_follow_the_home(config: ConfigSet) -> None:
    """Check that the home's area and property type choose the house price fit."""
    local = "house_prices.E92000001.flat"
    fits = _fits() | {local: replace(_fits()[HOME], driver=local, evidence_strength="limited")}
    request = FuturesRequest(fits, PERIOD, 20, 1, _with_home(config, "E92000001", "flat"))
    pages = catalog.read_pages(request, EngineFutures())
    assert local not in pages and pages["housing"].evidence == "limited"
    futures = pages["housing"].futures
    assert futures is not None and "England, flats" in futures.note
    assert catalog.tabs(fits) == catalog.TABS

    missing = replace(request, config=_with_home(config, "W92000004", "all"))
    with pytest.raises(FitError, match="house_prices.W92000004.all"):
        read_rates_housing(missing, EngineFutures(), EMPTY)
    example = replace(missing, fits=example_fits(PERIOD.start))
    shown = read_rates_housing(example, EngineFutures(EXAMPLE_NOTE), EMPTY)["housing"].futures
    assert shown is not None and shown.note.endswith(EXAMPLE_NOTE)


def test_example_fits_and_replaced_source(config: ConfigSet) -> None:
    """Check the synthetic examples and that pages use a given futures source."""
    fits = example_fits(PERIOD.start)
    calls: list[str] = []

    def source(driver: str, request: FuturesRequest) -> Futures | None:
        calls.append(driver)
        return None

    pages = read_rates_housing(FuturesRequest(fits, PERIOD, 10, 1, config), source, EMPTY)
    assert tuple(calls) == IDS
    for fitted in pages.values():
        assert fitted.history is not None and fitted.futures is None
        assert all(licence_of(item).attribution == SYNTHETIC for item in fitted.data)


def test_used_by(config: ConfigSet) -> None:
    """Check which inputs follow each driver."""
    labels = {name: [user.label for user in links.users_of(config, name)] for name in IDS}
    assert labels["housing"] == ["Home value (Purchase price)"]
    assert labels["mortgage"] and all(
        x.endswith("Remortgage rate (Refinance every)") for x in labels["mortgage"]
    )
    assert labels["savings"] and all(x.endswith("remortgage paydown") for x in labels["savings"])
    assert len(labels["policy"]) == len(labels["mortgage"]) + len(labels["savings"])
    assert all("(through " in label for label in labels["policy"])


def _visit(
    config: ConfigSet, folder: Path, check: Callable[[User, Shell], Awaitable[None]]
) -> None:
    shells: list[Shell] = []

    async def visit() -> None:
        state = AppState(config, "Baseline example", n_paths=100, config_folder=folder)
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check(user, shells[-1])

    asyncio.run(visit())


def test_rates_tab_in_the_app(config: ConfigSet, tmp_path: Path) -> None:
    """Check the fitted tab, a driver without a fit, and the input link."""
    for name, fit in _fits().items():
        if name != HOME:
            write_fit(fit, tmp_path / FITS_FOLDER / f"{name}.json")

    async def check(user: User, shell: Shell) -> None:
        shell.show("models")
        await user.should_see("9 of 10 drivers are fitted to data.", retries=100)
        with user.scope(marker="card:mortgage"):
            await user.should_see(f"at {REFERENCE}")
        with user.scope(marker="card:housing"):
            await user.should_see("growth after inflation")
        user.find(marker="tab:rates").click()
        await user.should_see("Long-run average when CPI is 2.00%")
        await user.should_see("Pessimistic is the 90th percentile")
        user.find(marker="driver:mortgage").click()
        await user.should_see(f"The mortgage rate at {REFERENCE} is typically")
        user.find(marker="driver:housing").click()
        await user.should_see("This driver uses fixed values.")
        fixed = HOUSING_DRIVER.fixed(config)
        assert fixed is not None
        await user.should_see(f"fixed assumption of {rate(fixed.typical)} growth after inflation.")
        user.find("Edit in Inputs").click()
        assert shell.root.props["data-pane"] == "inputs"
        user.find(marker="model:mortgage.purchase_price_gbp").click()
        await user.should_see("Back to Home value", retries=100)

        home = next(e for e in config.household.shared_events if e.type == "housing")
        shell.show("inputs")
        shell.select(None)
        open_event(shell, home.id)
        user.find(marker="model:config.remortgage.interval_months").click()
        assert shell.models.chosen["rates"] == "mortgage"

        before = shell.models._request
        shell.state.config = _with_home(config, "E92000001", "all")
        shell.models.refresh()
        assert shell.models._request is not before

    _visit(config, tmp_path, check)
