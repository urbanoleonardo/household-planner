"""Tests for the assumptions shown beside the wealth range."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path

import pytest

pytest.importorskip("nicegui")

from nicegui import ui
from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import ScenarioResult, load_inputs, run_scenarios
from app.fits import LoadedFit
from app.layout import Shell
from app.outputs import (
    ASSUMPTIONS_TOPIC,
    DRIVERS_NOTE,
    PESSIMISTIC_NOTE,
    TODAYS_MONEY_NOTE,
    assumption_lead,
    assumption_line,
)
from app.results.charts import fit_versions
from app.state import AppState
from household_planner.config import ConfigSet
from tests.synthetic_fits import synthetic_fits


@pytest.fixture(scope="module")
def config() -> ConfigSet:
    """Return the synthetic example inputs."""
    return load_inputs()


@pytest.fixture(scope="module")
def runs(config: ConfigSet) -> tuple[ScenarioResult, ...]:
    """Return a small run of the synthetic examples."""
    return tuple(run_scenarios(config, n_paths=10))


def _state(config: ConfigSet, runs: tuple[ScenarioResult, ...] = ()) -> AppState:
    return AppState(config, "Baseline example", results=runs, ran_with=config, n_paths=10)


def _with_fits(runs: tuple[ScenarioResult, ...]) -> tuple[ScenarioResult, ...]:
    loaded = {driver: LoadedFit(f"{driver}.json", fit) for driver, fit in synthetic_fits().items()}
    return tuple(replace(run, fits=loaded) for run in runs)


def _visit(state: AppState, check: Callable[[User, Shell], Awaitable[None]]) -> None:
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check(user, shells[-1])

    asyncio.run(visit())


def _card_text(user: User, marker: str) -> str:
    card = next(iter(user.find(marker=marker).elements))
    return " ".join(child.text for child in card.descendants() if isinstance(child, ui.label))


def test_assumption_wording_names_the_fit_source() -> None:
    """Check the lead sentence for UK, synthetic, and unrecorded fits."""
    assert assumption_lead(()) == "This run used data-driven fits."
    assert assumption_lead(("MM23-D7BT-2026-12-16",)) == "This run used UK data-driven fits."
    assert assumption_lead(("synthetic-1",)) == (
        "This run used synthetic data-driven fits, not UK history."
    )
    line = assumption_line(("synthetic-1",))
    assert TODAYS_MONEY_NOTE in line
    assert PESSIMISTIC_NOTE in line
    assert DRIVERS_NOTE in line
    assert "fixed" not in line.lower()


def test_assumptions_sit_beside_the_wealth_range(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check the strip, inspect, and phone cards name the same fitted facts."""
    fitted = _with_fits(runs)
    versions = fit_versions(fitted[0].fits)

    async def check(user: User, shell: Shell) -> None:
        await user.should_see(ASSUMPTIONS_TOPIC)
        await user.should_see("This run used synthetic data-driven fits, not UK history.")
        await user.should_see(TODAYS_MONEY_NOTE)
        await user.should_see(PESSIMISTIC_NOTE)
        await user.should_see(DRIVERS_NOTE)
        strip = _card_text(user, "assumptions")
        assert "cpi.json" not in strip
        assert "fixed" not in strip.lower()
        card = _card_text(user, f"card:{fitted[1].name}")
        assert assumption_line(versions) in card
        user.find(marker=f"inspect:{fitted[1].name}").click()
        await user.should_see("Back to comparison")
        inspect = _card_text(user, "inspect")
        assert ASSUMPTIONS_TOPIC in inspect
        assert TODAYS_MONEY_NOTE in inspect
        assert PESSIMISTIC_NOTE in inspect
        assert DRIVERS_NOTE in inspect

    _visit(_state(config, fitted), check)


def test_driver_group_links_open_models_pages(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check each named driver group opens its Models page."""
    state = _state(config, _with_fits(runs))

    async def check(user: User, shell: Shell) -> None:
        user.find(marker="assumptions:cpi").click()
        await user.should_see(marker="driver:cpi", retries=100)
        shell.show("results")
        await user.should_see(ASSUMPTIONS_TOPIC)
        user.find(marker="assumptions:equity_developed").click()
        await user.should_see(marker="driver:equity_developed", retries=100)
        shell.show("results")
        user.find(marker="assumptions:housing").click()
        await user.should_see(marker="driver:housing", retries=100)
        shell.show("results")
        user.find(marker="assumptions:policy").click()
        await user.should_see(marker="driver:policy", retries=100)

    _visit(state, check)


def test_empty_and_out_of_date_states_keep_the_assumptions_honest(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check empty results hide the strip, and out-of-date results keep it."""
    empty = _state(config)

    async def no_results(user: User, shell: Shell) -> None:
        await user.should_see("No results yet")
        await user.should_not_see(ASSUMPTIONS_TOPIC)
        await user.should_not_see("This run used")

    stale = _state(config, _with_fits(runs))
    stale.config = replace(
        config, household=replace(config.household, start_month="2035-01", simulation_months=240)
    )
    assert stale.stale

    async def out_of_date(user: User, shell: Shell) -> None:
        await user.should_see("Results are out of date.")
        await user.should_see(ASSUMPTIONS_TOPIC)
        await user.should_see(PESSIMISTIC_NOTE)
        assert "hp-dim" in shell.results.classes

    _visit(empty, no_results)
    _visit(stale, out_of_date)


def test_missing_fits_do_not_claim_a_fitted_range(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check a run that cannot quote a range does not pretend to be fitted."""
    monkeypatch.setattr("app.fits.UK_FITS_FOLDER", Path("/missing-fits"))
    state = AppState(load_inputs(), "Example")
    state.n_paths = 5

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("No results yet")
        await user.should_see(
            "This run cannot quote a wealth range until the saved fits are restored."
        )
        await user.should_not_see(ASSUMPTIONS_TOPIC)
        await user.should_not_see("This run used UK data-driven fits.")
        await user.should_not_see("Typical")

    _visit(state, check)


def test_ordinary_uk_run_names_uk_fits() -> None:
    """Check the ordinary checkout run says it used UK data-driven fits."""
    state = AppState(load_inputs(), "Example")
    state.n_paths = 5

    async def check(user: User, shell: Shell) -> None:
        user.find("Run simulation").click()
        await user.should_see("This run used UK data-driven fits.", retries=100)
        await user.should_see(ASSUMPTIONS_TOPIC)
        await user.should_see(DRIVERS_NOTE)
        strip = _card_text(user, "assumptions")
        assert "cpi.json" not in strip

    _visit(state, check)
