"""Tests for fixed and driver-linked growth."""

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
import yaml

from household_planner import growth as growth_module
from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    GROWTH_DRIVERS,
    ConfigError,
    EventSchema,
    GrowthSetting,
    check_starting_household,
    load_market_priors,
)
from household_planner.config_io import event_household_from_mapping, event_household_to_mapping
from household_planner.draws import DrawSource
from household_planner.engine import run_simulation
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, MonthContext, Phase, RunContext, Timing
from household_planner.events.scenario import current_jobs, load_scenarios
from household_planner.events.timeline import Timeline, resolve_scenario
from household_planner.growth import YearlyGrowth, around_level, growth_index
from household_planner.jurisdictions.uk import UKJurisdiction
from household_planner.ledger import (
    Growth,
    HouseholdState,
    Ledger,
    Mortgage,
    Outflow,
    channel_total,
)
from household_planner.macro import Inflation
from household_planner.spending import SavingsPotRun, Spending, SpendingItemRun
from tests.example_fixture import EARLIER_EXAMPLE

SCHEMA = EventSchema(EventConfig, Timing, REGISTRY.config_types())
HOUSEHOLD_PATH = EARLIER_EXAMPLE
SCENARIO = load_scenarios(HOUSEHOLD_PATH)[0]
PRIORS = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
UK = UKJurisdiction()
CPI = GrowthSetting("linked", 0.0)
N_PATHS = 3


def _inflation(month: int, yearly: float | np.ndarray = 0.03) -> Inflation:
    """Return constant yearly inflation for `month`."""
    annual = np.broadcast_to(np.asarray(yearly, dtype=float), (N_PATHS,)).copy()
    monthly = (1.0 + annual) ** (1.0 / 12.0) - 1.0
    return Inflation(annual, monthly, (1.0 + annual) ** ((month + 1) / 12.0))


def _event(event_id: str, **changes: Any) -> EventConfig:
    """Return an example event with changed settings."""
    (partner,) = current_jobs(SCENARIO.household)
    events = (*SCENARIO.events, replace(partner, id="partner_job"))
    event = next(e for e in events if e.id == event_id)
    return replace(event, config=replace(event.config, **changes))


def _run(event: EventConfig, months: int) -> tuple[list[Ledger], HouseholdState]:
    """Run one event under constant 3% inflation."""
    zero = np.zeros(N_PATHS)
    household = HouseholdState(
        N_PATHS, 0.0, {"primary": 0.0, "partner": 0.0}, Mortgage(zero, zero, zero, zero), 0.0
    )
    draws = DrawSource(7, N_PATHS)
    run = SimpleNamespace(household=household, priors=PRIORS, draws=draws, jurisdiction=UK)
    view = resolve_scenario((event,), 120, "Example", household.members, REGISTRY)
    timeline = Timeline(RunContext(view, N_PATHS, run), REGISTRY)
    ledgers = []
    for month in range(months):
        draws.set_month(month)
        ledger = Ledger()
        context = MonthContext(month, SimpleNamespace(ledger=ledger, inflation=_inflation(month)))
        for phase in Phase:
            timeline.step(phase, context)
        ledgers.append(ledger)
    return ledgers, household


def _spending(**changes: Any) -> tuple[Spending, DrawSource]:
    """Return the example household's spending with changed settings."""
    household = SCENARIO.household
    draws = DrawSource(7, N_PATHS)
    config = replace(household.spending, **changes)
    return Spending(config, household.estate_charge, PRIORS, draws, N_PATHS, False), draws


def _raw() -> dict[str, Any]:
    """Return the example household file as a mapping."""
    return yaml.safe_load(HOUSEHOLD_PATH.read_text(encoding="utf-8"))


def test_fixed_growth_example() -> None:
    """Check that a fixed 3% raise turns a £50,000 salary into £51,500 after a year."""
    raises = YearlyGrowth(GrowthSetting("fixed", 0.03), DrawSource(1, N_PATHS), "pay")
    salary = np.full(N_PATHS, 50_000.0)
    for month in range(13):
        salary *= raises.step(month, _inflation(month))
        if month == 11:
            np.testing.assert_allclose(salary, 50_000.0)
    np.testing.assert_allclose(salary, 51_500.0)


