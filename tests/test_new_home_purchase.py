"""Tests for buying a new home and for the New home amount basis."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
import yaml

from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    EmergencyFundConfig,
    EventSchema,
    RentConfig,
    load_event_household,
    load_market_priors,
)
from household_planner.config_io import event_household_to_mapping
from household_planner.engine import run_simulation
from household_planner.events import REGISTRY, housing
from household_planner.events.base import EventConfig, MonthContext, Phase, RunContext, Timing
from household_planner.events.housing import (
    NewHomeConfig,
    NewHomeInstance,
    purchase_loan,
    scaled_amount,
)
from household_planner.events.scenario import ResolvedScenario, load_scenarios
from household_planner.events.timeline import resolve_scenario
from household_planner.growth import carry_forward_factor
from household_planner.jurisdictions.uk import UKJurisdiction
from household_planner.ledger import ISA, Growth, HouseholdState, Ledger, Mortgage
from household_planner.macro import Inflation
from household_planner.result import SimulationResult
from household_planner.stress_cases import with_job_loss
from household_planner.tax_and_mortgage import (
    loan_for_payment,
    ltv_rate_spread,
    monthly_pmt,
    solve_max_house,
)
from household_planner.trace import MonthTrace
from tests.example_fixture import EARLIER_EXAMPLE

N_PATHS = 1
PRIORS = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
UK = UKJurisdiction()
SCHEMA = EventSchema(EventConfig, Timing, REGISTRY.config_types())
GOAL = NewHomeConfig(
    price_gbp=335_551.0,
    contingency_gbp=15_000.0,
    max_monthly_mortgage_gbp=2_500.0,
    mortgage_term_months=300,
    move_fees_gbp=8_000.0,
    earlier_checks=(72,),
    amount_basis="today",
)


def _inflation(month: int, yearly: float = 0.03) -> Inflation:
    """Return constant yearly inflation for `month`."""
    annual = np.full(N_PATHS, yearly)
    monthly = (1.0 + annual) ** (1.0 / 12.0) - 1.0
    return Inflation(annual, monthly, (1.0 + annual) ** ((month + 1) / 12.0))


def _example_raw() -> dict[str, Any]:
    """Return the example household file as a plain mapping."""
    path = EARLIER_EXAMPLE
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_scaled_new_home_amounts_follow_the_note() -> None:
    """Check the CPI-scaled New home amounts at month 108."""
    month_108 = _inflation(108)

    assert carry_forward_factor(month_108)[0] == pytest.approx(1.03**9)
    assert scaled_amount(2_500.0, "today", month_108)[0] == pytest.approx(3_261.93, abs=0.01)
    assert scaled_amount(8_000.0, "today", month_108)[0] == pytest.approx(10_438.19, abs=0.01)
    assert scaled_amount(15_000.0, "today", month_108)[0] == pytest.approx(19_571.60, abs=0.01)
    assert scaled_amount(25_000.0, "today", month_108)[0] == pytest.approx(32_619.33, abs=0.01)
    assert scaled_amount(335_551.0, "start_month", month_108)[0] == pytest.approx(335_551.0)


def test_future_amounts_new_home_examples() -> None:
    """Check the New home worked examples in the future-amounts note."""
    month_60 = _inflation(60)

    assert scaled_amount(2_500.0, "today", month_60)[0] == pytest.approx(2_898.19, abs=0.01)
    assert scaled_amount(8_000.0, "today", month_60)[0] == pytest.approx(9_274.19, abs=0.01)
    assert scaled_amount(15_000.0, "today", month_60)[0] == pytest.approx(17_389.11, abs=0.01)


def _write(path: Path, raw: dict[str, Any]) -> Path:
    """Write a household mapping and return its path."""
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return path


def test_missing_price_is_rejected(tmp_path: Path) -> None:
    """Check that a New home with no price is rejected before the run."""
    raw = _example_raw()
    home = next(event for event in raw["shared_events"] if event["type"] == "new_home")
    del home["config"]["price_gbp"]

    with pytest.raises(ConfigError, match="event 'home', config.price_gbp: missing required key"):
        load_event_household(_write(tmp_path / "household.yaml", raw), SCHEMA)


def test_missing_amount_basis_is_today(tmp_path: Path) -> None:
    """Check that a New home without amount_basis treats amounts as start-month money."""
    raw = _example_raw()
    home = next(event for event in raw["shared_events"] if event["type"] == "new_home")
    home["config"].pop("amount_basis")
    loaded = load_event_household(_write(tmp_path / "household.yaml", raw), SCHEMA)
    event = next(item for item in loaded.shared_events if item.type == "new_home")

    assert event.config.amount_basis == "today"
    written = event_household_to_mapping(loaded)
    exported = next(item for item in written["shared_events"] if item["type"] == "new_home")
    assert exported["config"]["amount_basis"] == "today"


def test_named_start_month_basis_keeps_the_entered_price(tmp_path: Path) -> None:
    """Check that a New home that names start_month keeps the entered purchase price."""
    raw = _example_raw()
    home = next(event for event in raw["shared_events"] if event["type"] == "new_home")
    home["config"]["amount_basis"] = "start_month"
    loaded = load_event_household(_write(tmp_path / "household.yaml", raw), SCHEMA)
    event = next(item for item in loaded.shared_events if item.type == "new_home")

    assert event.config.amount_basis == "start_month"
    assert scaled_amount(event.config.price_gbp, event.config.amount_basis, _inflation(108))[
        0
    ] == pytest.approx(335_551.0)


def test_example_price_is_the_published_mover_average() -> None:
    """Check that the synthetic example uses the published mover price in today's money."""
    home = next(
        event for event in load_scenarios(EARLIER_EXAMPLE)[0].events if event.type == "new_home"
    )

    assert home.config.price_gbp == 335_551.0
    assert home.config.amount_basis == "today"


