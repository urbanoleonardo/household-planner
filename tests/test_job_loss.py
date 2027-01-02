"""Tests for the temporary job loss stress case, on synthetic inputs."""

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    CurrentJob,
    GrowthSetting,
    load_market_priors,
)
from household_planner.draws import DrawSource
from household_planner.engine import run_simulation
from household_planner.events import REGISTRY
from household_planner.events.base import (
    EventConfig,
    JobPause,
    MonthContext,
    Phase,
    RunContext,
    Timing,
)
from household_planner.events.child import ChildConfig, IncomeCap
from household_planner.events.job import (
    INCOME_CAP_ACTIVE,
    PARENTAL_LEAVE,
    JobConfig,
    LeaveFact,
    adjusted_net_income,
)
from household_planner.events.scenario import ResolvedScenario, load_scenarios
from household_planner.events.timeline import Timeline
from household_planner.jurisdictions.uk import UKJurisdiction
from household_planner.ledger import Ledger, channel_total
from household_planner.stress_cases import with_job_loss
from household_planner.trace import MonthTrace, member_key, pension_key
from tests.example_fixture import EARLIER_EXAMPLE

EXAMPLE = load_scenarios(EARLIER_EXAMPLE)[0]
PRIORS = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
JOB = JobConfig(
    member="primary",
    base_salary_gbp=48_000.0,
    salary_growth_mean=None,
    salary_growth_std=None,
    bonus_target_pct=None,
    bonus_std=None,
    bonus_max_pct=None,
    bonus_month_of_year=None,
    employee_pension_pct=0.05,
    employer_pension_pct=0.05,
    salary_sacrifice=True,
    paid_parental_leave_weeks=None,
    rsu_total_usd=None,
    rsu_vest_years=None,
    rsu_cliff_months=None,
    pay_rules="full",
    bonus_net_share=0.6,
)
CHILD = ChildConfig(
    parental_leave=(),
    childcare_start_age_months=12,
    childcare_end_age_months=60,
    childcare_early_monthly_gbp=0.0,
    childcare_late_monthly_gbp=0.0,
    childcare_fee_change_age_months=36,
    childcare_support_monthly_gbp=0.0,
    income_caps=(),
    after_childcare_monthly_gbp=0.0,
    savings_start_age_months=0,
    savings_monthly_gbp=0.0,
)


def _scenario(
    *events: EventConfig[Any], current: dict[str, CurrentJob] | None = None
) -> ResolvedScenario:
    jobs = current or {}
    members = tuple(
        replace(member, current_job=jobs.get(member.id)) for member in EXAMPLE.household.members
    )
    household = replace(EXAMPLE.household, members=members)
    return replace(EXAMPLE, household=household, events=events, simulation_months=24)


def _new(config: JobConfig = JOB, start: int = 0, end: int | None = None) -> EventConfig[Any]:
    name = f"{config.member}_{start}"
    return EventConfig(name, "job", name, Timing(start, end), config)


def _capped(start: int = 0) -> EventConfig[Any]:
    config = replace(CHILD, income_caps=(IncomeCap("primary", 40_000.0, start, None),))
    return EventConfig("child", "child", "child", Timing(12, None), config)


def _run(scenario: ResolvedScenario, months: int = 16, leave: bool = False) -> list[Ledger]:
    household = SimpleNamespace(declare_account=lambda *args, **kwargs: None)
    state = SimpleNamespace(
        priors=PRIORS, draws=DrawSource(1, 2), jurisdiction=UKJurisdiction(), household=household
    )
    timeline = Timeline(RunContext(scenario.view(months), 2, state), REGISTRY)
    ledgers = []
    for month in range(months):
        ledger = Ledger()
        context = MonthContext(month, SimpleNamespace(ledger=ledger, inflation=None))
        timeline.step(Phase.PAY_GROWTH, context)
        timeline.step(Phase.PLANS, context)
        if leave:
            ledger.facts[PARENTAL_LEAVE] = {"primary": LeaveFact(month, 750.0)}
        timeline.step(Phase.INCOME, context)
        ledgers.append(ledger)
    return ledgers


def _first(amount: Any) -> float:
    return float(np.asarray(amount).ravel()[0])


def _cash(ledgers: list[Ledger], member: str = "primary") -> list[float]:
    return [_first(channel_total(ledger.net_income, member)) for ledger in ledgers]


def _pension(ledgers: list[Ledger]) -> list[float]:
    return [_first(channel_total(ledger.pension_contribution, "primary")) for ledger in ledgers]


def _income(ledgers: list[Ledger]) -> list[float]:
    return [_first(adjusted_net_income(ledger, "primary")) for ledger in ledgers]


def _paused(scenario: ResolvedScenario) -> str:
    pause = with_job_loss(scenario).job_pause
    assert pause is not None and pause.months == 6
    return pause.event_id


