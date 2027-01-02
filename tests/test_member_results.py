"""Tests for each member's pension and wealth, and for the savings breakdown."""

import dataclasses

import numpy as np
import pytest
import yaml

from household_planner.comparison import compare_results, member_results, per_path_results
from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    EventHousehold,
    load_market_priors,
)
from household_planner.config_io import event_household_from_mapping, event_household_to_mapping
from household_planner.engine import run_simulation
from household_planner.events.scenario import ResolvedScenario, load_scenarios
from household_planner.household_sheet import SCHEMA
from household_planner.ledger import HouseholdState, Mortgage
from household_planner.result import SimulationResult, member_pension_metric
from household_planner.trace import MonthTrace, pension_key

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
    starts = {member.id: member.pension_gbp * 0.85 for member in SCENARIO.household.members}

    assert [member.member for member in result.members] == list(SCENARIO.members)
    assert result.savings is not None
    assert result.savings.emergency_cash >= 0
    assert result.savings.isa >= 0
    assert result.savings.other_savings >= 0
    for member in result.members:
        assert member.pension_added == member.end_pension - round(starts[member.member])
        mortgage = SCENARIO.household.mortgage
        assert mortgage is not None
        start_equity = mortgage.purchase_price_gbp - mortgage.current_balance_gbp
        start_wealth = starts[member.member] + (
            SCENARIO.household.starting_balances.cash_gbp
            + SCENARIO.household.starting_balances.isa_gbp
            + start_equity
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
    start = scenario.household.members[0].pension_gbp * 0.85

    assert len(result.members) == 1
    assert member.member == scenario.members[0]
    assert member.end_pension == result.end_pension
    assert member.savings_share == result.end_liquid
    assert member.equity_share == result.end_home_equity
    assert member.end_wealth == result.end_wealth_p50
    assert member.pension_added == member.end_pension - round(start)
    assert result.monthly is not None
    assert result.monthly[member_pension_metric(member.member)].p50[-1] == member.end_pension


def _equity_state(home_value: float, balance: float, *, owns_home: bool = True) -> HouseholdState:
    """Return a one-path, two-adult household with invented home and pension balances."""
    mortgage = Mortgage(
        balance=np.array([balance]),
        rate=np.array([0.045]),
        remaining_months=np.array([300.0]),
        payment=np.array([1_778.66]),
    )
    return HouseholdState(
        1,
        cash=0.0,
        pensions={"primary": 100_000.0, "partner": 40_000.0},
        mortgage=mortgage,
        home_value=home_value,
        owns_home=owns_home,
    )


def test_adults_split_home_equity_equally() -> None:
    """Check that each adult receives an equal share of home equity, including negative equity."""
    positive = member_results(
        _equity_state(400_000.0, 320_000.0),
        np.ones(1),
        {"primary": 100_000.0, "partner": 40_000.0},
        0.0,
        80_000.0,
    )
    negative = member_results(
        _equity_state(300_000.0, 320_000.0),
        np.ones(1),
        {"primary": 100_000.0, "partner": 40_000.0},
        0.0,
        -20_000.0,
    )
    rent = member_results(
        _equity_state(400_000.0, 320_000.0, owns_home=False),
        np.ones(1),
        {"primary": 100_000.0, "partner": 40_000.0},
        0.0,
        0.0,
    )

    assert [member.end_wealth for member in positive] == [140_000, 80_000]
    assert [member.equity_share for member in positive] == [40_000, 40_000]
    assert [member.end_wealth for member in negative] == [90_000, 30_000]
    assert [member.equity_share for member in negative] == [-10_000, -10_000]
    assert [member.end_wealth for member in rent] == [100_000, 40_000]
    assert [member.equity_share for member in rent] == [0, 0]
    assert [member.wealth_added for member in positive] == [0, 0]


def _taxed_state(
    pensions: dict[str, float],
    cash: float = 0.0,
    equity: float = 0.0,
    rate: float = 0.15,
) -> HouseholdState:
    """Return a one-path household whose pensions are reported after `rate`."""
    state = HouseholdState(
        1, cash, pensions, Mortgage.absent(1), home_value=equity, owns_home=equity > 0
    )
    state.pension_tax_rate = rate
    return state


def _wealth(state: HouseholdState) -> float:
    return float(per_path_results(state, np.ones(1), 7, 12).total_wealth[0])


def _load(**extra: float) -> EventHousehold:
    raw = yaml.safe_load((DEFAULT_CONFIG_FOLDER / "example_household.yaml").read_text())
    return event_household_from_mapping(raw | extra, SCHEMA)


def _with_rate(rate: float) -> ResolvedScenario:
    household = dataclasses.replace(SCENARIO.household, pension_tax_rate=rate)
    return dataclasses.replace(SCENARIO, household=household)


def test_pension_tax_rate_defaults_to_15_percent_and_round_trips() -> None:
    """Check the default, the export of another rate, and the allowed range."""
    assert _load().household.pension_tax_rate == 0.15
    assert "pension_tax_rate" not in event_household_to_mapping(_load())
    for rate in (0.0, 0.3, 1.0):
        exported = event_household_to_mapping(_load(pension_tax_rate=rate))
        assert event_household_from_mapping(exported, SCHEMA).household.pension_tax_rate == rate
    for rate in (-0.01, 1.01):
        with pytest.raises(ConfigError, match="pension_tax_rate: must be between 0 and 1"):
            _load(pension_tax_rate=rate)


@pytest.mark.parametrize(
    ("balance", "rate", "reported"),
    [
        (60_000.0, 0.15, 51_000.0),
        (200_000.0, 0.30, 140_000.0),
        (10_000.0, 0.15, 8_500.0),
        (10_000.0, 0.42, 5_800.0),
    ],
)
def test_reported_pension_examples(balance: float, rate: float, reported: float) -> None:
    """Check the worked examples, including the break-even with cash taxed at 42%."""
    state = _taxed_state({"primary": balance}, rate=rate)

    assert state.reported_pension()[0] == pytest.approx(reported)
    assert state.total_pension()[0] == balance


@pytest.mark.parametrize(("rate", "wealth"), [(0.15, 420_000.0), (0.0, 450_000.0)])
def test_total_wealth_uses_the_reported_pension(rate: float, wealth: float) -> None:
    """Check total wealth with and without pension tax."""
    state = _taxed_state({"primary": 200_000.0}, cash=100_000.0, equity=150_000.0, rate=rate)

    assert _wealth(state) == pytest.approx(wealth)


def test_each_person_uses_the_reported_pension() -> None:
    """Check each person's wealth and pension added after tax."""
    pensions = {"primary": 200_000.0, "partner": 100_000.0}
    state = _taxed_state(pensions, cash=100_000.0)
    members = member_results(state, np.ones(1), pensions, 100_000.0, 0.0)

    assert [member.end_wealth for member in members] == [220_000, 135_000]
    assert _wealth(state) == pytest.approx(355_000.0)
    assert [member.wealth_added for member in members] == [0, 0]

    grown = _taxed_state({"primary": 140_000.0})
    (member,) = member_results(grown, np.ones(1), {"primary": 100_000.0}, 0.0, 0.0)
    assert member.pension_added == 34_000
    assert member.wealth_added == 34_000


@pytest.mark.parametrize(("rate", "lead"), [(0.0, 2_000.0), (0.15, 200.0), (0.30, -1_600.0)])
def test_pension_tax_can_change_the_ranking(rate: float, lead: float) -> None:
    """Check that a higher rate moves the gap against the scenario with more pension."""
    x = _taxed_state({"primary": 100_000.0}, cash=100_000.0, rate=rate)
    y = _taxed_state({"primary": 88_000.0}, cash=110_000.0, rate=rate)

    assert _wealth(x) - _wealth(y) == pytest.approx(lead)


def test_every_view_reports_pensions_after_tax() -> None:
    """Check that summary, per-path, monthly, and per-person results agree."""
    traces: list[MonthTrace] = []
    taxed = run_simulation(
        SCENARIO,
        MARKET,
        n_paths=21,
        months=24,
        seed=7,
        monthly=True,
        per_path=True,
        trace=traces.append,
    )
    full = run_simulation(
        _with_rate(0.0), MARKET, n_paths=21, months=24, seed=7, monthly=True, per_path=True
    )
    assert taxed.per_path is not None and full.per_path is not None
    assert taxed.monthly is not None and full.monthly is not None
    last = traces[-1]
    traced = sum(last.closing[pension_key(m)] for m in SCENARIO.members) / last.cpi_cum

    np.testing.assert_allclose(full.per_path.pension, traced)
    np.testing.assert_allclose(taxed.per_path.pension, 0.85 * traced)
    gap = compare_results(taxed, full)["total_wealth"].values
    np.testing.assert_allclose(gap, -0.15 * traced, atol=1e-6)
    for name in ("accessible_savings", "home_equity", "child_savings", "low_cash", "unpaid"):
        np.testing.assert_array_equal(getattr(taxed.per_path, name), getattr(full.per_path, name))
    assert taxed.monthly["pension_contributions"] == full.monthly["pension_contributions"]

    assert taxed.end_pension == round(float(np.median(taxed.per_path.pension)))
    assert taxed.end_wealth_p50 == round(float(np.median(taxed.per_path.total_wealth)))
    assert taxed.monthly["pension"].p50[-1] == taxed.end_pension
    assert taxed.monthly["total_wealth"].p50[-1] == taxed.end_wealth_p50
    for member, before in zip(taxed.members, full.members, strict=True):
        assert member.end_pension == pytest.approx(0.85 * before.end_pension, abs=1)
        monthly = taxed.monthly[member_pension_metric(member.member)]
        assert monthly.p50[-1] == member.end_pension