def _owner_state() -> HouseholdState:
    """Return the owner-purchase household after the sale has been valued."""
    mortgage = Mortgage(
        balance=np.full(N_PATHS, 280_000.0),
        rate=np.full(N_PATHS, 0.04),
        remaining_months=np.full(N_PATHS, 200.0),
        payment=np.full(N_PATHS, 1_500.0),
    )
    state = HouseholdState(N_PATHS, 4_000.0, {"primary": 0.0}, mortgage, 520_000.0)
    state.declare_account(ISA, Growth.ISA, liquid=True, balance=15_000.0)
    state.declare_account("savings_pot", Growth.NONE, liquid=True, balance=6_000.0)
    state.declare_account("ltv_pot", Growth.CASH_ISA, liquid=True, balance=8_000.0, before=ISA)
    return state


def _rent_state(cash: float, pot: float, isa: float) -> HouseholdState:
    """Return a rent household with the given accessible savings."""
    state = HouseholdState(
        N_PATHS, cash, {"primary": 0.0}, Mortgage.absent(N_PATHS), 0.0, owns_home=False
    )
    state.declare_account("savings_pot", Growth.NONE, liquid=True, balance=pot)
    state.declare_account(ISA, Growth.ISA, liquid=True, balance=isa)
    return state


class _Supplied:
    """A supplied mortgage-rate path used by the worked examples."""

    def __init__(self, rate: float, n_paths: int) -> None:
        self._rate = rate
        self._n_paths = n_paths

    def __contains__(self, key: object) -> bool:
        return key == "mortgage_rate"

    def now(self, name: str) -> np.ndarray:
        return np.full(self._n_paths, self._rate)

    def require(self, *args: object, **kwargs: object) -> None:
        return None


_PATCHES: list[pytest.MonkeyPatch] = []


@pytest.fixture(autouse=True)
def _patches() -> Any:
    """Undo the worked-example bands after each test."""
    with pytest.MonkeyPatch.context() as patch:
        _PATCHES.append(patch)
        yield
        _PATCHES.pop()


