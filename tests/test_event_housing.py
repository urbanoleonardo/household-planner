"""Tests for current-home remortgaging and the `new_home` primitive."""

import dataclasses
from types import SimpleNamespace

import numpy as np
import pytest

from household_planner import engine
from household_planner.calendar import Calendar, CalendarMonth
from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    EmergencyFundConfig,
    EventSchema,
    RemortgageConfig,
    event_household_from_mapping,
    load_event_household,
    load_market_priors,
)
from household_planner.config_io import event_household_to_mapping
from household_planner.draws import DrawSource
from household_planner.events import REGISTRY
from household_planner.events.base import (
    EventConfig,
    MonthContext,
    Phase,
    RunContext,
    ScenarioView,
    Timing,
)
from household_planner.events.housing import (
    HOUSE_REPORTS,
    LTV_POT,
    PRICE_REPORTS,
    NewHomeConfig,
    bind_home,
)
from household_planner.events.scenario import load_scenarios, resolve_scenarios
from household_planner.events.timeline import Timeline, resolve_scenario
from household_planner.jurisdictions.uk import UKJurisdiction
from household_planner.ledger import ISA, Growth, HouseholdState, Ledger, Mortgage
from household_planner.macro import Macro

HORIZON = 120
N_PATHS = 5
REMORTGAGE = RemortgageConfig(
    fixed_until=24,
    ltv_pot_monthly_gbp=400.0,
    target_ltv=0.80,
    interval_months=36,
    ltv_mode="lump_if_under_trigger",
    lump_trigger_gbp=8_000.0,
)
NEW_HOME = NewHomeConfig(
    price_gbp=335_551.0,
    contingency_gbp=15_000.0,
    max_monthly_mortgage_gbp=2_500.0,
    mortgage_term_months=300,
    move_fees_gbp=8_000.0,
    earlier_checks=(72, 84),
    amount_basis="today",
)


def _home(
    event_id: str = "home",
    config: NewHomeConfig = NEW_HOME,
    start: int = 108,
    end: int | None = None,
) -> EventConfig:
    """Return a new home event."""
    return EventConfig(event_id, "new_home", event_id, Timing(start, end), config)


def _resolve(*events: EventConfig) -> ScenarioView:
    """Resolve new home events."""
    return resolve_scenario(events, HORIZON, "Example", ("primary",), REGISTRY)


def _run_state() -> tuple[HouseholdState, SimpleNamespace]:
    """Return a household and run state for remortgaging."""
    priors = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
    draws = DrawSource(3, N_PATHS)
    mortgage = Mortgage(
        balance=np.full(N_PATHS, 320_000.0),
        rate=np.full(N_PATHS, 0.045),
        remaining_months=np.full(N_PATHS, 300.0),
        payment=np.full(N_PATHS, 1_778.66),
    )
    state = HouseholdState(N_PATHS, 0.0, {"primary": 0.0}, mortgage, 400_000.0)
    state.declare_account(ISA, Growth.ISA, liquid=True)
    run = SimpleNamespace(
        household=state,
        draws=draws,
        priors=priors,
        macro=Macro(priors, draws, N_PATHS, calendar=Calendar(CalendarMonth(2030, 1))),
        jurisdiction=UKJurisdiction(),
        emergency=EmergencyFundConfig(20_000.0, 25_000.0, 60, 3_000.0),
    )
    return state, run


