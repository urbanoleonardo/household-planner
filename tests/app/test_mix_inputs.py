"""Tests for the app's investment mix and house price controls."""

import asyncio
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip("nicegui")

from nicegui import ui
from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app import main
from app.adapter import load_inputs
from app.fits import FITS_FOLDER, FitSet, LoadedFit
from app.inputs import mixes
from app.inputs.household import FORMS
from app.inputs.validation import check
from app.layout import Shell
from app.state import AppState
from app.storage import Store
from household_planner import macro
from household_planner.calendar import CalendarMonth
from household_planner.config import DEFAULT_CONFIG_FOLDER, ConfigSet, Holding
from household_planner.fits import DataSource, SavedFit, write_fit
from household_planner.house_prices import DEFAULT_AREA, driver_id
from household_planner.investments import DEFAULT_ISA_MIX, DEFAULT_PENSION_MIX, InvestmentProcess
from tests.example_fixture import EARLIER_EXAMPLE
from tests.synthetic_fits import FITS_FOLDER as EXAMPLE_FITS

CONFIG: ConfigSet = load_inputs()
ISA = "starting_balances.isa_mix"
PENSION = "members.0.pension_mix"
AREA = "mortgage.area"
KIND = "mortgage.property_type"


def _visit(state: AppState, check_: Callable[[User, Shell], Awaitable[None]]) -> None:
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            user.find(marker="Shared setup").click()
            await check_(user, shells[-1])

    asyncio.run(visit())


def _state(config: ConfigSet = CONFIG) -> AppState:
    return AppState(config, "Example", n_paths=5)


def _find(user: User, marker: str) -> Any:
    return next(iter(user.find(kind=ui.element, marker=marker).elements))


def _set(user: User, marker: str, value: Any) -> None:
    widget = _find(user, marker)
    with user:
        widget.set_value(value)


def _click(user: User, marker: str) -> None:
    user.find(marker=marker).click()


def _household(state: AppState) -> Any:
    return state.config.household.household


def _with(**sections: Any) -> ConfigSet:
    household = replace(CONFIG.household.household, **sections)
    return replace(CONFIG, household=replace(CONFIG.household, household=household))


def _form(shell: Shell) -> Any:
    return next(form for form in reversed(FORMS[shell]) if form.key == "household")


def _house_fit(driver: str) -> SavedFit:
    source = DataSource(
        "Synthetic", CalendarMonth(2000, 1), CalendarMonth(2020, 1), date(2020, 2, 1), "s", 21
    )
    draws = {"mean": [0.01], "persistence": [0.4], "shock_scale": [0.02]}
    arrays = {name: np.array(values) for name, values in draws.items()}
    return SavedFit(
        driver, macro.YEARLY_AR1, (source,), 1, None, arrays, "limited", (), {"real_growth": 0.0}
    )


def test_unset_mixes_show_their_defaults() -> None:
    """Check that each unset mix names the default it uses."""
    state = _state()

    async def visit(user: User, shell: Shell) -> None:
        assert "100.00% Developed-market equity" in _find(user, f"default:{ISA}").text
        pension = _find(user, f"default:{PENSION}").text
        assert "70.00% Developed-market equity and 30.00% Bonds" in pension
        await user.should_not_see(marker=f"{ISA}.0.weight")
        assert _find(user, f"fits:{ISA}").text == ""
        assert state.config == CONFIG

    _visit(state, visit)