def _run_for(state: HouseholdState, rate: float = 0.048) -> SimpleNamespace:
    """Return a run whose market mortgage rate is `rate`."""
    # The worked examples add the spreads of `ltv_rate_spread` to the 85% rate.
    _PATCHES[-1].setattr(housing, "FITTED_NEW_HOME_LTV", 0.85)
    _PATCHES[-1].setattr(housing, "FITTED_BANDS", (0.60, 0.75, 0.85, 0.90, 1.0))
    priors = SimpleNamespace(mortgage_rate_bounds=(-1.0, 1.0))
    macro = SimpleNamespace(
        supplied_paths=_Supplied(rate, state.n_paths),
        interest_rates=SimpleNamespace(mortgage_rate=ltv_rate_spread),
        market_paths=None,
        processes={},
    )
    return SimpleNamespace(
        household=state,
        draws=SimpleNamespace(),
        priors=priors,
        macro=macro,
        jurisdiction=UK,
        emergency=EmergencyFundConfig(25_000.0, 25_000.0, 0, 3_000.0),
        reports={},
    )


def _buy(state: HouseholdState, config: NewHomeConfig, rate: float = 0.048) -> NewHomeInstance:
    """Bind a New home without lending limits that starts in month 0 and buy it."""
    config = replace(config, max_loan_to_income=None, max_ltv=1.0)
    event = EventConfig("home", "new_home", "Home", Timing(0, None), config)
    view = resolve_scenario((event,), 12, "Example", ("primary",), REGISTRY)
    run = _run_for(state, rate)
    instance = NewHomeInstance(
        view.events[0],
        RunContext(view, state.n_paths, run),
    )
    inflation = Inflation(np.zeros(state.n_paths), np.zeros(state.n_paths), np.ones(state.n_paths))
    instance.step(
        Phase.PLANS, MonthContext(0, SimpleNamespace(ledger=Ledger(), inflation=inflation))
    )
    return instance


def test_owner_purchase_worked_example() -> None:
    """Check the owner purchase, band boundary, sale, and remortgage pot."""
    state = _owner_state()
    config = NewHomeConfig(
        price_gbp=650_000.0,
        contingency_gbp=18_000.0,
        max_monthly_mortgage_gbp=3_200.0,
        mortgage_term_months=300,
        move_fees_gbp=9_000.0,
        earlier_checks=(),
        selling_cost_rate=0.10,
        amount_basis="start_month",
    )
    run = _run_for(state)
    loan, rate = purchase_loan(np.full(N_PATHS, 650_000.0), np.full(N_PATHS, 3_200.0), 300, run)

    assert loan[0] == pytest.approx(552_500.0, abs=0.01)
    assert rate[0] == pytest.approx(0.048, abs=1e-9)
    assert monthly_pmt(loan, rate, np.full(N_PATHS, 300.0))[0] == pytest.approx(3_165.81, abs=0.01)

    _buy(state, config)

    assert state.cash[0] == pytest.approx(63_000.0, abs=0.05)
    assert state.account("savings_pot").balance[0] == pytest.approx(6_000.0)
    assert state.account(ISA).balance[0] == pytest.approx(15_000.0)
    assert state.account("ltv_pot").balance[0] == pytest.approx(8_000.0)
    assert state.home_value[0] == pytest.approx(650_000.0)
    assert state.mortgage.balance[0] == pytest.approx(552_500.0, abs=0.01)
    assert state.home_equity()[0] == pytest.approx(97_500.0, abs=0.01)
    equity_before = 520_000.0 - 280_000.0
    wealth_before = 4_000.0 + 6_000.0 + 15_000.0 + 8_000.0 + equity_before
    wealth_after = (
        state.cash[0]
        + state.account("savings_pot").balance[0]
        + state.account(ISA).balance[0]
        + state.account("ltv_pot").balance[0]
        + state.home_equity()[0]
    )
    assert wealth_before - wealth_after == pytest.approx(83_500.0, abs=0.05)


