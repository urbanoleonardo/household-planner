"""Tests for the Investments tab on synthetic saved fits."""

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
from app.fits import FITS_FOLDER, load_fits
from app.inputs.household import FORMS
from app.layout import Shell
from app.models import catalog, charts, links, page
from app.models.driver import Futures, FuturesRequest
from app.models.inflation import EXAMPLE_NOTE, EngineFutures
from app.models.investments import (
    DRIVERS,
    INVESTMENTS,
    NOTE,
    InvestmentFutures,
    investment_users,
    read_investments,
)
from app.models.licences import SYNTHETIC, licence_of
from app.models.saved import example_fits
from app.state import AppState
from household_planner import correlations
from household_planner.calendar import Calendar, CalendarMonth, SimulationPeriod
from household_planner.config import BOND_INDEX, ConfigSet, Holding
from household_planner.draws import DrawSource
from household_planner.fits import DataSource, FitError, SavedFit, ValidationResult, write_fit
from household_planner.investment_model import Series
from household_planner.investments import (
    BOND_WALK,
    EQUITY_CORRELATION,
    EQUITY_FAT,
    USD_GBP,
    InvestmentProcess,
)
from household_planner.macro import Macro

PERIOD = SimulationPeriod(CalendarMonth(2030, 1), 120)
US, WORLD = "equity_us_large_cap", "equity_developed"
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


@pytest.fixture(scope="module")
def fits() -> dict[str, SavedFit]:
    """Return the synthetic example investment fits."""
    found = example_fits(PERIOD.start)
    return {name: found[name] for name in InvestmentProcess.drivers}


def _with(fit: SavedFit, **draws: np.ndarray) -> SavedFit:
    return replace(fit, draws=dict(fit.draws) | draws)


def test_pages_read_saved_fits(fits: dict[str, SavedFit]) -> None:
    """Check that every investment page has its contents from the saved fits."""
    pages = read_investments(FuturesRequest(fits, PERIOD, 50, 1), EngineFutures())
    assert set(pages) == {WORLD, US, BOND_INDEX, USD_GBP}
    for fitted in pages.values():
        assert fitted.history is not None and fitted.futures is not None
        assert fitted.history.years == tuple(range(2010, 2030))
        assert fitted.checks and fitted.parameters and fitted.observations == "monthly readings"
        assert fitted.futures.note.startswith(NOTE)
        assert all(licence_of(source).attribution == SYNTHETIC for source in fitted.data)
    labels = [p.label for p in pages[WORLD].parameters]
    assert "Correlation with US large-cap equity (-1 to 1)" in labels
    assert "Correlation between equity indices" in [c.name for c in pages[US].checks]
    assert "£0.78 per US dollar" in pages[USD_GBP].futures.note


def test_futures_match_the_engine_process(fits: dict[str, SavedFit]) -> None:
    """Check that the futures are the yearly returns of the engine's investment process."""
    period = SimulationPeriod(CalendarMonth(2029, 6), 18)
    request = FuturesRequest(fits, period, 40, 5)
    futures = InvestmentFutures()(US, request)
    assert futures is not None
    assert futures.months == (CalendarMonth(2029, 6), CalendarMonth(2029, 12))
    assert "final 12 months" in futures.note and futures.span == 12

    draws = DrawSource(5, 40)
    process = InvestmentProcess(fits, draws, Calendar(period.start))
    logs = []
    for month in range(18):
        draws.set_month(month)
        logs.append(np.log1p(process.step(month).returns[US]))
    logs = np.array(logs)
    first = np.expm1(logs[:12].sum(axis=0))
    rest = np.expm1(logs[6:].sum(axis=0))
    np.testing.assert_allclose(futures.bands[2], [np.median(first), np.median(rest)])
    overall = np.expm1(logs.sum(axis=0) * 12 / 18)
    assert futures.overall.typical == pytest.approx(np.median(overall))
    assert InvestmentFutures()("cpi", request) is None