def test_set_amount_stays_unchanged() -> None:
    """Check that fixed growth of 0% keeps an amount at its set value."""
    assert growth_index(GrowthSetting("fixed", 0.0), 119, _inflation(119)) == 1.0


def test_linked_raise_example() -> None:
    """Check that CPI plus 1% raises £50,000 to £52,000 when CPI was 3%."""
    raises = YearlyGrowth(GrowthSetting("linked", 0.01), DrawSource(1, N_PATHS), "pay")
    factors = [raises.step(month, _inflation(month)) for month in range(25)]

    np.testing.assert_allclose(50_000.0 * factors[12], 52_000.0)
    np.testing.assert_allclose(factors[24], 1.04)
    assert all(factor == 1.0 for i, factor in enumerate(factors) if i not in (12, 24))


def test_linked_spending_example() -> None:
    """Check that £1,000 of spending following CPI minus 1% is £1,020 after a year of 3% CPI."""
    index = growth_index(GrowthSetting("linked", -0.01), 11, _inflation(11))
    np.testing.assert_allclose(1_000.0 * index, 1_020.0)


def test_linked_growth_follows_each_path() -> None:
    """Check that each path uses its own driver path."""
    rates = np.array([0.01, 0.02, 0.05])
    np.testing.assert_allclose(growth_index(CPI, 11, _inflation(11, rates)), 1.0 + rates)