def test_rent_purchase_worked_example() -> None:
    """Check the rent purchase, deposit funding, and stopped rent."""
    state = _rent_state(80_000.0, 20_000.0, 50_000.0)
    config = NewHomeConfig(
        price_gbp=500_000.0,
        contingency_gbp=15_000.0,
        max_monthly_mortgage_gbp=2_500.0,
        mortgage_term_months=300,
        move_fees_gbp=8_000.0,
        earlier_checks=(),
        amount_basis="start_month",
    )
    run = _run_for(state)
    loan, rate = purchase_loan(np.full(N_PATHS, 500_000.0), np.full(N_PATHS, 2_500.0), 300, run)

    assert loan[0] == pytest.approx(429_789.12, abs=0.02)
    assert rate[0] == pytest.approx(0.0495, abs=1e-9)

    _buy(state, config)

    assert state.owns_home[0]
    assert state.cash[0] == pytest.approx(0.0, abs=0.05)
    assert state.account("savings_pot").balance[0] == pytest.approx(6_789.12, abs=0.05)
    assert state.account(ISA).balance[0] == pytest.approx(50_000.0)
    assert state.home_equity()[0] == pytest.approx(70_210.88, abs=0.05)
    wealth_before = 80_000.0 + 20_000.0 + 50_000.0
    wealth_after = (
        state.cash[0]
        + state.account("savings_pot").balance[0]
        + state.account(ISA).balance[0]
        + state.home_equity()[0]
    )
    assert wealth_before - wealth_after == pytest.approx(23_000.0, abs=0.05)


def test_cannot_afford_stays_in_the_rented_home() -> None:
    """Check that a path that cannot keep the reserve stays in the rented home."""
    state = _rent_state(20_000.0, 4_000.0, 10_000.0)
    config = NewHomeConfig(
        price_gbp=500_000.0,
        contingency_gbp=15_000.0,
        max_monthly_mortgage_gbp=2_500.0,
        mortgage_term_months=300,
        move_fees_gbp=8_000.0,
        earlier_checks=(),
        amount_basis="start_month",
    )

    instance = _buy(state, config)

    assert not state.owns_home[0]
    assert state.cash[0] == pytest.approx(20_000.0)
    assert instance._could_not_buy == pytest.approx(100.0)


def test_sale_shortfall_stays_put() -> None:
    """Check that a sale shortfall the household cannot pay leaves the current home."""
    mortgage = Mortgage(
        balance=np.full(N_PATHS, 295_000.0),
        rate=np.full(N_PATHS, 0.04),
        remaining_months=np.full(N_PATHS, 200.0),
        payment=np.full(N_PATHS, 1_500.0),
    )
    state = HouseholdState(N_PATHS, 4_000.0, {"primary": 0.0}, mortgage, 300_000.0)
    state.declare_account("savings_pot", Growth.NONE, liquid=True, balance=3_000.0)
    state.declare_account(ISA, Growth.ISA, liquid=True, balance=3_000.0)
    config = NewHomeConfig(
        price_gbp=400_000.0,
        contingency_gbp=0.0,
        max_monthly_mortgage_gbp=2_500.0,
        mortgage_term_months=300,
        move_fees_gbp=0.0,
        earlier_checks=(),
        amount_basis="start_month",
    )

    _buy(state, config)

    assert state.owns_home[0]
    assert state.home_value[0] == pytest.approx(300_000.0)
    assert state.mortgage.balance[0] == pytest.approx(295_000.0)
    assert state.cash[0] == pytest.approx(4_000.0)


def test_whole_price_loan_uses_the_top_spread() -> None:
    """Check that a loan for the whole price uses the spread above 90%."""
    state = _rent_state(50_000.0, 0.0, 0.0)
    run = _run_for(state)
    loan, rate = purchase_loan(np.full(N_PATHS, 400_000.0), np.full(N_PATHS, 2_500.0), 300, run)

    assert loan[0] == pytest.approx(400_000.0)
    assert rate[0] == pytest.approx(0.0515, abs=1e-9)
    assert monthly_pmt(loan, rate, np.full(N_PATHS, 300.0))[0] == pytest.approx(2_373.45, abs=0.01)