def test_mixes_can_be_added_edited_and_reset() -> None:
    """Check adding a mix, changing its holdings, and resetting it."""
    state = _state()

    async def visit(user: User, shell: Shell) -> None:
        _set(user, ISA, True)
        assert _household(state).starting_balances.isa_mix == DEFAULT_ISA_MIX
        await user.should_not_see(marker=f"default:{ISA}")
        await user.should_not_see(marker=f"remove:{ISA}.0")
        await user.should_see("1 edit")

        _click(user, f"add:{ISA}")
        added = _household(state).starting_balances.isa_mix
        assert [h.weight for h in added] == [0.9, 0.1]
        assert added[1].index != added[0].index

        _set(user, f"{ISA}.0.weight", "60")
        _set(user, f"{ISA}.1.weight", "40")
        _set(user, f"{ISA}.1.index", "bond_returns")
        _set(user, f"{ISA}.1.annual_fee", "0.2")
        _set(user, f"{ISA}.0.hedged", True)
        mix = _household(state).starting_balances.isa_mix
        assert mix == (
            Holding("equity_developed", 0.6, hedged=True),
            Holding("bond_returns", 0.4, 0.002),
        )
        form = _form(shell)
        hedged = form._controls[("starting_balances", "isa_mix", 1, "hedged")]
        assert not hedged.element.visible
        assert _find(user, f"total:{ISA}").text == "Total 100.00%"

        _click(user, f"remove:{ISA}.1")
        assert _household(state).starting_balances.isa_mix == (
            Holding("equity_developed", 1.0, hedged=True),
        )
        assert ("starting_balances", "isa_mix", 1, "weight") not in form._controls

        _set(user, PENSION, True)
        assert _household(state).members[0].pension_mix == DEFAULT_PENSION_MIX
        _click(user, f"reset:{ISA}")
        assert _household(state).starting_balances.isa_mix is None
        assert not _find(user, ISA).value
        await user.should_see(marker=f"default:{ISA}")
        _click(user, "reset-all")
        assert state.config == CONFIG

    _visit(state, visit)


def test_loaded_mix_keeps_its_holdings() -> None:
    """Check editing, removing, and restoring a mix that the config sets."""
    loaded = (Holding("equity_us_large_cap", 0.5), Holding("bond_returns", 0.5, 0.001))
    balances = replace(CONFIG.household.household.starting_balances, isa_mix=loaded)
    config = _with(starting_balances=balances)
    state = _state(config)

    async def visit(user: User, shell: Shell) -> None:
        assert _find(user, ISA).value
        _set(user, f"{ISA}.0.annual_fee", "1")
        _click(user, f"reset:{ISA}.0.annual_fee")
        assert state.config == config

        _click(user, f"remove:{ISA}.0")
        await user.should_see("1 edit")
        _click(user, f"reset:{ISA}")
        assert state.config == config
        assert _find(user, f"{ISA}.1.weight").value == "50.00"

        _set(user, ISA, False)
        assert _household(state).starting_balances.isa_mix is None
        await user.should_see(marker=f"default:{ISA}")
        _set(user, ISA, True)
        assert state.config == config

    _visit(state, visit)


def test_invalid_mixes_are_flagged() -> None:
    """Check that unbalanced shares and impossible fees stop a run."""
    state = _state()

    async def visit(user: User, shell: Shell) -> None:
        _set(user, PENSION, True)
        _set(user, f"{PENSION}.0.weight", "50")
        form = _form(shell)
        path = ("members", 0, "pension_mix")
        assert form.problems[path] == "Shares add up to 80.00%. Make them add up to 100.00%."
        _set(user, f"{PENSION}.1.annual_fee", "100")
        fee = (*path, 1, "annual_fee")
        assert form.problems[fee] == mixes.FEE_LIMIT

        found = {p.path: p.message for p in check(state.config, state.scenario_names, CONFIG)}
        assert found[path] == form.problems[path]
        assert found[fee] == mixes.FEE_LIMIT

        user.find("Run simulation").click()
        await user.should_see("Fix 2 problems before running:")
        _set(user, f"{PENSION}.0.weight", "abc")
        _set(user, PENSION, False)
        assert not shell.runner.validation.collect(state.scenario_names)

    _visit(state, visit)