def test_later_drivers_can_be_added(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that every listed driver has a reader and a new driver needs only a reader."""
    assert tuple(growth_module.DRIVERS) == GROWTH_DRIVERS
    other = _inflation(11, 0.10)
    monkeypatch.setitem(growth_module.DRIVERS, "other", lambda _: other)

    np.testing.assert_allclose(growth_index(GrowthSetting("linked", 0.0, "other"), 11, None), 1.1)


def test_variation_is_off_by_default_and_stays_around_the_level() -> None:
    """Check that spending variation is off unless set and does not drift."""
    draws = DrawSource(3, 2_000)
    assert around_level(1_000.0, CPI, draws, "x") == 1_000.0

    varied = replace(CPI, variation_std=0.1)
    means = []
    for month in range(24):
        draws.set_month(month)
        means.append(float(np.mean(around_level(1_000.0, varied, draws, "x"))))
    assert np.mean(means) == pytest.approx(1_000.0, abs=2.0)


def test_raise_variation_adds_to_the_raise() -> None:
    """Check that raise variation is added to the yearly raise."""
    draws = DrawSource(5, N_PATHS)
    raises = YearlyGrowth(GrowthSetting("fixed", 0.03, variation_std=0.02), draws, "pay")
    expected = 1.03 + DrawSource(5, N_PATHS).normal("pay", 0.0, 0.02)

    np.testing.assert_allclose(raises.step(12, _inflation(12)), expected)


def test_household_spending_uses_growth_settings() -> None:
    """Check living costs, fixed bills, discretionary spending, and one-off costs."""
    fixed = GrowthSetting("fixed", 0.02)
    spending, draws = _spending(
        living_growth=CPI,
        fixed_bills_growth=GrowthSetting("linked", 0.01),
        discretionary_growth=fixed,
        shock_growth=CPI,
    )
    draws.set_month(11)
    inflation = _inflation(11)

    np.testing.assert_allclose(spending.living(inflation), 1_080.30 * 1.03)
    np.testing.assert_allclose(spending.fixed_bills(inflation), 533.87 * 1.04)
    np.testing.assert_allclose(spending.discretionary(inflation), 655.63 * 1.02)
    np.testing.assert_allclose(spending.shock(inflation), 0.1 / 12.0 * 2_000.0 * 1.03)


def test_living_variation_keeps_the_level() -> None:
    """Check that one month's living variation does not carry into the next."""
    spending, draws = _spending(living_growth=replace(CPI, variation_std=0.1))
    reference = DrawSource(7, N_PATHS)
    for month in range(2):
        draws.set_month(month)
        reference.set_month(month)
        noise = reference.normal("spending.living", 0.0, 0.1)
        inflation = _inflation(month)
        expected = 1_080.30 * inflation.cumulative * (1.0 + noise)
        np.testing.assert_allclose(spending.living(inflation), expected)


def test_varied_one_off_costs_scale_the_random_draws() -> None:
    """Check that one-off variation scales the random one-off costs."""
    plain, plain_draws = _spending(shock_annual_probability=12.0)
    grown, draws = _spending(
        shock_annual_probability=12.0, shock_growth=replace(CPI, variation_std=1.0)
    )
    plain_draws.set_month(11)
    draws.set_month(11)

    np.testing.assert_allclose(grown.shock(_inflation(11)), plain.shock() * 1.03)


@pytest.mark.parametrize("event_id", ["primary_job", "partner_job"])
def test_jobs_use_growth_and_pay_the_target_bonus(event_id: str) -> None:
    """Check that both pay rules grow pay and pay the bonus at target."""
    event = _event(event_id, growth=GrowthSetting("linked", 0.01), rsu_total_usd=0.0)
    config = event.config
    ledgers, _ = _run(event, 13)

    def net(salary: float) -> np.ndarray:
        gross = np.full(N_PATHS, salary)
        yearly, _ = UK.net_pay(gross, config.employee_pension_pct, 0.0, config.salary_sacrifice)
        return yearly / 12.0

    member = config.member
    np.testing.assert_allclose(
        channel_total(ledgers[12].net_income, member), net(config.base_salary_gbp * 1.04)
    )
    bonus = channel_total(ledgers[3].net_income, member) - net(config.base_salary_gbp)
    gross = np.full(N_PATHS, config.base_salary_gbp)
    extra = gross * config.bonus_target_pct
    if config.pay_rules == "full":
        _, paid = UK.net_pay(gross, config.employee_pension_pct, 0.0, config.salary_sacrifice)
        before, _ = UK.net_pay(gross, 0.0, paid, config.salary_sacrifice)
        after, _ = UK.net_pay(gross + extra, 0.0, paid, config.salary_sacrifice)
        expected = after - before
    else:
        expected = extra * 0.6
    np.testing.assert_allclose(bonus, expected)


def test_bonus_variation_can_be_switched() -> None:
    """Check that `bonus_variation` overrides the default."""
    on, _ = _run(_event("partner_job", growth=CPI, bonus_variation=True), 4)
    off, _ = _run(_event("partner_job", bonus_variation=False), 4)

    assert np.ptp(channel_total(on[3].net_income, "partner")) > 0.0
    assert np.ptp(channel_total(off[3].net_income, "partner")) == 0.0


def test_childcare_uses_growth_since_the_start() -> None:
    """Check that childcare fees grow from the start of the simulation."""
    ledgers, _ = _run(_event("child_1", growth=GrowthSetting("fixed", 0.05)), 25)

    cost = channel_total(ledgers[24].outflow, Outflow.CHILD)
    np.testing.assert_allclose(cost, 644.89 * 1.05 ** (25 / 12))


def test_spending_goals_use_growth() -> None:
    """Check that spending items and savings pots grow their monthly amount."""
    household = SCENARIO.household
    items = tuple(
        replace(item, growth=CPI) if item.id == "gifts" else replace(item, monthly_gbp=0.0)
        for item in household.spending.items
    )
    pots = tuple(
        replace(pot, growth=CPI) if pot.id == "savings_pot" else pot
        for pot in household.savings_pots
    )
    draws = DrawSource(7, N_PATHS)
    draws.set_month(11)
    item = next(entry for entry in items if entry.id == "gifts")
    pot = next(entry for entry in pots if entry.id == "savings_pot")
    zero = np.zeros(N_PATHS)
    state = HouseholdState(
        N_PATHS, 0.0, {"primary": 0.0, "partner": 0.0}, Mortgage(zero, zero, zero, zero), 0.0
    )
    account = state.declare_account(
        "spending_goal:savings_pot", Growth.NONE, liquid=True, cap=pot.target_gbp
    )
    ledger = Ledger()
    context = MonthContext(11, SimpleNamespace(ledger=ledger, inflation=_inflation(11)))
    SpendingItemRun(item, draws).step(Phase.SPENDING, context)
    SavingsPotRun(pot, account, draws).step(Phase.SAVING, context)

    np.testing.assert_allclose(channel_total(ledger.outflow, Outflow.OUTFLOW_GOALS), 21.8669)
    np.testing.assert_allclose(
        channel_total(ledger.surplus_saving, "spending_goal:savings_pot"), 515.0
    )


def test_growth_settings_round_trip() -> None:
    """Check that growth settings load from a file and export unchanged."""
    raw = _raw()
    raw["spending"]["living_growth"] = {"mode": "linked", "driver": "cpi", "rate": 0.01}
    job = raw["scenarios"][0]["events"][0]["config"]
    job["growth"] = {"mode": "fixed", "rate": 0.03, "variation_std": 0.01}
    job["bonus_variation"] = True

    loaded = event_household_from_mapping(raw, SCHEMA)

    assert loaded.household.spending.living_growth == GrowthSetting("linked", 0.01)
    assert loaded.scenarios[0].events[0].config.growth == GrowthSetting("fixed", 0.03, "cpi", 0.01)
    assert event_household_from_mapping(event_household_to_mapping(loaded), SCHEMA) == loaded


@pytest.mark.parametrize(
    ("changes", "key"),
    [
        ({"mode": "other"}, "mode"),
        ({"rate": -1.0}, "rate"),
        ({"driver": "rpi"}, "driver"),
        ({"variation_std": -0.1}, "variation_std"),
    ],
)
def test_invalid_growth_settings_are_located(changes: dict[str, Any], key: str) -> None:
    """Check that invalid growth settings name their location."""
    raw = _raw()
    raw["spending"]["living_growth"] = {"mode": "linked", "rate": 0.0} | changes
    with pytest.raises(ConfigError) as caught:
        event_household_from_mapping(raw, SCHEMA)
    assert caught.value.key == f"spending.living_growth.{key}"

    invalid = replace(CPI, **changes)
    for event_id in ("primary_job", "child_1"):
        with pytest.raises(ConfigError) as caught:
            replace(SCENARIO, events=(_event(event_id, growth=invalid),)).view(120)
        assert (caught.value.event_id, caught.value.key) == (event_id, f"config.growth.{key}")
    items = tuple(
        replace(item, growth=invalid) if item.id == "gifts" else item
        for item in SCENARIO.household.spending.items
    )
    household = replace(
        SCENARIO.household, spending=replace(SCENARIO.household.spending, items=items)
    )
    with pytest.raises(ConfigError) as caught:
        check_starting_household(household, "household", SCENARIO.name)
    gifts = next(i for i, item in enumerate(items) if item.id == "gifts")
    assert caught.value.key == f"spending.items[{gifts}].growth.{key}"


def test_engine_runs_with_growth_settings() -> None:
    """Check that a full run accepts growth on every item."""
    spending = replace(
        SCENARIO.household.spending,
        living_growth=CPI,
        fixed_bills_growth=CPI,
        discretionary_growth=CPI,
        shock_growth=CPI,
    )
    events = tuple(
        replace(e, config=replace(e.config, growth=CPI)) if hasattr(e.config, "growth") else e
        for e in SCENARIO.events
    )
    scenario = replace(
        SCENARIO, household=replace(SCENARIO.household, spending=spending), events=events
    )

    result = run_simulation(scenario, PRIORS, n_paths=20, months=36)
    assert np.isfinite(result.end_wealth_p50)