def test_remortgage_schedule_example() -> None:
    """Check refinancing at months 24, 60, and 96 and LTV pot saving in months 0 to 23."""
    state, run = _run_state()
    example = load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")[0].household
    household = dataclasses.replace(
        example,
        mortgage=dataclasses.replace(example.mortgage, remortgage=REMORTGAGE),
        savings_pots=(),
    )
    view = _resolve(_home(config=dataclasses.replace(NEW_HOME, price_gbp=10_000_000.0)))
    timeline = Timeline(RunContext(view, N_PATHS, run), REGISTRY, household)

    refinanced, saved, reports = [], [], {}
    mortgage = state.mortgage
    for month in range(HORIZON):
        ledger = Ledger()
        context = MonthContext(
            month,
            SimpleNamespace(
                ledger=ledger,
                inflation=SimpleNamespace(cumulative=np.ones(N_PATHS), monthly=np.zeros(N_PATHS)),
            ),
        )
        before = mortgage.rate
        for phase in (Phase.HOME_VALUE, Phase.FINANCING, Phase.PLANS, Phase.SAVING, Phase.REPORT):
            timeline.step(phase, context)
        if mortgage.rate is not before:
            refinanced.append(month)
        if LTV_POT in ledger.transfer:
            saved.append((month, ledger.transfer[LTV_POT]))
        reports.update(ledger.reports)

    assert refinanced == [24, 60, 96]
    assert saved == [(month, [400.0]) for month in range(24)]
    assert set(reports) == {
        "ltv_within_threshold_pct",
        "remortgage_payment_p50",
        "could_not_buy_pct",
        *HOUSE_REPORTS,
        *PRICE_REPORTS,
    }
    assert list(state.accounts) == [LTV_POT, ISA]


def test_remortgage_runs_without_a_new_home() -> None:
    """Check that remortgaging still runs when the scenario has no New home event."""
    scenario = load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")[0]
    market = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
    events = tuple(event for event in scenario.events if event.type != "new_home")

    result = engine.run_simulation(
        dataclasses.replace(scenario, events=events), market, n_paths=N_PATHS
    )

    assert result.remortgage_payment_p50 is not None
    assert result.ltv_within_threshold_pct is not None
    for name in HOUSE_REPORTS:
        assert getattr(result, name) is None, name


def test_only_one_new_home_is_allowed() -> None:
    """Check that a second new home event is rejected even when the two do not overlap."""
    with pytest.raises(ConfigError, match="only one new home event"):
        _resolve(_home("a", start=80, end=100), _home("b", start=108))


def test_budget_checks_run_before_the_new_home_starts() -> None:
    """Check that earlier budget checks are reported before the event starts."""
    scenario = load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")[0]
    market = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
    result = engine.run_simulation(scenario, market, n_paths=N_PATHS, months=85)

    assert result.home_budget_1 is not None
    assert result.home_budget_2 is not None
    assert result.home_budget_3 is None


@pytest.mark.parametrize(
    ("event", "message"),
    [
        (
            _home(config=dataclasses.replace(NEW_HOME, earlier_checks=(108,))),
            "before the new home starts",
        ),
        (
            _home(config=dataclasses.replace(NEW_HOME, earlier_checks=(72, 84, 90))),
            "at most two",
        ),
        (
            _home(config=dataclasses.replace(NEW_HOME, earlier_checks=(72, 72))),
            "unique",
        ),
        (
            _home(config=dataclasses.replace(NEW_HOME, mortgage_term_months=0)),
            "mortgage_term_months",
        ),
        (
            _home(config=dataclasses.replace(NEW_HOME, price_gbp=0.0)),
            "price_gbp",
        ),
        (
            _home(config=dataclasses.replace(NEW_HOME, selling_cost_rate=1.5)),
            "selling_cost_rate",
        ),
        (
            _home(config=dataclasses.replace(NEW_HOME, max_loan_to_income=0.0)),
            "scenario 'Example', event 'home', config.max_loan_to_income",
        ),
        (
            _home(config=dataclasses.replace(NEW_HOME, max_loan_to_income=-1.0)),
            "scenario 'Example', event 'home', config.max_loan_to_income",
        ),
        (
            _home(config=dataclasses.replace(NEW_HOME, max_ltv=0.0)),
            "scenario 'Example', event 'home', config.max_ltv",
        ),
        (
            _home(config=dataclasses.replace(NEW_HOME, max_ltv=1.01)),
            "scenario 'Example', event 'home', config.max_ltv",
        ),
        (
            _home(config=dataclasses.replace(NEW_HOME, amount_basis="later")),
            "amount_basis",
        ),
    ],
)
def test_invalid_new_home_is_rejected(event: EventConfig, message: str) -> None:
    """Check that invalid new home settings are rejected."""
    with pytest.raises(ConfigError, match=message):
        _resolve(event)


