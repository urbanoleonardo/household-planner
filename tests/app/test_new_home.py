"""Tests for setting the New home price and showing the purchase outcomes."""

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

from app.adapter import load_inputs, run_scenarios
from app.fits import engine_fits
from app.inputs.timeline import summary
from app.layout import Shell
from app.outputs import BUDGET_NOTE, START_MONTH_NOTE
from app.results import charts
from app.state import AppState
from app.storage import Store
from household_planner.config import ConfigSet
from household_planner.engine import run_simulation
from household_planner.events.scenario import resolve_scenarios

CONFIG: ConfigSet = load_inputs()
FIRST = CONFIG.household.scenarios[0].name
EXAMPLE_PRICE = 335_551.0


def _visit(check: Callable[[User, AppState], Awaitable[None]], config: ConfigSet = CONFIG) -> None:
    """Open the app in a simulated browser and run a check."""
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


def _home(state: AppState) -> Any:
    household = state.config.household
    events = (*household.shared_events, *(event for s in household.scenarios for event in s.events))
    return next(event for event in events if event.id == "home")


def _open_home(user: User) -> None:
    user.find(marker="Shared setup").click()
    user.find(marker="setup-tab:events").click()
    user.find(marker="event:home").click()


def test_example_price_is_the_published_mover_average() -> None:
    """Check that the synthetic example uses the published mover price."""
    home = next(event for event in CONFIG.household.shared_events if event.id == "home")
    assert home.config.price_gbp == EXAMPLE_PRICE
    assert home.config.amount_basis == "today"


def test_timeline_names_the_price() -> None:
    """Check that the New home summary shows the price in today's money."""
    home = next(event for event in CONFIG.household.shared_events if event.id == "home")
    members = {member.id: member.name for member in CONFIG.household.household.members}
    assert summary(home, members).startswith("Buys at £335,551 in today's money")


@pytest.mark.slow
def test_price_is_labeled_edited_reset_and_saved(tmp_path: Path) -> None:
    """Check today's-money labels, edits, reset, stale results, and a saved set."""
    store = Store(tmp_path / "saved")

    async def check(user: User, state: AppState) -> None:
        _open_home(user)
        await user.should_see("Price")
        await user.should_see(marker="today:config.price_gbp")
        await user.should_see(marker="today:config.max_monthly_mortgage_gbp")
        await user.should_see(marker="today:config.move_fees_gbp")
        await user.should_see(marker="today:config.contingency_gbp")
        await user.should_see(marker="home-future-note")
        await user.should_see("House prices carry the price forward")
        await user.should_see("with typical house price growth")
        _set(user, "config.price_gbp", "0")
        await user.should_see("Must be above 0.")
        _set(user, "config.price_gbp", "400000")
        assert _home(state).config.price_gbp == 400_000.0
        await user.should_see("1 edit")
        user.find("Run simulation").click()
        await user.should_see("Side by side", retries=100)
        for _ in range(500):
            if not state.running:
                break
            await asyncio.sleep(0.02)
        user.find(marker="pane:inputs").click()
        user.find(marker="close-editor").click()
        _open_home(user)
        _set(user, "config.price_gbp", "410000")
        user.find(marker="close-editor").click()
        await user.should_see("Results are out of date")
        store.save("Plan", state.config, {})
        loaded, _settings = store.load("Plan")
        saved = next(event for event in loaded.household.shared_events if event.id == "home")
        assert saved.config.price_gbp == 410_000.0
        _open_home(user)
        user.find(marker="editor-reset-all").click()
        assert _home(state).config.price_gbp == EXAMPLE_PRICE

    _visit(check)


def test_lending_limits_are_edited_and_saved(tmp_path: Path) -> None:
    """Check that both limits can be edited and that an empty income limit means none."""
    store = Store(tmp_path / "saved")

    async def check(user: User, state: AppState) -> None:
        _open_home(user)
        await user.should_see("Largest loan based on income")
        await user.should_see("Largest loan based on price")
        _set(user, "config.max_ltv", "90")
        assert _home(state).config.max_ltv == pytest.approx(0.90)
        _set(user, "config.max_loan_to_income", "")
        assert _home(state).config.max_loan_to_income is None
        assert state.config is not None
        store.save("Plan", state.config, {})
        loaded, _settings = store.load("Plan")
        saved = next(event for event in loaded.household.shared_events if event.id == "home")
        assert saved.config.max_loan_to_income is None
        assert saved.config.max_ltv == pytest.approx(0.90)

    _visit(check)


def test_start_month_basis_hides_todays_money() -> None:
    """Check that start-month money shows no today's-money tag on the price."""
    home = next(event for event in CONFIG.household.shared_events if event.id == "home")
    changed = replace(home, config=replace(home.config, amount_basis="start_month"))
    config = replace(
        CONFIG,
        household=replace(
            CONFIG.household,
            shared_events=tuple(
                changed if event.id == "home" else event for event in CONFIG.household.shared_events
            ),
        ),
    )

    async def check(user: User, state: AppState) -> None:
        _open_home(user)
        await user.should_see("Amounts are in")
        await user.should_not_see(marker="today:config.price_gbp")
        await user.should_not_see(marker="home-future-note")
        assert _home(state).config.amount_basis == "start_month"

    _visit(check, config)


