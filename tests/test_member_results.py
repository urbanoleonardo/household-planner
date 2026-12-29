"""Tests for each member's pension and wealth, and for the savings breakdown."""

import dataclasses

from household_planner.config import DEFAULT_CONFIG_FOLDER, load_market_priors
from household_planner.engine import run_simulation
from household_planner.events.scenario import ResolvedScenario, load_scenarios
from household_planner.result import SimulationResult, member_pension_metric

SCENARIOS = load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")
SCENARIO = SCENARIOS[0]
MARKET = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")


def _run(
    scenario: ResolvedScenario = SCENARIO, n_paths: int = 40, months: int = 24, seed: int = 7
) -> SimulationResult:
    return run_simulation(scenario, MARKET, n_paths=n_paths, months=months, seed=seed, monthly=True)


def _one_adult() -> ResolvedScenario:
    """Return the example scenario with only the first adult."""
    household = dataclasses.replace(SCENARIO.household, members=SCENARIO.household.members[:1])
    return dataclasses.replace(SCENARIO, household=household)


def test_run_returns_each_member_and_each_savings_account() -> None:
    """Check that a two-adult run reports each pension and each savings account."""
    result = _run()
    starts = {member.id: member.pension_gbp for member in SCENARIO.household.members}

    assert [member.member for member in result.members] == list(SCENARIO.members)
    assert result.savings is not None
    assert result.savings.emergency_cash >= 0
    assert result.savings.isa >= 0
    assert result.savings.other_savings >= 0
    for member in result.members:
        assert member.pension_added == member.end_pension - round(starts[member.member])
        start_wealth = starts[member.member] + (
            SCENARIO.household.starting_balances.cash_gbp
            + SCENARIO.household.starting_balances.isa_gbp
        ) / len(SCENARIO.members)
        assert member.wealth_added == member.end_wealth - round(start_wealth)
        monthly = result.monthly[member_pension_metric(member.member)]
        assert monthly.p50[-1] == member.end_pension


def test_household_totals_stay_the_combined_figures() -> None:
    """Check that reporting each part leaves the household totals unchanged."""
    plain = run_simulation(SCENARIO, MARKET, n_paths=40, months=24, seed=7)
    detailed = _run()

    assert plain.end_liquid == detailed.end_liquid
    assert plain.end_pension == detailed.end_pension
    assert plain.end_wealth_p50 == detailed.end_wealth_p50
    assert plain.end_child_savings == detailed.end_child_savings
    assert dataclasses.replace(detailed, monthly=None) == plain


def test_one_adult_keeps_that_pension_and_all_savings() -> None:
    """Check that a one-adult household reports that person's pension and all savings."""
    scenario = _one_adult()
    result = _run(scenario)
    member = result.members[0]
    start = scenario.household.members[0].pension_gbp

    assert len(result.members) == 1
    assert member.member == scenario.members[0]
    assert member.end_pension == result.end_pension
    assert member.savings_share == result.end_liquid
    assert member.end_wealth == result.end_wealth_p50
    assert member.pension_added == member.end_pension - round(start)
    assert result.monthly is not None
    assert result.monthly[member_pension_metric(member.member)].p50[-1] == member.end_pension
