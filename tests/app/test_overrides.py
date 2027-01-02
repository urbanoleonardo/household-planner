"""Tests for per-scenario overrides of starting values."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import load_inputs
from app.edits import replace_at, value_at
from app.inputs import overrides
from app.inputs.editor import calendar_of
from app.inputs.validation import OVERRIDE, check
from app.layout import Shell
from app.state import AppState
from app.storage import Store
from household_planner.config import ConfigSet, GrowthSetting, Override, RentConfig
from household_planner.events.scenario import resolve_scenarios

CONFIG = load_inputs()
HOUSEHOLD = CONFIG.household
FIRST, SECOND = (s.name for s in HOUSEHOLD.scenarios[:2])
CASH = "starting_balances.cash_gbp"
JOB = "members.partner.current_job"


def _with(*chosen: Override, config: ConfigSet = CONFIG) -> ConfigSet:
    first, *rest = config.household.scenarios
    scenarios = (replace(first, overrides=chosen), *rest)
    return replace(config, household=replace(config.household, scenarios=scenarios))


def _visit(steps: Callable[[User, Shell], Awaitable[None]], config: ConfigSet = CONFIG) -> None:
    shells: list[Shell] = []
    state = AppState(config, "Example", n_paths=5)

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await steps(user, shells[-1])

    asyncio.run(visit())


def _set(user: User, marker: str, value: Any) -> None:
    widget: Any = next(iter(user.find(marker=marker).elements))
    with user:
        widget.set_value(value)


def _stored(shell: Shell) -> tuple[Override, ...]:
    assert shell.state.config is not None
    return shell.state.config.household.scenarios[0].overrides


def _variants() -> list[Any]:
    base = HOUSEHOLD.household
    grown = replace_at(
        base, ("members", 1, "current_job", "config", "growth"), GrowthSetting("linked", 0.01)
    )
    full = replace_at(
        base, ("members", 1, "current_job", "config"), HOUSEHOLD.scenarios[0].events[0].config
    )
    full = replace_at(full, ("members", 1, "current_job", "config", "member"), "partner")
    rented = replace(base, mortgage=None, rent=RentConfig(1200.0))
    return [base, grown, full, rented]


def test_every_offered_value_is_accepted_by_the_engine() -> None:
    """Check that each offered override resolves and has a distinct label."""
    for household in _variants():
        known = overrides.targets(household)
        labels = [t.label for t in known.values()]
        assert len(labels) == len(set(labels))
        for target in known.values():
            assert value_at(household, target.path) == target.shared
            scenario = replace(
                HOUSEHOLD.scenarios[0], overrides=(Override(target.key, target.shared),)
            )
            config = replace(HOUSEHOLD, household=household, scenarios=(scenario,))
            assert resolve_scenarios(config)[0].household == household


def test_labels_name_their_topic() -> None:
    """Check that job settings are found by topic and growth can be overridden."""
    base, grown, _, rented = _variants()
    known = overrides.targets(base)
    pension = [t.label for t in known.values() if "pension" in t.label.lower()]
    assert "Partner's job › Employee pension contribution" in pension
    assert "Partner's job › Employer pension contribution" in pension
    assert known[f"{JOB}.bonus_target_pct"].label == "Partner's job › Bonus share of salary"
    assert f"{JOB}.pay_rules" not in known
    assert f"{JOB}.growth.rate" in overrides.targets(grown)
    assert "rent.monthly_gbp" in overrides.targets(rented)


def test_overrides_round_trip_through_saved_yaml() -> None:
    """Check that overrides of each kind survive saving and loading."""
    config = _with(
        Override(CASH, 20000.0),
        Override("members.primary.pension_gbp", 30000.0),
        Override(f"{JOB}.salary_sacrifice", False),
        Override("spending.items.holiday.end", 9),
        Override("estate_charge.index_type", "cpi"),
        Override("mortgage.remortgage.target_ltv", 0.75),
    )
    store = Store()
    store.save("Overrides", config, {})
    loaded, _ = store.load("Overrides")
    assert loaded == config
    resolved = resolve_scenarios(loaded.household)[0].household
    assert resolved.starting_balances.cash_gbp == 20000.0


def test_add_edit_and_remove_an_override() -> None:
    """Check the override flow and its line in the summary."""

    async def steps(user: User, shell: Shell) -> None:
        await user.should_see("No overrides.")
        user.find(marker="add-override").click()
        _set(user, "override-search", "zzz")
        await user.should_see("No matching values")
        _set(user, "override-search", "emergency CASH")
        await user.should_not_see(marker="pick-override:starting_balances.isa_gbp")
        user.find(marker=f"pick-override:{CASH}").click()
        assert _stored(shell) == (Override(CASH, 10400.0),)
        await user.should_see("Shared value: £10,400")
        _set(user, CASH, "15000")
        assert _stored(shell) == (Override(CASH, 15000.0),)
        await user.should_see("Savings › Emergency cash: £15,000 (shared £10,400)")
        user.find(marker="add-override").click()
        await user.should_see(marker="pick-override:starting_balances.isa_gbp")
        await user.should_not_see(marker=f"pick-override:{CASH}")
        user.find(marker=f"drop-override:{CASH}").click()
        assert shell.state.config == CONFIG

    _visit(steps)


def test_invalid_overrides_name_the_field() -> None:
    """Check that limits and engine errors are placed on the override at fault."""
    (problem,) = check(_with(Override(CASH, -5.0)), [FIRST])
    assert problem.area == OVERRIDE and problem.path == ("starting_balances", "cash_gbp")
    assert problem.where == f"{FIRST} › Household overrides › Savings › Emergency cash"

    config = _with(Override(CASH, 9000.0), Override("spending.shock_min_gbp", 9000.0))
    (problem,) = check(config, [FIRST])
    assert problem.where.endswith("Spending › Smallest one-off cost")
    assert problem.message == "Largest one-off cost: must be at least Smallest one-off cost."


def test_unreadable_entry_stops_the_run() -> None:
    """Check that an unreadable entry blocks Run, survives navigation, and can be found."""

    async def steps(user: User, shell: Shell) -> None:
        _set(user, CASH, "-5")
        _set(user, CASH, "abc")
        await user.should_see("Enter a number.")
        user.find(marker=SECOND).click()
        user.find("Run simulation").click()
        await user.should_see(
            f"{FIRST} › Household overrides › Savings › Emergency cash: Enter a number."
        )
        assert not shell.state.results
        user.find(marker="problem:0").click()
        assert shell.state.selected == FIRST
        widget: Any = next(iter(user.find(marker=CASH).elements))
        assert widget.value == "abc"
        _set(user, "scenario-name", "Renamed")
        (problem,) = shell.runner.validation.collect(("Renamed",))
        assert problem.message == "Enter a number."
        user.find(marker=f"drop-override:{CASH}").click()
        assert shell.runner.validation.collect(("Renamed",)) == []

    _visit(steps, _with(Override(CASH, 12000.0)))


def test_other_overrides_stay_removable() -> None:
    """Check overrides the form cannot edit, and editing beside an invalid shared value."""
    calendar = calendar_of(HOUSEHOLD)
    gone = Override("spending.items.holiday", None)
    assert overrides.describe(HOUSEHOLD.household, gone, {}, calendar) == "Holiday: removed"
    config = _with(gone, Override(CASH, 12000.0))

    async def steps(user: User, shell: Shell) -> None:
        await user.should_see("Holiday: removed")
        with user:
            shell.state.config = replace_at(
                config, ("household", "household", "starting_balances", "isa_gbp"), -1.0
            )
            shell.refresh_inputs()
        _set(user, CASH, "13000")
        assert _stored(shell) == (gone, Override(CASH, 13000.0))
        user.find(marker="drop-override:spending.items.holiday").click()
        assert _stored(shell) == (Override(CASH, 13000.0),)

    _visit(steps, config)
