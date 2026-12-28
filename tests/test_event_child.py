"""Tests for the `child` primitive."""

import dataclasses
from types import SimpleNamespace

import numpy as np
import pytest

from household_planner.config import DEFAULT_CONFIG_FOLDER, ConfigError, load_market_priors
from household_planner.draws import DrawSource
from household_planner.events import REGISTRY
from household_planner.events.base import (
    EventConfig,
    MonthContext,
    Phase,
    RunContext,
    ScenarioView,
    Timing,
    TimingReference,
)
from household_planner.events.child import ChildConfig, IncomeCap, ParentalLeave, child_savings
from household_planner.events.job import (
    INCOME_CAP_ACTIVE,
    PARENTAL_LEAVE,
    JobConfig,
    LeaveFact,
)
from household_planner.events.timeline import Timeline, resolve_scenario
from household_planner.ledger import (
    Growth,
    HouseholdState,
    Ledger,
    Mortgage,
    Outflow,
    channel_total,
)

HORIZON = 120
CHILD = ChildConfig(
    parental_leave=(ParentalLeave("primary", 6, 750.0),),
    childcare_start_age_months=12,
    childcare_end_age_months=60,
    childcare_early_monthly_gbp=1_000.0,
    childcare_late_monthly_gbp=1_200.0,
    childcare_fee_change_age_months=36,
    childcare_support_monthly_gbp=150.0,
    income_caps=(),
    after_childcare_monthly_gbp=150.0,
    savings_start_age_months=0,
    savings_monthly_gbp=100.0,
)
JOB = JobConfig(
    member="primary",
    base_salary_gbp=90_000.0,
    salary_growth_mean=0.0,
    salary_growth_std=0.0,
    bonus_target_pct=0.0,
    bonus_std=0.0,
    bonus_max_pct=0.0,
    bonus_month_of_year=3,
    employee_pension_pct=0.04,
    employer_pension_pct=0.07,
    salary_sacrifice=True,
    paid_parental_leave_weeks=12,
    rsu_total_usd=0.0,
    rsu_vest_years=4,
    rsu_cliff_months=12,
    pay_rules="full",
    bonus_net_share=0.0,
)


def _child(event_id: str = "child_1", config: ChildConfig = CHILD, start: int = 12) -> EventConfig:
    """Return a child event."""
    return EventConfig(event_id, "child", event_id, Timing(start, None), config)


def _resolve(*events: EventConfig) -> ScenarioView:
    """Resolve events for a two-member household."""
    return resolve_scenario(events, HORIZON, "Example", ("primary", "partner"), REGISTRY)


def _bind(*events: EventConfig) -> tuple[HouseholdState, Timeline]:
    """Bind events to a one-path household."""
    zero = np.zeros(1)
    state = HouseholdState(
        1, 0.0, {"primary": 0.0, "partner": 0.0}, Mortgage(zero, zero, zero, zero), 0.0
    )
    run = SimpleNamespace(
        household=state,
        priors=load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml"),
        draws=DrawSource(1, 1),
    )
    return state, Timeline(RunContext(_resolve(*events), 1, run), REGISTRY)


def _month(timeline: Timeline, month: int, cpi_cum: float = 1.0, cap: bool = False) -> Ledger:
    """Run one month's child phases and return the ledger."""
    ledger = Ledger()
    if cap:
        ledger.facts[INCOME_CAP_ACTIVE] = {"primary"}
    context = MonthContext(
        month,
        SimpleNamespace(ledger=ledger, inflation=SimpleNamespace(cumulative=np.array([cpi_cum]))),
    )
    for phase in (Phase.PLANS, Phase.SPENDING, Phase.SAVING):
        timeline.step(phase, context)
    return ledger


def _cost(ledger: Ledger) -> float:
    """Return the month's child costs."""
    return float(np.asarray(channel_total(ledger.outflow, Outflow.CHILD)).sum())


def test_child_timing_example() -> None:
    """Check the birth, childcare, and fee change months of the example child."""
    event = _resolve(_child()).events[0]
    assert event.timing.milestones == {
        "start": 12,
        "childcare_start": 24,
        "childcare_end": 72,
        "savings_start": 12,
    }

    _, timeline = _bind(_child())
    costs = {month: _cost(_month(timeline, month)) for month in (23, 24, 47, 48, 71, 72)}
    assert costs == {23: 0.0, 24: 1_000.0, 47: 1_000.0, 48: 1_200.0, 71: 1_200.0, 72: 150.0}


def test_childcare_example() -> None:
    """Check childcare in month 24 with cumulative CPI of 1.05, with and without the cap."""
    _, timeline = _bind(_child())

    assert _cost(_month(timeline, 24, 1.05, cap=True)) == pytest.approx(900.0)
    assert _cost(_month(timeline, 24, 1.05)) == pytest.approx(1_050.0)