def test_short_period_keeps_its_own_return(fits: dict[str, SavedFit]) -> None:
    """Check that a period shorter than a year shows and names its own return."""
    period = SimulationPeriod(PERIOD.start, 6)
    futures = InvestmentFutures()(WORLD, FuturesRequest(fits, period, 20, 2))
    assert futures is not None and futures.span == 6
    assert futures.overall.typical == pytest.approx(futures.bands[2, 0])
    driver = DRIVERS[0]
    assert page.fitted_basis(driver, 6) == "over 6 months in US dollars before fees"
    fitted = read_investments(FuturesRequest(fits, period, 20, 2), EngineFutures())[WORLD]

    async def visit() -> None:
        async with user_simulation(
            lambda: page.render(driver, fitted, None, period, [], lambda link: None)
        ) as user:
            await user.open("/")
            await user.should_see("in the 6 months starting Jan 2030")
            await user.should_see("Values for the 6 months starting Jan 2030.")

    asyncio.run(visit())


def test_futures_follow_correlated_drivers(config: ConfigSet) -> None:
    """Check that futures use the engine's correlated shocks and linked bond yield."""
    fits = example_fits(PERIOD.start)
    size = len(correlations.DRIVERS)
    values = {"mean": 0.04, "persistence": 0.8, "shock_scale": 0.01, "pass_through": 0.5}
    link = replace(
        fits[EQUITY_CORRELATION],
        driver=correlations.DRIVER,
        model=correlations.MODEL,
        draws={"correlation": np.eye(size)[None]}
        | {f"yield_{name}": np.array([value]) for name, value in values.items()},
    )
    fits[correlations.DRIVER] = link
    period = SimulationPeriod(PERIOD.start, 12)
    request = FuturesRequest(fits, period, 20, 4)
    pages = read_investments(request, EngineFutures())
    futures = pages[BOND_INDEX].futures
    assert futures is not None and "follows Bank Rate" in futures.note
    assert pages[BOND_INDEX].parameters[0].label.startswith("Long-run gilt yield when Bank Rate")

    draws = DrawSource(4, 20)
    macro = Macro(config.market, draws, 20, fits, Calendar(period.start))
    assert macro.investments is not None
    total = np.zeros(20)
    for month in range(12):
        draws.set_month(month)
        macro.inflation(month)
        total += np.log1p(macro.investments.current().returns[BOND_INDEX])
    assert futures.bands[2, 0] == pytest.approx(np.median(np.expm1(total)))


def test_futures_sources(fits: dict[str, SavedFit]) -> None:
    """Check the example note and that a replacement source is used as given."""
    request = FuturesRequest(fits, SimulationPeriod(PERIOD.start, 12), 10, 1)
    example = read_investments(request, EngineFutures(EXAMPLE_NOTE))[WORLD].futures
    assert example is not None and example.note == EXAMPLE_NOTE
    calls: list[str] = []

    def source(driver: str, request: FuturesRequest) -> Futures | None:
        calls.append(driver)
        return None

    pages = read_investments(request, source)
    assert calls == [driver.id for driver in DRIVERS] and pages[US].futures is None


def test_missing_or_incomplete_fits(fits: dict[str, SavedFit]) -> None:
    """Check that no fits leave the drivers unfitted and incomplete ones fail."""
    request = FuturesRequest({}, PERIOD, 10, 1)
    assert read_investments(request, EngineFutures()) == {}
    with pytest.raises(FitError, match="also needs"):
        read_investments(replace(request, fits={US: fits[US]}), EngineFutures())


def test_other_models_and_correlation_order(fits: dict[str, SavedFit]) -> None:
    """Check fat-tailed and random-walk fits and a reordered correlation matrix."""
    correlation = fits[EQUITY_CORRELATION]
    check = ValidationResult(
        "Correlation with developed",
        "pass",
        "us_large_cap and developed: simulated 0.85.",
        None,
        None,
    )
    us = replace(_with(fits[US], tail_df=np.full(fits[US].draw_count, 6.0)), model=EQUITY_FAT)
    bond = fits[BOND_INDEX]
    walk = replace(_with(bond, persistence=np.ones(bond.draw_count)), model=BOND_WALK)
    changed = fits | {
        US: us,
        BOND_INDEX: walk,
        EQUITY_CORRELATION: replace(correlation, data=correlation.data[::-1], validation=(check,)),
    }
    pages = read_investments(FuturesRequest(changed, PERIOD, 5, 1), lambda d, r: None)
    assert any(p.label.startswith("Tail shape") for p in pages[US].parameters)
    assert not any("Carry-over" in p.label for p in pages[BOND_INDEX].parameters)
    shown = pages[WORLD].checks[-1]
    assert shown.name == "Correlation with US large-cap equity"
    assert pages[US].checks[-1].name == "Correlation with developed-market equity"
    assert shown.detail.startswith("US large-cap equity and developed-market equity:")