@pytest.mark.parametrize("start", [20, HORIZON, HORIZON + 12])
def test_new_home_months_may_fall_after_the_horizon(start: int) -> None:
    """Check that the new home and its earlier checks may fall after the horizon."""
    earlier = () if start < 2 else (start - 2,)
    (event,) = _resolve(
        _home(start=start, config=dataclasses.replace(NEW_HOME, earlier_checks=earlier))
    ).events

    assert event.timing.start == start


@pytest.mark.parametrize(
    ("months", "present"),
    [
        (24, ()),
        (25, ("ltv_within_threshold_pct", "remortgage_payment_p50")),
        (
            85,
            (
                "ltv_within_threshold_pct",
                "remortgage_payment_p50",
                "home_budget_1",
                "home_budget_2",
            ),
        ),
    ],
)
def test_housing_outputs_after_the_horizon_are_empty(months: int, present: tuple[str, ...]) -> None:
    """Check that only housing outputs whose month is simulated are filled."""
    scenario = load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")[0]
    market = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")

    result = engine.run_simulation(scenario, market, n_paths=N_PATHS, months=months)

    for name in ("ltv_within_threshold_pct", "remortgage_payment_p50", *HOUSE_REPORTS):
        assert (getattr(result, name) is not None) == (name in present), name


def test_without_remortgage_the_mortgage_is_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that a home without remortgaging keeps its mortgage terms and has no remortgage outputs."""
    scenario = load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")[0]
    market = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
    household = dataclasses.replace(
        scenario.household,
        mortgage=dataclasses.replace(scenario.household.mortgage, remortgage=None),
    )
    events = tuple(event for event in scenario.events if event.type != "new_home")
    states: list[HouseholdState] = []
    settle = engine.settle

    def record(state: HouseholdState, *args: object) -> None:
        states.append(state)
        settle(state, *args)

    monkeypatch.setattr(engine, "settle", record)

    result = engine.run_simulation(
        dataclasses.replace(scenario, household=household, events=events), market, n_paths=N_PATHS
    )

    mortgage = household.mortgage
    loan = states[-1].mortgage
    np.testing.assert_array_equal(loan.rate, np.full(N_PATHS, mortgage.initial_rate))
    np.testing.assert_array_equal(loan.payment, np.full(N_PATHS, mortgage.monthly_payment_gbp))
    for name in ("ltv_within_threshold_pct", "remortgage_payment_p50", *HOUSE_REPORTS):
        assert getattr(result, name) is None, name


def test_current_home_overrides() -> None:
    """Check that a scenario can override or remove the current home's remortgage."""
    schema = EventSchema(EventConfig, Timing, REGISTRY.config_types())
    raw = event_household_to_mapping(
        load_event_household(DEFAULT_CONFIG_FOLDER / "example_household.yaml", schema)
    )
    raw["scenarios"][0]["overrides"] = [
        {"key": "mortgage.remortgage.fixed_until", "value": 18},
        {"key": "mortgage.purchase_price_gbp", "value": 410_000.0},
    ]
    raw["scenarios"][1]["overrides"] = [{"key": "mortgage.remortgage", "value": None}]
    first, second, *_ = resolve_scenarios(event_household_from_mapping(raw, schema))

    assert first.household.mortgage.remortgage is not None
    assert first.household.mortgage.remortgage.fixed_until == 18
    assert first.household.mortgage.purchase_price_gbp == 410_000.0
    assert second.household.mortgage.remortgage is None


def test_bind_home_is_absent_without_remortgage() -> None:
    """Check that remortgaging is not bound when the current home has none."""
    _, run = _run_state()
    household = load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")[0].household
    assert bind_home(household, run) is not None
    bare = dataclasses.replace(
        household, mortgage=dataclasses.replace(household.mortgage, remortgage=None)
    )
    assert bind_home(bare, run) is None