def test_child_publishes_parental_leave() -> None:
    """Check that leave facts cover the leave months from birth."""
    _, timeline = _bind(_child())

    assert _month(timeline, 12).facts[PARENTAL_LEAVE] == {"primary": LeaveFact(0, 750.0)}
    assert _month(timeline, 17).facts[PARENTAL_LEAVE] == {"primary": LeaveFact(5, 750.0)}
    assert PARENTAL_LEAVE not in _month(timeline, 18).facts


def test_each_child_has_its_own_savings_account() -> None:
    """Check that children save into separate accounts and the total adds them."""
    second = dataclasses.replace(CHILD, parental_leave=(), savings_monthly_gbp=40.0)
    state, timeline = _bind(_child(), _child("child_2", second, start=20))

    ledger = _month(timeline, 20)
    assert ledger.transfer == {"child:child_1": [100.0], "child:child_2": [40.0]}
    for name in ("child:child_1", "child:child_2"):
        account = state.account(name)
        assert account.growth is Growth.ISA and not account.liquid
        account.balance += 10.0
    np.testing.assert_array_equal(child_savings(state), [20.0])


def test_child_savings_is_zero_without_children() -> None:
    """Check that a household without children has no child savings."""
    state, _ = _bind()

    np.testing.assert_array_equal(child_savings(state), [0.0])


CAP = IncomeCap("primary", 70_000.0, 0, TimingReference("child_1", "childcare_end", 0))


def _capped(*caps: IncomeCap, event_id: str = "child_1", start: int = 12) -> EventConfig:
    """Return a child without parental leave that holds income caps."""
    config = dataclasses.replace(CHILD, parental_leave=(), income_caps=caps)
    return _child(event_id, config, start)


def test_income_cap_can_end_at_childcare_end() -> None:
    """Check that a cap can start before birth and end at the child's `childcare_end`."""
    job = EventConfig("primary_job", "job", "Offer A", Timing(0, None), JOB)
    _, timeline = _bind(job, _capped(CAP))

    assert _month(timeline, 0).facts[INCOME_CAP_ACTIVE] == {"primary"}
    assert _month(timeline, 71).facts[INCOME_CAP_ACTIVE] == {"primary"}
    assert INCOME_CAP_ACTIVE not in _month(timeline, 72).facts


def test_any_members_cap_brings_childcare_support() -> None:
    """Check that childcare support applies while another member's cap is active."""
    job = EventConfig(
        "partner_job", "job", "Partner", Timing(0, None), dataclasses.replace(JOB, member="partner")
    )
    cap = IncomeCap("partner", 50_000.0, 0, 30)
    _, timeline = _bind(job, _capped(cap))

    assert _cost(_month(timeline, 29)) == pytest.approx(850.0)
    assert _cost(_month(timeline, 30)) == pytest.approx(1_000.0)


def test_caps_that_do_not_overlap_are_accepted() -> None:
    """Check that consecutive caps and caps of different members can coexist."""
    first = IncomeCap("primary", 70_000.0, 0, 20)
    later = IncomeCap("primary", 60_000.0, 20, None)
    other = IncomeCap("partner", 50_000.0, 0, None)

    view = _resolve(_capped(first, other), _capped(later, event_id="child_2", start=30))

    assert [cap.cap_gbp for cap in view.income_caps] == [70_000.0, 50_000.0, 60_000.0]


@pytest.mark.parametrize(
    ("events", "message"),
    [
        ((_child(config=dataclasses.replace(CHILD, savings_start_age_months=-1)),), "0 or more"),
        (
            (_child(config=dataclasses.replace(CHILD, childcare_end_age_months=12)),),
            "must be after",
        ),
        (
            (
                _child(
                    config=dataclasses.replace(CHILD, parental_leave=(ParentalLeave("x", 6, 0.0),))
                ),
            ),
            "unknown member 'x'",
        ),
        ((_child(), _child("child_2", start=14)), "leave:primary"),
        ((_capped(CAP, dataclasses.replace(CAP, start=71)),), r"income_caps\[1\].start"),
        ((_capped(CAP), _capped(CAP, event_id="child_2", start=30)), "event 'child_2'"),
        ((_capped(dataclasses.replace(CAP, member="x")),), "unknown member 'x'"),
        ((_capped(dataclasses.replace(CAP, cap_gbp=-1.0)),), r"income_caps\[0\].cap_gbp"),
        ((_capped(dataclasses.replace(CAP, start=-1)),), r"income_caps\[0\].start"),
        ((_capped(dataclasses.replace(CAP, end=0)),), r"income_caps\[0\].end"),
        (
            (_capped(dataclasses.replace(CAP, end=TimingReference("nobody", "end", 0))),),
            r"income_caps\[0\].end",
        ),
    ],
)
def test_invalid_children_are_rejected(events: tuple[EventConfig, ...], message: str) -> None:
    """Check that invalid ages, unknown members, and overlapping leave are rejected."""
    with pytest.raises(ConfigError, match=message):
        _resolve(*events)
