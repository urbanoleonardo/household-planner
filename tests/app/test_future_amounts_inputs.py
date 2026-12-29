"""Tests for labelling future amounts as today's money."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import load_inputs
from app.edits import add_scenario
from app.inputs.amounts import illustrative_amount, typical_factor
from app.inputs.events import new_event
from app.layout import Shell
from app.state import AppState
from app.storage import Store
from household_planner.config import ConfigSet
from household_planner.fits import read_fit

CONFIG: ConfigSet = load_inputs()
FIRST = CONFIG.household.scenarios[0].name
MARKET = CONFIG.market


def _visit(check: Callable[[User, AppState], Awaitable[None]], config: ConfigSet = CONFIG) -> None:
    state = AppState(config, "Example", n_paths=5)

    async def visit() -> None:
        async with user_simulation(lambda: Shell(state)) as user:
            await user.open("/")
            await check(user, state)

    asyncio.run(visit())


def _find(user: User, marker: str) -> Any:
    return next(iter(user.find(marker=marker).elements))


def _set(user: User, marker: str, value: Any) -> None:
    widget = _find(user, marker)
    with user:
        widget.set_value(value)


def _job(state: AppState, event_id: str = "primary_job") -> Any:
    household = state.config.household
    events = (*household.shared_events, *(event for s in household.scenarios for event in s.events))
    return next(event for event in events if event.id == event_id)


def _later_today(start: int = 24, **changes: Any) -> ConfigSet:
    """Return the example with Offer A moved later and entered in today's money."""
    first = CONFIG.household.scenarios[0]
    job = first.events[0]
    updated = replace(
        job,
        timing=replace(job.timing, start=start),
        config=replace(job.config, amount_basis="today", sign_on_bonus_gbp=5_000.0, **changes),
    )
    return replace(
        CONFIG,
        household=replace(
            CONFIG.household,
            scenarios=(replace(first, events=(updated,)), *CONFIG.household.scenarios[1:]),
        ),
    )


def test_typical_factor_matches_the_example_market() -> None:
    """Check the illustrative factor for the synthetic market assumptions."""
    assert typical_factor(MARKET, 0) == 1.0
    assert typical_factor(MARKET, 12) == pytest.approx(1.03)
    assert typical_factor(MARKET, 24) == pytest.approx(1.03 * 1.028)
    assert illustrative_amount(90_000.0, typical_factor(MARKET, 24) or 0.0) == pytest.approx(
        95_295.6
    )


def test_typical_factor_uses_the_saved_cpi_fit() -> None:
    """Check that a saved CPI fit uses the median expected path."""
    fit = read_fit(Path("app/models/example/fits/cpi.json"))
    factor = typical_factor(MARKET, 24, fit)
    assert factor is not None
    assert factor != typical_factor(MARKET, 24)
    mean = fit.draws["mean"]
    persistence = fit.draws["persistence"]
    current = np.full(mean.shape, fit.initial_state["cpi"])
    compounded = np.ones(mean.shape)
    for month in range(24):
        if month % 12 == 0:
            current = mean + persistence * (current - mean)
        compounded *= (1.0 + current) ** (1.0 / 12.0)
    assert factor == pytest.approx(float(np.median(compounded)))


def test_new_job_stores_todays_money() -> None:
    """Check that a newly added New job stores today's money."""
    added = new_event(CONFIG.household, FIRST, "job")
    source = CONFIG.household.scenarios[0].events[0]
    assert source.config.amount_basis == "start_month"
    assert added.config.amount_basis == "today"
    assert added.config.sign_on_bonus_gbp is None


def test_copied_scenario_keeps_the_amount_basis() -> None:
    """Check that copying a scenario keeps each event's amount basis."""
    later = _later_today()
    scenarios, name = add_scenario(later.household.scenarios, FIRST)
    copied = next(scenario for scenario in scenarios if scenario.name == name)
    assert copied.events[0].config.amount_basis == "today"