@pytest.mark.parametrize("rules", ["full", "flat_salary"])
def test_pause_and_return(rules: str) -> None:
    scenario = _scenario(current={"primary": CurrentJob(replace(JOB, pay_rules=rules))})
    ledgers = _run(with_job_loss(scenario), 12)
    cash, pension = _cash(ledgers), _pension(ledgers)
    assert cash[:6] == [0.0] * 6 and pension[:6] == [0.0] * 6
    assert _income(ledgers)[:6] == [0.0] * 6
    assert cash[6:] == pytest.approx([3_029.30] * 6)
    assert pension[6:] == pytest.approx([400.0] * 6)
    ordinary = _run(scenario, 12)
    assert sum(_cash(ordinary)) - sum(cash) == pytest.approx(18_175.80)
    assert sum(_pension(ordinary)) - sum(pension) == pytest.approx(2_400.0)


def test_raise_keeps_its_anniversary() -> None:
    job = replace(JOB, employee_pension_pct=0.0, growth=GrowthSetting("fixed", 0.03))
    income = _income(_run(with_job_loss(_scenario(_new(job)))))
    assert income[6:12] == pytest.approx([48_000.0] * 6)
    assert income[12:] == pytest.approx([49_440.0] * 4)


@pytest.mark.parametrize("month", [3, 8])
def test_bonus_in_the_pause_is_lost(month: int) -> None:
    job = replace(
        JOB, bonus_target_pct=0.1, bonus_std=0.0, bonus_max_pct=0.2, bonus_month_of_year=month
    )
    cash = _cash(_run(with_job_loss(_scenario(_new(job)))))
    paid = [m for m, amount in enumerate(cash) if amount > 3_100.0]
    assert paid == ([15] if month == 3 else [8])


def test_highest_paid_job_in_month_zero_is_paused() -> None:
    partner = replace(JOB, member="partner", base_salary_gbp=60_000.0)
    offer = replace(JOB, base_salary_gbp=70_000.0)
    scenario = _scenario(_new(offer), current={"partner": CurrentJob(partner)})
    assert _paused(scenario) == "primary_0"
    assert _cash(_run(with_job_loss(scenario), 6), "partner") == _cash(_run(scenario, 6), "partner")

    replaced = _scenario(
        _new(), current={"primary": CurrentJob(offer), "partner": CurrentJob(partner)}
    )
    assert _paused(replaced) == "members.partner.current_job"


def test_example_tie_goes_to_the_first_member() -> None:
    assert with_job_loss(EXAMPLE).job_pause == JobPause("primary_job", 6)


def test_sign_on_bonus_moves_to_month_six() -> None:
    job = replace(JOB, employee_pension_pct=0.0, sign_on_bonus_gbp=5_000.0)
    income = _income(_run(with_job_loss(_scenario(_new(job))), 12))
    assert income == pytest.approx([0.0] * 6 + [53_000.0] * 6)


def test_sign_on_bonus_follows_the_cap_in_month_six() -> None:
    job = replace(JOB, sign_on_bonus_gbp=5_000.0)
    plain = _run(with_job_loss(_scenario(_new(), _capped(6))), 7)
    signed = _run(with_job_loss(_scenario(_new(job), _capped(6))), 7)
    assert _pension(signed)[6] - _pension(plain)[6] == pytest.approx(5_000.0)


def test_cap_and_leave_pay_are_off_during_the_pause() -> None:
    ledgers = _run(with_job_loss(_scenario(_new(), _capped())), 7, leave=True)
    assert all(INCOME_CAP_ACTIVE not in ledger.facts for ledger in ledgers[:6])
    assert ledgers[6].facts[INCOME_CAP_ACTIVE] == {"primary"}
    assert _cash(ledgers) == [0.0] * 6 + [750.0]


@pytest.mark.parametrize("start", [3, 6])
def test_later_new_job_starts_as_written(start: int) -> None:
    later = _new(replace(JOB, employee_pension_pct=0.0, base_salary_gbp=30_000.0), start)
    scenario = _scenario(later, current={"primary": CurrentJob(JOB)})
    income = _income(_run(with_job_loss(scenario), 8))
    assert income == pytest.approx([0.0] * start + [30_000.0] * (8 - start))


@pytest.mark.parametrize("end", [4, 6])
def test_job_ending_by_month_six_never_pays(end: int) -> None:
    scenario = _scenario(_new(replace(JOB, sign_on_bonus_gbp=5_000.0), end=end))
    assert _cash(_run(with_job_loss(scenario), 12)) == [0.0] * 12


def test_short_run_and_no_job() -> None:
    assert _cash(_run(with_job_loss(_scenario(_new()), 4), 4)) == [0.0] * 4
    idle = _scenario(_new(start=1))
    assert with_job_loss(idle) == idle


def test_share_award_keeps_its_market_value() -> None:
    job = replace(
        JOB, rsu_total_usd=40_000.0, rsu_vest_years=4, rsu_cliff_months=0, rsu_company_std=0.2
    )
    scenario = _scenario(_new(job))

    def traced(run: ResolvedScenario) -> list[MonthTrace]:
        months: list[MonthTrace] = []
        run_simulation(run, PRIORS, n_paths=4, months=13, seed=7, trace=months.append)
        return months

    ordinary, stressed = traced(scenario), traced(with_job_loss(scenario))
    key = member_key("primary")
    assert np.all(ordinary[0].income[key] > 5_000.0)
    assert np.all(stressed[0].income.get(key, 0.0) == 0.0)
    assert np.all(stressed[0].contributions.get(pension_key("primary"), 0.0) == 0.0)
    np.testing.assert_allclose(stressed[12].income[key], ordinary[12].income[key])