def test_bond_history_from_stored_yields(fits: dict[str, SavedFit]) -> None:
    """Check that stored gilt yields give the bond history of a matching fit."""
    months = tuple(f"{2020 + i // 12}-{i % 12 + 1:02d}" for i in range(37))
    gilt = Series(months, np.full(37, 0.06), "Gilt", date(2023, 2, 1), "v1")
    source = DataSource(
        "Gilt", CalendarMonth(2020, 2), CalendarMonth(2023, 1), date(2023, 2, 1), "v1", 36
    )
    bond = replace(fits[BOND_INDEX], data=(source,))
    request = FuturesRequest(fits | {BOND_INDEX: bond}, PERIOD, 5, 1)
    history = read_investments(request, lambda d, r: None, gilt)[BOND_INDEX].history
    assert history is not None and history.years == (2021, 2022, 2023)
    np.testing.assert_allclose(history.observed, 1.005**12 - 1)

    other = replace(gilt, version="v2")
    assert read_investments(request, lambda d, r: None, other)[BOND_INDEX].history is None


def test_catalog_and_charts(config: ConfigSet, fits: dict[str, SavedFit]) -> None:
    """Check that the drivers replace the planned ones and mark the low end as pessimistic."""
    ids = [driver.id for driver in catalog.drivers()]
    assert not {"equity", "bonds", "fx"} & set(ids)
    assert catalog.tabs(fits) == catalog.TABS
    futures = InvestmentFutures()(USD_GBP, FuturesRequest(fits, PERIOD, 10, 1))
    assert futures is not None
    for driver in DRIVERS:
        assert catalog.tab_of(driver.id) is INVESTMENTS
        assert charts.ends(driver) == (0, 4)
        axes = charts.futures_chart(driver, futures, 3.4, PERIOD).axes[0]
        assert driver.unit in axes.get_ylabel()
    fixed = {driver.id: driver.fixed(config) for driver in DRIVERS}
    assert fixed[WORLD] is not None and fixed[WORLD].typical == config.market.isa_return_mean
    assert fixed[BOND_INDEX] is None and fixed[USD_GBP] is not None


def _household(config: ConfigSet, **changes: object) -> ConfigSet:
    household = replace(config.household.household, **changes)
    return replace(config, household=replace(config.household, household=household))


def test_default_mixes_and_rsus(config: ConfigSet) -> None:
    """Check the accounts and share awards that follow each driver by default."""
    world = [user.label for user in links.users_of(config, WORLD)]
    assert "ISA (100.00% of the account, default mix)" in world
    assert "Primary earner's pension (70.00% of the account, default mix)" in world
    assert "Offer A: Share awards (RSUs), default index" in world
    assert any("Child savings" in label for label in world)
    assert not any(label.startswith("Offer B") for label in world)
    assert investment_users(config, US) == []
    bonds = [user.label for user in investment_users(config, BOND_INDEX)]
    assert bonds == [
        "Primary earner's pension (30.00% of the account, default mix)",
        "Partner's pension (30.00% of the account, default mix)",
    ]
    fx = investment_users(config, USD_GBP)
    assert fx[0].label == "ISA (100.00% of the account unhedged in US dollars)"
    assert any(user.path == ("config", "rsu_total_usd") for user in fx)
    assert investment_users(config, "cpi") == []