def test_changed_shared_event_keeps_the_amount_basis() -> None:
    """Check that a scenario's replacement of a shared event keeps its basis."""
    shared = CONFIG.household.shared_events[0]
    changed = replace(shared, name="First child here")
    first = CONFIG.household.scenarios[0]
    household = replace(
        CONFIG.household,
        scenarios=(
            replace(first, events=(*first.events, changed)),
            *CONFIG.household.scenarios[1:],
        ),
    )
    stored = next(event for event in household.scenarios[0].events if event.id == shared.id)
    assert stored.config == shared.config
    job = replace(
        CONFIG.household.scenarios[0].events[0],
        config=replace(CONFIG.household.scenarios[0].events[0].config, amount_basis="today"),
    )
    household = replace(
        household,
        scenarios=(replace(household.scenarios[0], events=(job,)), *household.scenarios[1:]),
    )
    copied, name = add_scenario(household.scenarios, FIRST)
    replacement = next(scenario for scenario in copied if scenario.name == name)
    assert replacement.events[0].config.amount_basis == "today"


def test_todays_money_labels_a_later_new_job() -> None:
    """Check tags, illustrative figures, and the basis control on a later New job."""

    async def check(user: User, state: AppState) -> None:
        user.find(marker="event:primary_job").click()
        await user.should_see("Amounts are in")
        await user.should_see(marker="today:config.base_salary_gbp")
        await user.should_see("About £95,296 in Jan 2032 with typical inflation.")
        await user.should_see("About £5,294 in Jan 2032 with typical inflation.")
        await user.should_see("About US$31,765 in Jan 2032 with typical inflation.")
        await user.should_see("Inflation carries them forward to Jan 2032")
        _set(user, "config.amount_basis", "start_month")
        assert _job(state).config.amount_basis == "start_month"
        await user.should_not_see(marker="today:config.base_salary_gbp")
        await user.should_not_see(marker="figure:config.base_salary_gbp")
        await user.should_see("1 edit")
        user.find(marker="reset:config.amount_basis").click()
        assert _job(state).config.amount_basis == "today"
        await user.should_see(marker="today:config.base_salary_gbp")

    _visit(check, _later_today())


def test_start_month_basis_hides_todays_money() -> None:
    """Check that the example job keeps start-month money and shows no today's-money tag."""

    async def check(user: User, state: AppState) -> None:
        user.find(marker="event:primary_job").click()
        await user.should_see("Amounts are in")
        await user.should_not_see(marker="today:config.base_salary_gbp")
        await user.should_not_see(marker="figure:config.base_salary_gbp")
        _set(user, "config.base_salary_gbp", "-1")
        await user.should_see("Must be at least")

    _visit(check)


def test_current_job_hides_the_amount_basis() -> None:
    """Check that a current job does not offer an amount basis or today's-money tags."""

    async def check(user: User, state: AppState) -> None:
        user.find(marker="Shared setup").click()
        user.find(marker="edit-job:partner").click()
        await user.should_see("Base salary")
        await user.should_not_see("Amounts are in")
        await user.should_not_see(marker="today:config.base_salary_gbp")

    _visit(check)


def test_income_cap_and_childcare_support_stay_as_entered() -> None:
    """Check that the income cap and childcare support say they stay at the figure entered."""

    async def check(user: User, state: AppState) -> None:
        user.find(marker="Shared setup").click()
        user.find(marker="setup-tab:events").click()
        user.find(marker="event:child_1").click()
        await user.should_see(marker="fixed:config.childcare_support_monthly_gbp")
        await user.should_see(marker="fixed:config.income_caps.0.cap_gbp")

    _visit(check)


def test_amount_basis_edit_marks_results_out_of_date_and_saves(tmp_path: Path) -> None:
    """Check that changing the basis marks results out of date and survives a saved set."""
    store = Store(tmp_path / "saved")

    async def check(user: User, state: AppState) -> None:
        user.find("Run simulation").click()
        await user.should_see("Side by side", retries=100)
        user.find(marker="event:primary_job").click()
        _set(user, "config.amount_basis", "today")
        user.find(marker="close-editor").click()
        await user.should_see("Results are out of date")
        store.save("Plan", state.config, {})
        loaded, _settings = store.load("Plan")
        assert loaded.household.scenarios[0].events[0].config.amount_basis == "today"

    _visit(check)


def test_added_job_shows_todays_money() -> None:
    """Check that Add event opens a New job whose amounts are in today's money."""

    async def check(user: User, state: AppState) -> None:
        user.find(marker="add-event").click()
        user.find(marker="add:job").click()
        await user.should_see(marker="today:config.base_salary_gbp")
        added = next(
            event
            for event in state.config.household.scenarios[0].events
            if event.id.startswith("job_")
        )
        assert added.config.amount_basis == "today"

    _visit(check)
