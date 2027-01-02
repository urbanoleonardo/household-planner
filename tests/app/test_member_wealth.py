"""Tests for pensions, savings accounts, and wealth by person in the results view."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace

import pytest

pytest.importorskip("nicegui")

from nicegui import ui
from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import ScenarioResult, load_inputs, run_scenarios
from app.layout import Shell
from app.outputs import (
    PENSION_PERSON_NOTE,
    SAVINGS_ACCOUNT_NOTE,
    SAVINGS_CASH,
    SAVINGS_ISA,
    SAVINGS_OTHER,
    WEALTH_PERSON_NOTE,
    Basis,
    Group,
    describe_outputs,
    group_heading,
    member_output_key,
    share_of_wealth_pct,
)
from app.results import compare
from app.results.table import format_value, share_note
from app.state import AppState
from household_planner.config import ConfigSet
from household_planner.engine import run_simulation
from household_planner.events.scenario import resolve_scenarios


@pytest.fixture(scope="module")
def config() -> ConfigSet:
    """Return the synthetic example inputs."""
    return load_inputs()


@pytest.fixture(scope="module")
def runs(config: ConfigSet) -> tuple[ScenarioResult, ...]:
    """Return a small run of the synthetic examples."""
    return tuple(run_scenarios(config, n_paths=10))


def _state(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> AppState:
    """Return a state that already holds results."""
    return AppState(config, "Baseline example", results=runs, n_paths=10)


def _visit(state: AppState, check: Callable[[User, Shell], Awaitable[None]]) -> None:
    """Open the shell in a simulated browser and run a check."""
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check(user, shells[-1])

    asyncio.run(visit())


def _texts(element: ui.element) -> list[str]:
    """Return the text of every element inside a container."""
    return [child.text for child in element.descendants() if hasattr(child, "text")]


def _by_key(run: ScenarioResult) -> dict[str, object]:
    """Return a run's outputs keyed by output key."""
    return {output.key: output for output in run.outputs}


def test_share_of_wealth_uses_two_decimals() -> None:
    """Check the savings-share percentage, including a zero household total."""
    assert share_of_wealth_pct(426_965, 891_102) == 47.91
    assert share_of_wealth_pct(10, 0) is None