def test_cash_after_the_example_purchase_returns_to_the_emergency_target() -> None:
    """Check that cash left by the synthetic sale and purchase is saved to the ISA."""
    scenario = load_scenarios(EARLIER_EXAMPLE)[0]
    market = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
    # A cheaper home leaves cash above the target after the purchase.
    events = tuple(
        replace(event, config=replace(event.config, price_gbp=250_000.0))
        if event.type == "new_home"
        else event
        for event in scenario.events
    )
    scenario = replace(scenario, events=events)
    result = run_simulation(scenario, market, n_paths=32, months=110, monthly=True)
    assert result.monthly is not None
    cash = result.monthly["emergency_cash"]
    cash_before = cash.p50[107]
    cash_after = cash.p50[108]
    target = scenario.household.emergency_fund.later_target_gbp

    assert cash_before == pytest.approx(target, abs=1.0)
    assert cash_after == pytest.approx(target, abs=50.0)


def test_start_after_the_horizon_does_not_count_as_unable_to_buy() -> None:
    """Check that a New home after the simulation is left out of the purchase share."""
    scenario = load_scenarios(EARLIER_EXAMPLE)[0]
    market = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
    result = run_simulation(scenario, market, n_paths=8, months=24)

    assert result.could_not_buy_pct is None
    assert result.home_budget_3 is None


EXAMPLE = load_scenarios(EARLIER_EXAMPLE)[0]
LIMITED = NewHomeConfig(
    price_gbp=400_000.0,
    contingency_gbp=0.0,
    max_monthly_mortgage_gbp=2_000.0,
    mortgage_term_months=300,
    move_fees_gbp=0.0,
    earlier_checks=(),
    amount_basis="start_month",
)


def _job(member: str, salary: float, **changes: Any) -> EventConfig[Any]:
    """Return a job from month 0 with a fixed salary and no extra pay."""
    job = next(event for event in EXAMPLE.events if event.type == "job")
    config = replace(
        job.config,
        member=member,
        base_salary_gbp=salary,
        salary_growth_mean=None,
        salary_growth_std=None,
        bonus_target_pct=None,
        rsu_total_usd=None,
    )
    return replace(job, id=f"{member}_job", config=replace(config, **changes))


def _scenario(
    config: NewHomeConfig,
    *events: EventConfig[Any],
    start: int = 0,
    cash: float = 1_000_000.0,
    home_value: float | None = None,
) -> ResolvedScenario:
    """Return a renter, or an outright owner of `home_value`, with no reserve or spending."""
    household = EXAMPLE.household
    mortgage = None
    if home_value is not None:
        assert household.mortgage is not None
        mortgage = replace(
            household.mortgage,
            purchase_price_gbp=home_value,
            current_balance_gbp=0.0,
            monthly_payment_gbp=0.0,
            remortgage=None,
        )
    household = replace(
        household,
        members=tuple(replace(member, current_job=None) for member in household.members),
        starting_balances=replace(household.starting_balances, cash_gbp=cash, isa_gbp=0.0),
        emergency_fund=EmergencyFundConfig(0.0, 0.0, 0, 0.0),
        savings_pots=(),
        mortgage=mortgage,
        rent=RentConfig(0.0) if mortgage is None else None,
    )
    home = EventConfig("home", "new_home", "Home", Timing(start, None), config)
    return replace(EXAMPLE, household=household, events=(*events, home))


