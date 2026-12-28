"""Tests for the Links and checks tab on synthetic saved fits."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path

import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app import adapter
from app.fits import FITS_FOLDER
from app.layout import Shell
from app.models import catalog, links
from app.models.driver import FuturesRequest
from app.models.inflation import EngineFutures
from app.models.saved import example_fits
from app.state import AppState
from household_planner import correlations
from household_planner.calendar import CalendarMonth, SimulationPeriod
from household_planner.config import ConfigSet
from household_planner.fits import SavedFit, ValidationResult, write_fit
from household_planner.macro import InflationProcess

PERIOD = SimulationPeriod(CalendarMonth(2030, 1), 120)


@pytest.fixture(scope="module")
def config() -> ConfigSet:
    """Return the synthetic example inputs."""
    return adapter.load_inputs()


@pytest.fixture(scope="module")
def fits() -> dict[str, SavedFit]:
    """Return the synthetic example fits."""
    return example_fits(PERIOD.start)


def test_pairs_are_ordered_by_strength(fits: dict[str, SavedFit]) -> None:
    """Check that every pair of correlated shocks is listed once, strongest first."""
    assert set(links.SHOCKS) == set(correlations.DRIVERS)
    assert all(catalog.tab_of(page) is not None for page, _ in links.SHOCKS.values())
    found = links.pairs(fits[correlations.DRIVER])
    assert len(found) == 21
    sizes = [abs(pair.values.typical) for pair in found]
    assert sizes == sorted(sizes, reverse=True)
    assert links.together_title(found).startswith(f"{found[0].first} and {found[0].second} move")
    assert catalog.tabs(fits) == catalog.TABS


def test_built_in_links_and_counts(config: ConfigSet, fits: dict[str, SavedFit]) -> None:
    """Check the direct links between models and the check counts."""
    pages = catalog.read_pages(FuturesRequest(fits, PERIOD, 5, 1, config), EngineFutures())
    direct = links.built_in(fits, pages)
    assert "RPI inflation is CPI plus a gap." in direct
    assert any("passing on 50.00%" in line for line in direct)
    assert links.built_in({}, {}) == []
    page = links.correlation_page(fits[correlations.DRIVER])
    assert links.counts(page) == {"pass": 2, "warn": 1, "fail": 0}


def _visit(
    config: ConfigSet, folder: Path, check: Callable[[User, Shell], Awaitable[None]]
) -> None:
    shells: list[Shell] = []

    async def visit() -> None:
        state = AppState(config, "Baseline example", n_paths=20, config_folder=folder)
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check(user, shells[-1])

    asyncio.run(visit())


def _save(folder: Path, fits: dict[str, SavedFit]) -> None:
    for name, fit in fits.items():
        write_fit(fit, folder / FITS_FOLDER / f"{name}.json")


def test_links_tab(config: ConfigSet, fits: dict[str, SavedFit], tmp_path: Path) -> None:
    """Check the correlations, the links to drivers and inputs, and the scorecard."""
    failed = ValidationResult("Coverage", "fail", "Synthetic failure.", None, None)
    cpi = replace(fits["cpi"], validation=(failed,))
    _save(tmp_path, fits | {"cpi": cpi})

    async def check(user: User, shell: Shell) -> None:
        shell.show("models")
        await user.should_see(marker="tab:links", retries=100)
        user.find(marker="tab:links").click()
        await user.should_see("CPI and Gilt yield")
        await user.should_see("1 failed")
        user.find(marker=f"score:{correlations.DRIVER}")
        with user.scope(marker="users:cpi"):
            user.find("Living costs").click()
        assert shell.root.props["data-pane"] == "inputs"
        shell.show("models")
        assert shell.models.tab == links.TAB
        user.find(marker="open:bond_returns").click()
        assert shell.models.tab == "investments"
        user.find(marker="tab:links").click()
        user.find(marker="scored:cpi").click()
        assert shell.models.chosen["inflation"] == "cpi" and shell.models.tab == "inflation"
        user.find(marker="tab:links").click()
        shell.state.n_paths = 10
        shell.models.refresh()
        assert shell.models.state == "loading"
        await user.should_see("Validation scorecard", retries=100)
        assert shell.models.tab == links.TAB

    _visit(config, tmp_path, check)


def test_links_without_correlations(
    config: ConfigSet, fits: dict[str, SavedFit], tmp_path: Path
) -> None:
    """Check that missing correlations and fixed drivers are marked."""
    _save(tmp_path, {name: fits[name] for name in InflationProcess.drivers})

    async def check(user: User, shell: Shell) -> None:
        shell.show("models")
        await user.should_see(marker="tab:links", retries=100)
        user.find(marker="tab:links").click()
        await user.should_see("No saved correlations between drivers are loaded")
        await user.should_see("Left out because they use fixed values: Developed-market equity")
        await user.should_see("Would follow once a saved fit is available:")
        await user.should_not_see(marker="score:bond_returns")

    _visit(config, tmp_path, check)


def test_links_empty_and_error(config: ConfigSet, tmp_path: Path) -> None:
    """Check the empty state and the error state of the tab."""
    folder = tmp_path / FITS_FOLDER
    folder.mkdir()

    async def check(user: User, shell: Shell) -> None:
        shell.show("models")
        await user.should_see(marker="tab:links", retries=100)
        user.find(marker="tab:links").click()
        await user.should_see("No fitted drivers to check yet.")
        (folder / "broken.json").write_text("{", encoding="utf-8")
        shell.models.retry()
        await user.should_see("Could not read the saved models.", retries=100)

    _visit(config, tmp_path, check)