def test_person_and_account_rows_follow_household_totals(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check labels, values, and groups for each person and savings account."""
    run = runs[0]
    names = {member.id: member.name for member in config.household.household.members}
    labels = [output.label for output in run.outputs]
    typical = labels.index("Child savings (not in total wealth)")
    swing = labels.index("Pessimistic (10th percentile)")
    person = labels[typical + 1 : swing]

    assert names["primary"] == "Primary earner"
    assert names["partner"] == "Partner"
    assert person[:4] == [
        "Primary earner: pension after tax",
        "Primary earner: pension added after tax",
        "Partner: pension after tax",
        "Partner: pension added after tax",
    ]
    assert person[4:7] == ["Emergency cash", "ISA", "Other savings"]
    assert person[7:] == [
        "Primary earner: wealth",
        "Primary earner: share of savings",
        "Primary earner: share of home equity",
        "Primary earner: share of unpaid balance",
        "Primary earner: wealth added",
        "Partner: wealth",
        "Partner: share of savings",
        "Partner: share of home equity",
        "Partner: share of unpaid balance",
        "Partner: wealth added",
    ]
    assert [output.group for output in run.outputs[typical + 1 : swing]] == (
        [Group.PENSION_PERSON] * 4 + [Group.SAVINGS_ACCOUNT] * 3 + [Group.WEALTH_PERSON] * 10
    )

    outputs = _by_key(run)
    assert run.result.savings is not None
    assert outputs[SAVINGS_CASH].value == run.result.savings.emergency_cash
    assert outputs[SAVINGS_ISA].value == run.result.savings.isa
    assert outputs[SAVINGS_OTHER].value == run.result.savings.other_savings
    for member in run.result.members:
        name = names[member.member]
        pension = outputs[member_output_key(member.member, "pension")]
        share = outputs[member_output_key(member.member, "savings_share")]
        assert pension.label == f"{name}: pension after tax"
        assert pension.value == member.end_pension
        assert outputs[member_output_key(member.member, "pension_added")].value == (
            member.pension_added
        )
        assert outputs[member_output_key(member.member, "wealth")].value == member.end_wealth
        assert share.value == member.savings_share
        equity = outputs[member_output_key(member.member, "equity_share")]
        assert equity.label == f"{name}: share of home equity"
        assert equity.value == member.equity_share
        assert equity.basis is Basis.TODAYS_MONEY
        assert share.share_of_wealth == share_of_wealth_pct(
            member.savings_share, run.result.end_wealth_p50
        )
        assert share_note(share) == f"{share.share_of_wealth:.2f}% of household total wealth"
        assert outputs[member_output_key(member.member, "wealth_added")].value == (
            member.wealth_added
        )
    assert outputs["end_pension"].value == run.result.end_pension
    assert outputs["end_liquid"].value == run.result.end_liquid
    assert outputs["end_home_equity"].label == "Home equity"
    assert outputs["end_home_equity"].value == run.result.end_home_equity
    assert outputs["end_home_equity"].basis is Basis.TODAYS_MONEY
    assert "General investment" not in " ".join(labels)


def test_one_adult_shows_that_pension_and_all_savings(config: ConfigSet) -> None:
    """Check that a one-adult household shows that person's pension and all savings."""
    scenario = resolve_scenarios(config.household)[0]
    household = replace(scenario.household, members=scenario.household.members[:1])
    one = replace(scenario, household=household)
    result = run_simulation(one, config.market, n_paths=10, months=24, seed=7)
    outputs = {output.key: output for output in describe_outputs(result, one, config.market, 24)}
    member = result.members[0]
    name = one.household.members[0].name

    assert [
        output.label for output in outputs.values() if output.group is Group.PENSION_PERSON
    ] == [
        f"{name}: pension after tax",
        f"{name}: pension added after tax",
    ]
    assert outputs[member_output_key(member.member, "pension")].value == result.end_pension
    assert outputs[member_output_key(member.member, "savings_share")].value == result.end_liquid
    assert outputs[member_output_key(member.member, "equity_share")].value == result.end_home_equity
    assert outputs[member_output_key(member.member, "wealth")].value == member.end_wealth
    assert member.end_wealth == result.end_wealth_p50
    assert "Partner:" not in " ".join(output.label for output in outputs.values())


def test_side_by_side_shows_the_new_groups(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that Side by side shows the person and account groups after Typical outcome."""
    state = _state(config, runs)
    other = runs[1]
    pension_key = member_output_key("primary", "pension")
    base_pension = next(output for output in runs[0].outputs if output.key == pension_key)
    other_pension = next(output for output in other.outputs if output.key == pension_key)
    gap = compare.format_difference(other_pension, compare.difference(other_pension, base_pension))

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("Typical outcome in Dec 2034")
        await user.should_see("Typical pension after tax by person")
        await user.should_see("Typical savings, by account")
        await user.should_see("Typical wealth by person")
        await user.should_see("Primary earner: pension after tax")
        await user.should_see("Partner: share of savings")
        await user.should_see("Emergency cash")
        await user.should_see("ISA")
        await user.should_see("Other savings")
        await user.should_see(PENSION_PERSON_NOTE)
        await user.should_see(SAVINGS_ACCOUNT_NOTE)
        await user.should_see(WEALTH_PERSON_NOTE)
        await user.should_see("Where the wealth sits")
        await user.should_see(format_value(other_pension))
        await user.should_see(gap)
        page = " ".join(_texts(shell.results))
        assert page.index("Typical outcome in Dec 2034") < page.index(
            "Typical pension after tax by person"
        )
        assert page.index("Typical pension after tax by person") < page.index(
            "Typical savings, by account"
        )
        assert page.index("Typical savings, by account") < page.index("Typical wealth by person")
        assert page.index("Typical wealth by person") < page.index(
            "How far total wealth could swing"
        )
        share = next(
            output
            for output in other.outputs
            if output.key == member_output_key("primary", "savings_share")
        )
        note = share_note(share)
        assert note is not None
        await user.should_see(note)

        card = next(iter(user.find(marker=f"card:{other.name}").elements))
        texts = _texts(card)
        assert "Total wealth" in texts
        assert "Primary earner: pension after tax" not in texts
        assert "Emergency cash" not in texts
        user.find(marker=f"more:{other.name}").click()
        texts = _texts(card)
        assert "Primary earner: pension after tax" in texts
        assert "Partner: share of home equity" in texts
        assert "Partner: wealth added" in texts
        assert "Emergency cash" in texts
        pension_row = next(
            output for output in other.outputs if output.group is Group.PENSION_PERSON
        )
        assert group_heading(pension_row)[0] in texts

    _visit(state, check)


def test_breakdown_folds_in_the_table_and_inspect(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that one control opens the breakdown and that it stays open on redraw."""

    def one(user: User, marker: str) -> ui.element:
        return next(iter(user.find(marker=marker).elements))

    def folded(shell: Shell) -> bool:
        return any("hp-folded" in e.classes for e in shell.results.descendants())

    async def check(user: User, shell: Shell) -> None:
        assert folded(shell)
        user.find(marker="breakdown").click()
        assert not folded(shell)
        with user.client:
            shell.refresh_results()
        assert not folded(shell)

        user.find(marker=f"more:{runs[0].name}").click()
        assert not any(e.tag == "details" for e in one(user, f"card:{runs[0].name}").descendants())

        user.find(marker=f"inspect:{runs[0].name}").click()
        await user.should_see("Back to comparison")
        assert "open" not in one(user, "fold:inspect-breakdown").props
        assert "ISA" in _texts(one(user, "fold:inspect-breakdown"))
        user.find(marker="fold:inspect-breakdown").trigger("toggle", True)
        with user.client:
            shell.refresh_results()
        assert "open" in one(user, "fold:inspect-breakdown").props

    _visit(_state(config, runs), check)