def _simulate(
    scenario: ResolvedScenario,
    monkeypatch: pytest.MonkeyPatch,
    months: int = 1,
    cpi: float = 0.0,
    real: float = 0.0,
) -> tuple[SimulationResult, dict[str, float]]:
    """Run one future with a 4.50% rate in every band and record the purchase."""
    seen: dict[str, float] = {}

    def capture(price: np.ndarray, limit: np.ndarray, *args: Any) -> Any:
        loan, rate = purchase_loan(price, limit, *args)
        seen.update(price=float(price[0]), limit=float(limit[0]), loan=float(loan[0]))
        seen["payment"] = float(monthly_pmt(loan, rate, np.array([300.0]))[0])
        return loan, rate

    def flat(value: float) -> np.ndarray:
        return np.full((months, 1), value)

    monkeypatch.setattr(housing, "purchase_loan", capture)
    monkeypatch.setattr(housing, "purchase_mortgage_rate", lambda run, ltv: np.full(1, 0.045))
    paths = {"cpi": flat(cpi), "house_prices_real": flat(real), "mortgage_rate": flat(0.045)}
    traces: list[MonthTrace] = []
    result = run_simulation(
        scenario, PRIORS, n_paths=1, months=months, supplied_paths=paths, trace=traces.append
    )
    seen["cash"] = -float(traces[-1].purchase_cash[0])
    return result, seen