def test_house_price_series_can_be_chosen_and_cleared() -> None:
    """Check choosing, typing, clearing, and resetting the area and property type."""
    state = _state()

    async def visit(user: User, shell: Shell) -> None:
        area = _find(user, f"area:{AREA}")
        assert area.value == mixes.UNSET
        assert DEFAULT_AREA in area.options[mixes.UNSET]
        assert _find(user, KIND).value == mixes.UNSET
        assert "follows the saved house price fit" in _find(user, f"fits:{AREA}").text

        _set(user, f"area:{AREA}", "E12000007")
        _set(user, KIND, "flat")
        home = _household(state).mortgage
        assert (home.area, home.property_type) == ("E12000007", "flat")
        await user.should_see("2 edits")

        _set(user, f"area:{AREA}", mixes.OTHER_AREA)
        code = _find(user, f"code:{AREA}")
        assert code.visible and code.value == "E12000007"
        _set(user, f"code:{AREA}", "X00000001")
        assert _household(state).mortgage.area == "X00000001"
        _set(user, f"code:{AREA}", "X.1")
        assert _form(shell).problems[("mortgage", "area")] == mixes.AREA_DOTS
        _set(user, f"code:{AREA}", "")
        assert _form(shell).problems[("mortgage", "area")] == "Enter a value."

        _click(user, f"reset:{AREA}")
        assert _household(state).mortgage.area is None
        assert area.value == mixes.UNSET and not code.visible
        _set(user, KIND, mixes.UNSET)
        assert state.config == CONFIG

    _visit(state, visit)


def test_loaded_house_price_series_is_shown() -> None:
    """Check that a custom area and an explicit default property type are kept."""
    mortgage = replace(CONFIG.household.household.mortgage, area="X00000002", property_type="all")
    config = _with(mortgage=mortgage)
    state = _state(config)

    async def visit(user: User, shell: Shell) -> None:
        assert _find(user, f"area:{AREA}").value == mixes.OTHER_AREA
        assert _find(user, f"code:{AREA}").value == "X00000002"
        assert _find(user, KIND).value == "all"
        assert state.config == config

    _visit(state, visit)


def test_saved_fits_guide_the_controls(tmp_path: Path) -> None:
    """Check that loaded fits are offered and a missing house price fit is flagged."""
    shutil.copy(EARLIER_EXAMPLE, tmp_path / "household.yaml")
    shutil.copy(DEFAULT_CONFIG_FOLDER / "example_market.yaml", tmp_path / "market.yaml")
    shutil.copytree(EXAMPLE_FITS, tmp_path / FITS_FOLDER)
    for driver in (driver_id(DEFAULT_AREA, "all"), driver_id("X00000003", "terraced")):
        write_fit(_house_fit(driver), tmp_path / FITS_FOLDER / f"{driver}.json")
    state = main.load_state(tmp_path)
    state.n_paths = 5
    assert state.fits.error is None

    async def visit(user: User, shell: Shell) -> None:
        area = _find(user, f"area:{AREA}")
        assert area.options["X00000003"] == "X00000003 · saved fit"
        assert "follows the saved house price fit" in _find(user, f"fits:{AREA}").text

        _set(user, f"area:{AREA}", "X00000003")
        form = _form(shell)
        assert "No saved house price fit" in form.problems[("mortgage", "area")]
        assert _find(user, KIND).options["terraced"] == "Terraced · saved fit"
        _set(user, KIND, "terraced")
        assert ("mortgage", "area") not in form.problems

        user.find("Run simulation").click()
        await user.should_see("Comparing", retries=100)
        assert state.error is None and state.results

        fit = _house_fit("x")
        used = {d: LoadedFit(f"{d}.json", fit) for d in InvestmentProcess.drivers}
        state.fits = FitSet(used=used)
        with user:
            shell.refresh_banner()
        assert _find(user, f"fits:{ISA}").text == ""

    _visit(state, visit)


def test_mix_and_house_price_fields_are_stacked() -> None:
    """Check that holding and house price fields use the one-column layout."""
    state = _state()

    async def visit(user: User, shell: Shell) -> None:
        _set(user, ISA, True)
        form = _form(shell)
        for path in (("starting_balances", "isa_mix", 0, "weight"), ("mortgage", "area")):
            holder = form._controls[path].element.parent_slot.parent
            assert "hp-mix-fields" in holder.classes

    _visit(state, visit)


def test_mix_edits_are_saved(tmp_path: Path) -> None:
    """Check that mixes and the house price series survive a saved set."""
    state = _state()

    async def visit(user: User, shell: Shell) -> None:
        _set(user, ISA, True)
        _set(user, f"area:{AREA}", "E12000007")
        _set(user, KIND, "detached")
        store = Store(tmp_path)
        store.save("Mixes", state.config, {})
        assert store.load("Mixes")[0] == state.config

    _visit(state, visit)