def test_results_compare_the_price_with_the_budget() -> None:
    """Check that each price uses the same check-month money as its budget."""
    state = AppState(CONFIG, "Example", n_paths=5)
    (run,) = run_scenarios(CONFIG, [FIRST], n_paths=5, months=120, fits=state.fits.used)
    outputs = {output.key: output for output in run.outputs}
    scenario = resolve_scenarios(CONFIG.household)[0]
    market = run_simulation(
        scenario,
        CONFIG.market,
        n_paths=5,
        months=120,
        fits=engine_fits(state.fits.used),
        market_paths="paths",
    ).market_paths
    assert market is not None
    index = np.cumprod(1.0 + market["house_prices_nominal"].values, axis=0)
    for budget_key, price_key, month in (
        ("home_budget_1", "home_price_1", 72),
        ("home_budget_2", "home_price_2", 84),
        ("home_budget_3", "home_price_3", 108),
    ):
        budget, price = outputs[budget_key], outputs[price_key]
        assert budget.check_month == price.check_month == month
        assert budget.basis is price.basis
        expected = round(EXAMPLE_PRICE * float(np.median(index[month])))
        assert price.value == expected
        assert price.label.startswith("New home price in ")
    assert outputs["could_not_buy_pct"].value is not None
    rows = charts.series_of(AppState(CONFIG, "Example", results=(run,), ran_with=CONFIG, n_paths=5))
    title = charts.house_title(rows, run.name, None)
    assert "home in Jan 2039" in title
    axes = charts.house_chart(rows, (700_000, 800_000), 5.0).axes[0]
    assert any(line.get_linestyle() == "--" for line in axes.lines)


@pytest.mark.slow
def test_results_show_the_purchase_outcomes() -> None:
    """Check that a run shows the price, the budget, and the could-not-buy chance."""
    longer = replace(CONFIG, household=replace(CONFIG.household, simulation_months=120))
    runs = tuple(run_scenarios(longer, n_paths=5))
    state = AppState(longer, "Example", results=runs, ran_with=longer, n_paths=5)

    async def visit() -> None:
        async with user_simulation(lambda: Shell(state)) as user:
            await user.open("/")
            await user.should_see("New home price in Jan 2039")
            await user.should_see("Next-home budget in Jan 2039")
            await user.should_see("Chance the household could not buy the new home")
            await user.should_see("could not buy the new home")
            await user.should_see("same month's money")

    asyncio.run(visit())


def _start_month_config() -> ConfigSet:
    home = next(event for event in CONFIG.household.shared_events if event.id == "home")
    changed = replace(home, config=replace(home.config, amount_basis="start_month"))
    return replace(
        CONFIG,
        household=replace(
            CONFIG.household,
            shared_events=tuple(
                changed if event.id == "home" else event for event in CONFIG.household.shared_events
            ),
        ),
    )


def test_start_month_results_name_each_figure_money() -> None:
    """Check that start-month prices are not described as the same basis as earlier budgets."""
    config = _start_month_config()
    (run,) = run_scenarios(config, [FIRST], n_paths=5, months=120)
    outputs = {output.key: output for output in run.outputs}

    assert outputs["home_price_1"].value == EXAMPLE_PRICE
    assert outputs["home_price_3"].value == EXAMPLE_PRICE
    assert (
        outputs["home_budget_1"].label == "Next-home budget in Jan 2036 (money of that check month)"
    )
    assert (
        outputs["home_budget_2"].label == "Next-home budget in Jan 2037 (money of that check month)"
    )
    assert outputs["home_budget_3"].label == "Next-home budget in Jan 2039"
    assert outputs["home_price_1"].label == "New home price in Jan 2036 (money of the start month)"
    assert outputs["home_price_3"].label == "New home price in Jan 2039 (money of the start month)"

    state = AppState(config, "Example", results=(run,), ran_with=config, n_paths=5)

    async def visit() -> None:
        async with user_simulation(lambda: Shell(state)) as user:
            await user.open("/")
            await user.should_see(START_MONTH_NOTE)
            await user.should_see("money of that check month")
            await user.should_see("The price is in the money of the start month.")
            await user.should_not_see("same month's money")
            await user.should_not_see("on the same price basis")
            await user.should_not_see(BUDGET_NOTE)

    asyncio.run(visit())


def test_missing_new_home_keeps_the_empty_state() -> None:
    """Check that a scenario without New home still asks the user to add one."""
    household = CONFIG.household
    scenario = replace(household.scenarios[0], remove_events=("home",))
    config = replace(CONFIG, household=replace(household, scenarios=(scenario,)))
    (run,) = run_scenarios(config, [scenario.name], n_paths=5)
    assert all(
        output.value is None
        for output in run.outputs
        if output.key.startswith(("home_budget_", "home_price_"))
    )
    assert run.result.could_not_buy_pct is None
