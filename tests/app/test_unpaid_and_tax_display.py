"""Tests for how the app shows unpaid balances, after-tax pensions, and related help."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import ScenarioResult, load_inputs, run_scenarios
from app.inputs.amounts import support_note
from app.inputs.fields import FIELDS, MODELED_FIELDS
from app.inputs.job import EXTRA_PAY_TAX
from app.layout import Shell
from app.outputs import Group, pension_tax_note, share_of_wealth_pct
from app.results import compare, inspect, monthly, summary, table
from app.state import AppState
from household_planner import config as engine_config
from household_planner.config import ConfigSet
from household_planner.events.housing import NewHomeConfig

BALANCE = "Unpaid balance (taken off total wealth)"
CHANCE = "Chance savings run out and spending goes unpaid at some point"


def _config(extra_spending: float = 0.0, rate: float = 0.15) -> ConfigSet:
    loaded = load_inputs()
    home = loaded.household.household
    spending = replace(
        home.spending,
        discretionary_monthly_gbp=home.spending.discretionary_monthly_gbp + extra_spending,
    )
    home = replace(home, spending=spending, pension_tax_rate=rate)
    household = replace(
        loaded.household,
        household=home,
        simulation_months=12,
        scenarios=loaded.household.scenarios[::2],
    )
    return replace(loaded, household=household)


@pytest.fixture(scope="module")
def calm() -> tuple[ScenarioResult, ...]:
    """Return a short run in which savings always cover spending."""
    return tuple(run_scenarios(_config(), n_paths=4))


@pytest.fixture(scope="module")
def short() -> tuple[ScenarioResult, ...]:
    """Return a short run in which savings run out."""
    return tuple(run_scenarios(_config(30_000.0), n_paths=4))


def _visit(
    check: Callable[[User, Shell], Awaitable[None]],
    runs: tuple[ScenarioResult, ...] = (),
) -> None:
    config = _config()
    state = AppState(config, "Example", results=runs, ran_with=config, n_paths=4)
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check(user, shells[-1])

    asyncio.run(visit())


def _find(user: User, marker: str) -> Any:
    return next(iter(user.find(marker=marker).elements))


def test_unpaid_outputs_carry_engine_values(short: tuple[ScenarioResult, ...]) -> None:
    """Check that each unpaid output holds the engine's figure and lower is better."""
    run = short[0]
    unpaid = run.result.unpaid
    assert unpaid is not None and unpaid.ever_pct > 0 and unpaid.end_p50 > 0
    outputs = {o.key: o for o in run.outputs}
    assert outputs["unpaid_p50"].value == unpaid.end_p50
    assert outputs["unpaid_p50"].group is Group.TYPICAL
    assert outputs["unpaid_p10"].value == unpaid.end_p10
    assert outputs["unpaid_p90"].value == unpaid.end_p90
    assert outputs["unpaid_ever_pct"].value == unpaid.ever_pct
    assert outputs["unpaid_end_pct"].value == unpaid.end_pct
    member = run.result.members[0]
    share = outputs[f"member:{member.member}:unpaid_share"]
    assert share.value == member.unpaid_share
    for output in (outputs["unpaid_p50"], outputs["unpaid_ever_pct"], share):
        assert compare.is_better(output, 10.0) is False


def test_no_share_of_negative_wealth() -> None:
    """Check that a savings share has no percentage of zero or negative wealth."""
    assert share_of_wealth_pct(100, -500) is None
    assert share_of_wealth_pct(100, 0) is None
    assert share_of_wealth_pct(100, 400) == 25.0


def test_only_the_chance_shows_without_a_shortfall(calm: tuple[ScenarioResult, ...]) -> None:
    """Check that balance rows stay hidden when savings always cover spending."""
    shown = table.shown_keys(calm)
    assert "unpaid_ever_pct" in shown and "unpaid_p50" not in shown
    assert summary.unpaid_sentence(calm[0], calm) is None

    async def check(user: User, shell: Shell) -> None:
        await user.should_see(CHANCE)
        await user.should_not_see(BALANCE)
        await user.should_not_see(marker=f"summary-unpaid:{calm[0].name}")

    _visit(check, calm)