def test_chosen_mixes_and_rsu_index(config: ConfigSet, tmp_path: Path) -> None:
    """Check that chosen holdings, fees, hedging, and RSU indices are listed."""
    household = config.household.household
    balances = replace(
        household.starting_balances,
        isa_mix=(Holding(US, 0.6, 0.002, True), Holding(BOND_INDEX, 0.4)),
    )
    members = tuple(replace(m, pension_mix=(Holding(BOND_INDEX, 1.0),)) for m in household.members)
    changed = _household(config, starting_balances=balances, members=members)
    scenario = changed.household.scenarios[0]
    job = next(e for e in scenario.events if e.type == "job")
    events = tuple(
        replace(e, config=replace(e.config, rsu_index=US)) if e is job else e
        for e in scenario.events
    )
    scenarios = (replace(scenario, events=events), *changed.household.scenarios[1:])
    changed = replace(changed, household=replace(changed.household, scenarios=scenarios))

    us = investment_users(changed, US)
    assert us[0].label == "ISA (60.00% of the account, currency-hedged, 0.20% yearly fee)"
    assert us[0].path == ("starting_balances", "isa_mix", 0, "index")
    rsu = next(user for user in us if user.scope == scenario.name)
    assert rsu.label == f"{job.name}: Share awards (RSUs)"
    assert rsu.path == ("config", "rsu_index")
    assert investment_users(changed, BOND_INDEX)[1].path == (
        "members",
        0,
        "pension_mix",
        0,
        "index",
    )
    assert all(user.event_id is not None for user in investment_users(changed, USD_GBP))

    async def check(user: User, shell: Shell) -> None:
        for driver in DRIVERS:
            for target in investment_users(changed, driver.id):
                links.return_to(shell, target)
                form = next(f for f in FORMS[shell] if f.key == target.form)
                assert target.path in form._controls

    _visit(changed, check, tmp_path)


def _visit(
    config: ConfigSet, check: Callable[[User, Shell], Awaitable[None]], folder: Path
) -> None:
    shells: list[Shell] = []

    async def visit() -> None:
        state = AppState(config, "Baseline example", n_paths=100, config_folder=folder)
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check(user, shells[-1])

    asyncio.run(visit())


def test_investments_tab(config: ConfigSet, fits: dict[str, SavedFit], tmp_path: Path) -> None:
    """Check the fitted Overview, each investment page, and the way back to an input."""
    for name, fit in fits.items():
        write_fit(fit, tmp_path / FITS_FOLDER / f"{name}.json")

    async def check(user: User, shell: Shell) -> None:
        shell.show("models")
        await user.should_see("4 of 10 drivers are fitted to data.", retries=100)
        user.find(marker=f"card:{BOND_INDEX}").click()
        await user.should_see("Long-run gilt yield", retries=100)
        for driver in DRIVERS:
            user.find(marker=f"driver:{driver.id}").click()
            for section in SECTIONS:
                user.find(marker=f"section:{section}")
            await user.should_see("Pessimistic is the 10th percentile")
            await user.should_see("Based on 100 simulated futures.")
            for target in links.users_of(config, driver.id):
                links.return_to(shell, target)
                form = next(f for f in FORMS[shell] if f.key == target.form)
                assert target.path in form._controls
            shell.show("models")
        user.find(marker=f"driver:{US}").click()
        await user.should_see("No inputs follow US large-cap equity.")
        shell.state.n_paths = 50
        shell.models.refresh()
        await user.should_see("Based on 50 simulated futures.", retries=100)

    _visit(config, check, tmp_path)


def test_investments_without_fits(
    config: ConfigSet, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that investment drivers without saved fits use fixed values."""
    monkeypatch.setattr("app.state.load_run_fits", load_fits)  # Reach the empty state.
    (tmp_path / FITS_FOLDER).mkdir()

    async def check(user: User, shell: Shell) -> None:
        shell.show("models")
        await user.should_see("No saved models yet", retries=100)
        user.find(marker="tab:investments").click()
        await user.should_see("This driver uses fixed values.")
        await user.should_see("from the ISA return assumption.")
        await user.should_see("pensions use the Pension return")
        await user.should_see("These inputs would follow developed-market equity")
        await user.should_see("· would follow developed-market equity")
        user.find(marker=f"driver:{BOND_INDEX}").click()
        await user.should_see("Without a saved fit, pensions use the Pension return")
        user.find(marker=f"driver:{USD_GBP}").click()
        await user.should_see("0.00% as an unchanged exchange rate.")
        user.find(marker=f"driver:{WORLD}").click()
        user.find("View synthetic example").click()
        await user.should_see(EXAMPLE_NOTE, retries=100)

    _visit(config, check, tmp_path)
