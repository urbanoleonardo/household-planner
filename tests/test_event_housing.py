"""Tests for the `housing` primitive."""

import dataclasses
from types import SimpleNamespace

import numpy as np
import pytest

from household_planner import engine
from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    EmergencyFundConfig,
    load_market_priors,
)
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
    HousingConfig,
    HousingGoalConfig,
    RemortgageConfig,
)
from household_planner.events.scenario import load_scenarios
from household_planner.events.timeline import Timeline, resolve_scenario
from household_planner.jurisdictions.uk import UKJurisdiction
from household_planner.ledger import ISA, Growth, HouseholdState, Ledger, Mortgage
from household_planner.macro import Macro

HORIZON = 120
N_PATHS = 5
HOUSING = HousingConfig(
    remortgage=RemortgageConfig(
        offset_months=24,
        ltv_pot_monthly_gbp=400.0,
        target_ltv=0.80,
        interval_months=36,
        ltv_mode="lump_if_under_trigger",
        lump_trigger_gbp=8_000.0,
    ),
    goal=HousingGoalConfig(
        contingency_gbp=15_000.0,
        max_monthly_mortgage_gbp=2_500.0,
        mortgage_term_months=300,
        move_fees_gbp=8_000.0,
        report_offsets_months=(72, 84, 108),
    ),
)


def _housing(
    event_id: str = "home", config: HousingConfig = HOUSING, start: int = 0, end: int | None = None
) -> EventConfig:
    """Return a housing event."""
    return EventConfig(event_id, "housing", event_id, Timing(start, end), config)


def _resolve(*events: EventConfig) -> ScenarioView:
    """Resolve housing events."""
    return resolve_scenario(events, HORIZON, "Example", ("primary",), REGISTRY)


def test_remortgage_schedule_example() -> None:
    """Check refinancing at months 24, 60, and 96 and LTV pot saving in months 0 to 23."""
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
        macro=Macro(priors, draws, N_PATHS),
        jurisdiction=UKJurisdiction(),
        emergency=EmergencyFundConfig(20_000.0, 25_000.0, 60, 3_000.0),
    )
    view = _resolve(_housing())
    assert view.events[0].timing.milestones["remortgage"] == 24
    timeline = Timeline(RunContext(view, N_PATHS, run), REGISTRY)

    refinanced, saved, reports = [], [], {}
    for month in range(HORIZON):
        ledger = Ledger()
        context = MonthContext(
            month,
            SimpleNamespace(ledger=ledger, inflation=SimpleNamespace(cumulative=np.ones(N_PATHS))),
        )
        before = mortgage.rate
        for phase in (Phase.HOME_VALUE, Phase.FINANCING, Phase.SAVING, Phase.REPORT):
            timeline.step(phase, context)
        if mortgage.rate is not before:
            refinanced.append(month)
        if LTV_POT in ledger.transfer:
            saved.append((month, ledger.transfer[LTV_POT]))
        reports.update(ledger.reports)

    assert refinanced == [24, 60, 96]
    assert saved == [(month, [400.0]) for month in range(24)]
    assert set(reports) == {"ltv_within_threshold_pct", "remortgage_payment_p50", *HOUSE_REPORTS}
    assert list(state.accounts) == [LTV_POT, ISA]


def test_only_one_housing_event_is_allowed() -> None:
    """Check that a second housing event is rejected even when the two do not overlap."""
    early = dataclasses.replace(
        HOUSING, goal=dataclasses.replace(HOUSING.goal, report_offsets_months=(30, 31, 32))
    )
    late = dataclasses.replace(
        early, remortgage=dataclasses.replace(HOUSING.remortgage, offset_months=10)
    )
    with pytest.raises(ConfigError, match="only one housing event"):
        _resolve(_housing("a", early, 0, 40), _housing("b", late, 40))


@pytest.mark.parametrize(
    ("event", "message"),
    [
        (_housing(end=100), "report months"),
        (_housing(end=20), "the remortgage"),
        (_housing(start=HORIZON, end=HORIZON + 100), "report months"),
        (
            _housing(
                config=dataclasses.replace(
                    HOUSING,
                    goal=dataclasses.replace(HOUSING.goal, report_offsets_months=(-1, 84, 108)),
                )
            ),
            "report months",
        ),
        (
            _housing(
                config=dataclasses.replace(
                    HOUSING, remortgage=dataclasses.replace(HOUSING.remortgage, ltv_mode="x")
                )
            ),
            "ltv_mode",
        ),
        (
            _housing(
                config=dataclasses.replace(
                    HOUSING, goal=dataclasses.replace(HOUSING.goal, report_offsets_months=(72,))
                )
            ),
            "three months",
        ),
    ],
)
def test_invalid_housing_is_rejected(event: EventConfig, message: str) -> None:
    """Check that out-of-range months and invalid settings are rejected."""
    with pytest.raises(ConfigError, match=message):
        _resolve(event)


@pytest.mark.parametrize("start", [20, HORIZON, HORIZON + 12])
def test_housing_months_may_fall_after_the_horizon(start: int) -> None:
    """Check that the remortgage and budget checks may fall after the horizon."""
    (event,) = _resolve(_housing(start=start)).events

    assert event.timing.milestones["remortgage"] == start + 24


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
    events = (*[e for e in scenario.events if e.type != "housing"], _housing())

    result = engine.run_simulation(
        dataclasses.replace(scenario, events=events), market, n_paths=N_PATHS, months=months
    )

    for name in ("ltv_within_threshold_pct", "remortgage_payment_p50", *HOUSE_REPORTS):
        assert (getattr(result, name) is not None) == (name in present), name


def test_without_housing_the_mortgage_is_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that a scenario without housing keeps its mortgage terms and has no housing outputs."""
    scenario = load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")[0]
    market = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
    events = tuple(event for event in scenario.events if event.type != "housing")
    states: list[HouseholdState] = []
    settle = engine.settle

    def record(state: HouseholdState, *args: object) -> None:
        states.append(state)
        settle(state, *args)

    monkeypatch.setattr(engine, "settle", record)

    result = engine.run_simulation(
        dataclasses.replace(scenario, events=events), market, n_paths=N_PATHS
    )

    mortgage = scenario.household.mortgage
    loan = states[-1].mortgage
    np.testing.assert_array_equal(loan.rate, np.full(N_PATHS, mortgage.initial_rate))
    np.testing.assert_array_equal(loan.payment, np.full(N_PATHS, mortgage.monthly_payment_gbp))
    for name in ("ltv_within_threshold_pct", "remortgage_payment_p50", *HOUSE_REPORTS):
        assert getattr(result, name) is None, name