def test_shortfall_shows_on_every_results_view(
    calm: tuple[ScenarioResult, ...], short: tuple[ScenarioResult, ...]
) -> None:
    """Check the summary, table, split chart, and inspect view when one scenario runs short."""
    runs = (calm[0], short[1])

    async def check(user: User, shell: Shell) -> None:
        assert "0.00%" in _find(user, f"summary-unpaid:{runs[0].name}").text
        await user.should_see(marker=f"summary-unpaid:{runs[1].name}")
        await user.should_see(BALANCE)
        await user.should_see("Higher unpaid balance (90th percentile)")
        await user.should_see("The unpaid balance is left out here.")
        with user.client:
            inspect.open_scenario(shell, runs[1].name)
            shell.refresh_results()
        await user.should_see(BALANCE)
        await user.should_see("share of unpaid balance")

    _visit(check, runs)


def test_monthly_unpaid_balance_reads_as_a_cost(short: tuple[ScenarioResult, ...]) -> None:
    """Check that the monthly unpaid balance is offered with Lower and Higher ends."""
    metric = next(m for m in monthly.metrics_of(short) if m.key == "unpaid")
    assert metric.label == "Unpaid balance" and metric.cost
    assert metric.ends[0].startswith("Lower")


def test_pensions_are_labeled_after_tax(calm: tuple[ScenarioResult, ...]) -> None:
    """Check pension labels in the table, the monthly view, and sampled futures."""
    outputs = {o.key: o for o in calm[0].outputs}
    assert outputs["end_pension"].label == "Pension after tax"
    member = calm[0].result.members[0].member
    assert outputs[f"member:{member}:pension"].label.endswith("pension after tax")
    for metric in monthly.metrics_of(calm):
        if "pension" in metric.key and metric.key != "pension_contributions":
            assert metric.label.lower().endswith("pension after tax")
    assert "15.00%" in pension_tax_note(0.15)
    assert "in full" in pension_tax_note(0.0)

    (untaxed,) = run_scenarios(_config(rate=0.0), (calm[0].name,), n_paths=4)
    assert calm[0].wealth_paths[0][-1] < untaxed.wealth_paths[0][-1]
    per_path = calm[0].result.per_path
    assert per_path is not None
    assert calm[0].wealth_paths[0][-1] == pytest.approx(per_path.total_wealth[0])


def test_input_help_describes_current_rules() -> None:
    """Check the wording of the tax, lending, support, and rent inputs."""
    tax = FIELDS[engine_config.StartingHousehold]["pension_tax_rate"]
    assert tax.group == "People and current jobs" and "15%" in tax.hint
    home = FIELDS[NewHomeConfig]
    assert "bonuses" in home["max_loan_to_income"].hint
    assert "deposit" in home["max_ltv"].hint
    assert MODELED_FIELDS[(engine_config.RentConfig, "monthly_gbp")][0] == "cpi"
    assert "£100,000" in support_note("uk")
    assert "income limit" in support_note("elsewhere")


def test_help_appears_in_the_forms() -> None:
    """Check that the help text is drawn beside its fields."""

    async def check(user: User, shell: Shell) -> None:
        user.find(marker="event:child_1").click()
        assert "every adult has a job" in _find(user, "support-note").text
        user.find(marker="Shared setup").click()
        await user.should_see(marker="hint:pension_tax_rate")
        await user.should_see(marker="hint:spending.living_noise_std_gbp")

    _visit(check)

    async def job(user: User, shell: Shell) -> None:
        user.find(marker="event:primary_job").click()
        assert _find(user, "job-bonus-tax").text == EXTRA_PAY_TAX

    _visit(job)