def test_price_moves_with_the_sold_home(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that the price follows house prices while the payment limit follows CPI."""
    config = replace(
        LIMITED,
        amount_basis="today",
        max_monthly_mortgage_gbp=2_500.0,
        selling_cost_rate=0.0,
        earlier_checks=(11,),
    )
    scenario = _scenario(config, start=59, home_value=300_000.0)
    sold: list[float] = []
    net_sale = NewHomeInstance._net_sale

    def record(self: NewHomeInstance) -> np.ndarray:
        sold.append(float(net_sale(self)[0]))
        return net_sale(self)

    monkeypatch.setattr(NewHomeInstance, "_net_sale", record)
    result, seen = _simulate(scenario, monkeypatch, months=60, cpi=0.03, real=0.02)

    assert seen["price"] == pytest.approx(511_972.90, abs=0.01)
    assert sold[-1] == pytest.approx(383_979.68, abs=0.01)
    # The CPI factor leaves out month 59, so it holds 59 months of growth.
    assert seen["limit"] == pytest.approx(2_500.0 * 1.03 ** (59 / 12), abs=0.01)
    assert result.home_prices == (round(400_000.0 * 1.03 * 1.02), 511_973)


def test_falling_prices_and_start_month_basis(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check a falling index for a renter, and that a start-month price stays fixed."""
    today = _scenario(replace(LIMITED, amount_basis="today"), start=11)
    _, seen = _simulate(today, monkeypatch, months=12, cpi=0.03, real=-0.10)
    assert seen["price"] == pytest.approx(370_800.0, abs=0.01)

    fixed = _scenario(LIMITED, start=11)
    result, seen = _simulate(fixed, monkeypatch, months=12, cpi=0.03, real=-0.10)
    assert seen["price"] == 400_000.0
    assert result.home_prices == (400_000,)


@pytest.mark.parametrize(
    ("price", "limit", "salaries", "loan", "payment"),
    [
        (400_000.0, 2_000.0, (35_000.0, 25_000.0), 270_000.0, 1_500.75),
        (300_000.0, 2_000.0, (100_000.0,), 285_000.0, 1_584.12),
        (400_000.0, 1_500.0, (100_000.0,), 269_865.48, 1_500.0),
        (400_000.0, 2_000.0, (), 0.0, 0.0),
    ],
)
def test_lending_limit_examples(
    monkeypatch: pytest.MonkeyPatch,
    price: float,
    limit: float,
    salaries: tuple[float, ...],
    loan: float,
    payment: float,
) -> None:
    """Check the income, loan-to-value, payment, and no-income examples."""
    jobs = [_job(m, s) for m, s in zip(("primary", "partner"), salaries, strict=False)]
    config = replace(LIMITED, price_gbp=price, max_monthly_mortgage_gbp=limit)
    result, seen = _simulate(_scenario(config, *jobs), monkeypatch)

    assert result.could_not_buy_pct == 0.0
    assert seen["loan"] == pytest.approx(loan, abs=0.01)
    assert seen["payment"] == pytest.approx(payment, abs=0.01)
    assert seen["cash"] == pytest.approx(
        price - loan + UK.property_transaction_tax(price), abs=0.01
    )


def test_income_is_base_salary_after_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that raises count, while extra pay, pension, caps, and leave do not."""
    child = next(event for event in EXAMPLE.events if event.type == "child")
    cap = replace(child.config.income_caps[0], cap_gbp=20_000.0)
    child = replace(child, config=replace(child.config, income_caps=(cap,)))
    job = _job(
        "primary",
        40_000.0,
        salary_growth_mean=0.10,
        salary_growth_std=0.0,
        bonus_target_pct=0.2,
        bonus_std=0.0,
        bonus_month_of_year=0,
        rsu_total_usd=50_000.0,
    )
    _, seen = _simulate(_scenario(LIMITED, job, child, start=12), monkeypatch, months=13)

    assert seen["loan"] == pytest.approx(4.5 * 44_000.0)


def test_paused_job_and_limits_turned_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that a paused job has no income and that the limits can be turned off."""
    scenario = with_job_loss(_scenario(LIMITED, _job("primary", 60_000.0)))
    _, seen = _simulate(scenario, monkeypatch)
    assert seen["loan"] == 0.0

    off = replace(LIMITED, max_monthly_mortgage_gbp=3_000.0, max_loan_to_income=None, max_ltv=1.0)
    _, seen = _simulate(_scenario(off), monkeypatch)
    assert seen["loan"] == 400_000.0


def test_capped_loan_takes_the_rate_of_its_band() -> None:
    """Check that both limits apply inside the search over loan-to-value bands."""
    run: Any = _run_for(_rent_state(0.0, 0.0, 0.0))
    price, limit = np.full(1, 400_000.0), np.full(1, 3_000.0)

    loan, rate = purchase_loan(price, limit, 300, run, limit=np.full(1, 280_000.0))
    assert (loan[0], rate[0]) == pytest.approx((280_000.0, 0.0466))
    loan, rate = purchase_loan(price, limit, 300, run, max_ltv=0.80)
    assert (loan[0], rate[0]) == pytest.approx((320_000.0, 0.048))


@pytest.mark.parametrize(
    ("savings", "limited", "unlimited"),
    [(60_000.0, 319_047.62, 404_591.09), (20_000.0, 250_000.0, 366_495.85)],
)
def test_budget_examples(
    monkeypatch: pytest.MonkeyPatch, savings: float, limited: float, unlimited: float
) -> None:
    """Check the budget examples in the solver and in a run."""
    loan = float(loan_for_payment(2_000.0, np.array([0.045]), 300)[0])
    assert solve_max_house(loan, savings, 5_000.0) == pytest.approx(unlimited, abs=0.01)
    assert solve_max_house(270_000.0, savings, 5_000.0, max_ltv=0.95) == pytest.approx(
        limited, abs=0.01
    )

    config = replace(LIMITED, move_fees_gbp=5_000.0)
    scenario = _scenario(config, _job("primary", 60_000.0), cash=savings)
    result, _ = _simulate(scenario, monkeypatch)
    assert result.home_budget_1 == round(limited)


def test_budget_is_zero_without_usable_savings() -> None:
    """Check that a loan-to-value limit leaves no budget when savings cover nothing."""
    assert solve_max_house(270_000.0, 5_000.0, 5_000.0, max_ltv=0.95) == 0.0
    assert solve_max_house(270_000.0, -1_000.0, 0.0, max_ltv=0.95) == 0.0


def test_lending_limits_load_and_export(tmp_path: Path) -> None:
    """Check the defaults and that set limits, including no income limit, round-trip."""
    raw = _example_raw()
    home = next(event for event in raw["shared_events"] if event["type"] == "new_home")
    assert (GOAL.max_loan_to_income, GOAL.max_ltv) == (4.5, 0.95)
    home["config"] |= {"max_loan_to_income": None, "max_ltv": 1.0}
    loaded = load_event_household(_write(tmp_path / "household.yaml", raw), SCHEMA)
    written = event_household_to_mapping(loaded)
    exported = next(item for item in written["shared_events"] if item["type"] == "new_home")

    assert exported["config"]["max_loan_to_income"] is None
    assert exported["config"]["max_ltv"] == 1.0
