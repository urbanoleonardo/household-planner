"""Tests for the `job` primitive."""

import dataclasses
from types import SimpleNamespace

import numpy as np
import pytest

from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    CurrentJob,
    EventSchema,
    MarketPriors,
    Override,
    load_event_household,
    load_market_priors,
    load_value,
)
from household_planner.config_io import event_household_from_mapping, event_household_to_mapping
from household_planner.draws import DrawSource
from household_planner.events import REGISTRY
from household_planner.events.base import (
    EventConfig,
    MonthContext,
    Phase,
    RunContext,
    Timing,
    TimingReference,
)
from household_planner.events.child import ChildConfig, IncomeCap
from household_planner.events.job import (
    ADJUSTED_NET_INCOME,
    DEPENDENTS,
    INCOME_CAP_ACTIVE,
    PARENTAL_LEAVE,
    JobConfig,
    LeaveFact,
    adjusted_net_income,
    extra_sacrifice,
)
from household_planner.events.scenario import ResolvedScenario, resolve_scenarios
from household_planner.events.timeline import Timeline, resolve_scenario
from household_planner.jurisdictions.uk import UKJurisdiction
from household_planner.ledger import Ledger, channel_total, entries_total
from tests.example_fixture import EARLIER_EXAMPLE

HORIZON = 120
N_PATHS = 4
PRIORS = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
UK = UKJurisdiction()

OFFER_A = JobConfig(
    member="primary",
    base_salary_gbp=90_000.0,
    salary_growth_mean=0.035,
    salary_growth_std=0.015,
    bonus_target_pct=0.05,
    bonus_std=0.02,
    bonus_max_pct=0.15,
    bonus_month_of_year=3,
    employee_pension_pct=0.04,
    employer_pension_pct=0.07,
    salary_sacrifice=True,
    paid_parental_leave_weeks=12,
    rsu_total_usd=30_000.0,
    rsu_vest_years=4,
    rsu_cliff_months=12,
    pay_rules="full",
    bonus_net_share=0.0,
)
FLAT = dataclasses.replace(
    OFFER_A,
    member="partner",
    rsu_total_usd=0.0,
    pay_rules="flat_salary",
    bonus_net_share=0.6,
)
from tests.flat_investments import flat_macro

HOUSEHOLD = SimpleNamespace(declare_account=lambda *args, **kwargs: None)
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


def _capped(cap: IncomeCap) -> EventConfig:
    """Return a child born at month 12 that holds an income cap."""
    config = dataclasses.replace(CHILD, income_caps=(cap,))
    return EventConfig("child_1", "child", "child_1", Timing(12, None), config)


def _job(event_id: str, config: JobConfig, start: int = 0, end: int | None = None) -> EventConfig:
    """Return a job event."""
    return EventConfig(event_id, "job", event_id, Timing(start, end), config)


def _run(
    *events: EventConfig,
    months: int = HORIZON,
    leave_from: int | None = None,
    priors: MarketPriors = PRIORS,
) -> list[Ledger]:
    """Run job events and return each month's ledger."""
    view = resolve_scenario(events, HORIZON, "Example", ("primary", "partner"), REGISTRY)
    run = SimpleNamespace(
        priors=priors,
        draws=DrawSource(1, N_PATHS),
        jurisdiction=UK,
        household=HOUSEHOLD,
        macro=flat_macro(N_PATHS),
    )
    timeline = Timeline(RunContext(view, N_PATHS, run), REGISTRY)
    ledgers = []
    for month in range(months):
        ledger = Ledger()
        context = MonthContext(month, SimpleNamespace(ledger=ledger))
        timeline.step(Phase.PAY_GROWTH, context)
        timeline.step(Phase.PLANS, context)
        if leave_from is not None and leave_from <= month < leave_from + 6:
            ledger.facts[PARENTAL_LEAVE] = {"primary": LeaveFact(month - leave_from, 750.0)}
        timeline.step(Phase.INCOME, context)
        ledgers.append(ledger)
    return ledgers


def _income(ledger: Ledger, member: str = "primary") -> np.ndarray:
    """Return a member's net income in one month."""
    return channel_total(ledger.net_income, member)


def test_income_cap_example() -> None:
    """Check that the income cap is active through month 71 and inactive from month 72."""
    cap = IncomeCap("primary", 70_000.0, 0, 72)
    ledgers = _run(_job("primary_job", OFFER_A), _capped(cap), months=73)

    assert ledgers[0].facts[INCOME_CAP_ACTIVE] == {"primary"}
    assert ledgers[71].facts[INCOME_CAP_ACTIVE] == {"primary"}
    assert INCOME_CAP_ACTIVE not in ledgers[72].facts


def test_extra_sacrifice_example() -> None:
    """Check the extra annual sacrifice for Offer A."""
    np.testing.assert_allclose(extra_sacrifice(np.array([90_000.0]), 0.04, 70_000.0), [16_400.0])


def test_leave_example() -> None:
    """Check that Offer A's 12 paid weeks cover months 12 to 14 of a leave starting at 12."""
    config = dataclasses.replace(OFFER_A, rsu_total_usd=0.0, bonus_target_pct=0.0)
    normal = _run(_job("primary_job", config), months=19)
    on_leave = _run(_job("primary_job", config), months=19, leave_from=12)

    for month in (12, 13, 14, 18):
        np.testing.assert_array_equal(_income(on_leave[month]), _income(normal[month]))
    for month in (15, 16, 17):
        np.testing.assert_array_equal(_income(on_leave[month]), np.full(N_PATHS, 750.0))
        np.testing.assert_array_equal(
            channel_total(on_leave[month].pension_contribution, "primary"),
            channel_total(normal[month].pension_contribution, "primary"),
        )


STEADY = dataclasses.replace(
    OFFER_A,
    rsu_total_usd=0.0,
    bonus_target_pct=0.0,
    salary_growth_mean=0.0,
    salary_growth_std=0.0,
)


def _net(salary: float) -> np.ndarray:
    """Return the monthly net pay of a salary under Offer A's pension."""
    net, _ = UK.net_pay(np.full(N_PATHS, salary), 0.04, np.zeros(N_PATHS), True)
    return net / 12.0


def test_a_new_job_replaces_the_previous_one() -> None:
    """Check that a later job takes over from its start month."""
    second = dataclasses.replace(STEADY, base_salary_gbp=60_000.0)
    ledgers = _run(_job("first", STEADY), _job("second", second, 6, 10), months=12)

    np.testing.assert_allclose(_income(ledgers[5]), _net(90_000.0))
    np.testing.assert_allclose(_income(ledgers[6]), _net(60_000.0))
    assert "primary" not in ledgers[10].net_income


def test_jobs_starting_in_the_same_month_are_rejected() -> None:
    """Check that two new jobs of one member cannot start together."""
    with pytest.raises(ConfigError, match="event 'second', timing.start"):
        _run(_job("first", OFFER_A, 4), _job("second", OFFER_A, 4))


def test_ending_a_job_forfeits_unvested_rsus_and_unpaid_bonus() -> None:
    """Check that nothing from an ended job is paid afterwards."""
    job = OFFER_A
    ended = _run(_job("first", job, 0, 3), months=13)
    replaced = _run(_job("first", job), _job("second", STEADY, 3), months=13)

    for ledger in ended[3:]:
        assert "primary" not in ledger.net_income
    np.testing.assert_allclose(_income(replaced[3]), _net(90_000.0))
    np.testing.assert_allclose(_income(replaced[12]), _net(90_000.0))


def test_consecutive_jobs_start_at_their_own_salary() -> None:
    """Check that a following job starts at its base salary and grows on its own anniversary."""
    steady = dataclasses.replace(
        OFFER_A,
        rsu_total_usd=0.0,
        bonus_target_pct=0.0,
        salary_growth_mean=0.1,
        salary_growth_std=0.0,
    )
    second = dataclasses.replace(steady, base_salary_gbp=60_000.0)
    ledgers = _run(_job("first", steady, 0, 6), _job("second", second, 6), months=19)

    def expected(salary: float) -> np.ndarray:
        net, _ = UK.net_pay(np.full(N_PATHS, salary), 0.04, np.zeros(N_PATHS), True)
        return net / 12.0

    np.testing.assert_allclose(_income(ledgers[6]), expected(60_000.0))
    np.testing.assert_allclose(_income(ledgers[12]), expected(60_000.0))
    np.testing.assert_allclose(_income(ledgers[18]), expected(66_000.0))


def test_flat_salary_pays_bonus_share_without_growth() -> None:
    """Check that flat salary stays fixed, pays the bonus share, and has no spillover."""
    ledgers = _run(_job("partner_job", FLAT), months=14)
    net, employee = UK.net_pay(np.full(N_PATHS, 90_000.0), 0.04, 0.0, True)

    np.testing.assert_allclose(_income(ledgers[13], "partner"), net / 12.0)
    assert np.all(_income(ledgers[3], "partner") > net / 12.0)
    np.testing.assert_allclose(
        channel_total(ledgers[0].pension_contribution, "partner"), (employee + 6_300.0) / 12.0
    )
    assert ledgers[0].pension_spillover == []


def test_income_cap_follows_the_member_across_jobs() -> None:
    """Check that a cap applies to each job the member holds and not while they have none."""
    cap = IncomeCap("primary", 70_000.0, 0, None)
    second = dataclasses.replace(STEADY, base_salary_gbp=100_000.0)
    ledgers = _run(_job("first", STEADY, 0, 3), _job("second", second, 5), _capped(cap), months=7)

    def capped(salary: float) -> np.ndarray:
        gross = np.full(N_PATHS, salary)
        net, _ = UK.net_pay(gross, 0.04, extra_sacrifice(gross, 0.04, 70_000.0), True)
        return net / 12.0

    np.testing.assert_allclose(_income(ledgers[2]), capped(90_000.0))
    assert INCOME_CAP_ACTIVE not in ledgers[3].facts
    np.testing.assert_allclose(_income(ledgers[5]), capped(100_000.0))


def test_income_cap_resolves_linked_months() -> None:
    """Check that a cap's start and end can refer to other events."""
    start = TimingReference("partner_job", "start", 0)
    end = TimingReference("partner_job", "end", 0)
    cap = IncomeCap("primary", 70_000.0, start, end)

    ledgers = _run(
        _job("primary_job", OFFER_A), _job("partner_job", FLAT, 2, 5), _capped(cap), months=6
    )

    assert INCOME_CAP_ACTIVE not in ledgers[1].facts
    assert INCOME_CAP_ACTIVE in ledgers[2].facts
    assert INCOME_CAP_ACTIVE in ledgers[4].facts
    assert INCOME_CAP_ACTIVE not in ledgers[5].facts


def test_income_cap_during_flat_salary_is_rejected() -> None:
    """Check that a cap cannot cover a flat-salary job's months."""
    job = _job("partner_job", FLAT, 0, 10)
    _run(job, _capped(IncomeCap("partner", 1.0, 10, None)), months=1)

    with pytest.raises(ConfigError, match=r"income_caps\[0\].member"):
        _run(job, _capped(IncomeCap("partner", 1.0, 9, None)), months=1)


@pytest.mark.parametrize(
    ("config", "message"),
    [
        (dataclasses.replace(OFFER_A, pay_rules="other"), "config.pay_rules"),
        (dataclasses.replace(FLAT, rsu_total_usd=1.0), "config.rsu_total_usd"),
    ],
)
def test_invalid_jobs_are_rejected(config: JobConfig, message: str) -> None:
    """Check that invalid pay rules are rejected."""
    with pytest.raises(ConfigError, match=message):
        _run(_job("job", config), months=1)


EMPTY = {
    name: None
    for name in (
        "salary_growth_mean",
        "salary_growth_std",
        "bonus_target_pct",
        "bonus_std",
        "bonus_max_pct",
        "bonus_month_of_year",
        "employee_pension_pct",
        "employer_pension_pct",
        "salary_sacrifice",
        "paid_parental_leave_weeks",
        "rsu_total_usd",
        "rsu_vest_years",
        "rsu_cliff_months",
    )
}


@pytest.mark.parametrize("pay_rules", ["full", "flat_salary"])
def test_empty_settings_mean_none(pay_rules: str) -> None:
    """Check that a job with every optional setting empty pays only its base salary."""
    config = dataclasses.replace(OFFER_A, **EMPTY, pay_rules=pay_rules)
    ledgers = _run(_job("primary_job", config), months=26, leave_from=20)
    net, _ = UK.net_pay(np.full(N_PATHS, 90_000.0), 0.0, 0.0, False)

    for month in (0, 3, 12, 19):
        np.testing.assert_allclose(_income(ledgers[month]), net / 12.0)
        pension = channel_total(ledgers[month].pension_contribution, "primary")
        np.testing.assert_array_equal(pension, np.zeros(N_PATHS))
    np.testing.assert_array_equal(_income(ledgers[20]), np.full(N_PATHS, 750.0))


def test_empty_growth_drops_its_variation() -> None:
    """Check that empty salary growth ignores a leftover variation."""
    config = dataclasses.replace(
        OFFER_A,
        salary_growth_mean=None,
        rsu_total_usd=None,
        bonus_target_pct=None,
    )
    ledgers = _run(_job("primary_job", config), months=25)

    np.testing.assert_array_equal(_income(ledgers[24]), _income(ledgers[0]))


def test_empty_salary_sacrifice_is_off() -> None:
    """Check that empty salary sacrifice pays like salary sacrifice turned off."""
    empty = _run(_job("job", dataclasses.replace(OFFER_A, salary_sacrifice=None)), months=1)
    off = _run(_job("job", dataclasses.replace(OFFER_A, salary_sacrifice=False)), months=1)

    np.testing.assert_array_equal(_income(empty[0]), _income(off[0]))


def test_empty_settings_load_as_null() -> None:
    """Check that empty job settings load from null values."""
    raw = dataclasses.asdict(dataclasses.replace(OFFER_A, **EMPTY))

    loaded = load_value(JobConfig, raw, "config", "household", "Example")

    assert loaded == dataclasses.replace(OFFER_A, **EMPTY)


@pytest.mark.parametrize("name", [name for names in DEPENDENTS.values() for name in names])
def test_dependents_are_required_with_their_main_setting(name: str) -> None:
    """Check that a dependent setting cannot be empty once its main setting is filled."""
    with pytest.raises(ConfigError, match=f"config.{name}"):
        _run(_job("job", dataclasses.replace(OFFER_A, **{name: None})), months=1)


def test_largest_bonus_limits_an_unvaried_bonus() -> None:
    """Check that the largest bonus still caps a bonus without variation."""
    config = dataclasses.replace(FLAT, bonus_target_pct=0.2, bonus_max_pct=0.1)
    config = dataclasses.replace(config, bonus_variation=False)
    ledgers = _run(_job("partner_job", config), months=4)
    net, _ = UK.net_pay(np.full(N_PATHS, 90_000.0), 0.04, 0.0, True)

    np.testing.assert_allclose(_income(ledgers[3], "partner"), net / 12.0 + 90_000.0 * 0.1 * 0.6)


def test_rsus_use_the_market_exchange_rate() -> None:
    """Check that RSUs convert at the market assumptions' exchange rate."""
    config = dataclasses.replace(OFFER_A, bonus_target_pct=None)
    event = _job("primary_job", config)
    base = _run(event, months=13)
    doubled = _run(event, months=13, priors=dataclasses.replace(PRIORS, usd_to_gbp=1.6))
    plain = _run(_job("primary_job", dataclasses.replace(config, rsu_total_usd=None)), months=13)

    def rsu(ledger: Ledger) -> np.ndarray:
        return adjusted_net_income(ledger, "primary") - adjusted_net_income(plain[12], "primary")

    assert np.all(rsu(base[12]) > 0)
    assert np.all(_income(base[12]) > _income(plain[12]))
    np.testing.assert_allclose(rsu(doubled[12]), 2 * rsu(base[12]))


SCHEMA = EventSchema(EventConfig, Timing, REGISTRY.config_types())
EXAMPLE = load_event_household(EARLIER_EXAMPLE, SCHEMA)
CURRENT = "members.primary.current_job"


def _with_current(
    job: CurrentJob, *events: EventConfig, overrides: tuple[Override, ...] = ()
) -> ResolvedScenario:
    """Return a scenario in which the primary member holds a current job."""
    primary, partner = EXAMPLE.household.members
    household = dataclasses.replace(
        EXAMPLE.household, members=(dataclasses.replace(primary, current_job=job), partner)
    )
    scenario = dataclasses.replace(EXAMPLE.scenarios[0], events=events, overrides=overrides)
    config = dataclasses.replace(
        EXAMPLE, household=household, shared_events=(), scenarios=(scenario,)
    )
    reloaded = event_household_from_mapping(event_household_to_mapping(config), SCHEMA)
    assert reloaded == config
    (resolved,) = resolve_scenarios(reloaded)
    return resolved


def _run_current(scenario: ResolvedScenario, months: int) -> list[Ledger]:
    """Run a scenario's jobs and return each month's ledger."""
    run = SimpleNamespace(
        priors=PRIORS,
        draws=DrawSource(1, N_PATHS),
        jurisdiction=UK,
        household=HOUSEHOLD,
        macro=flat_macro(N_PATHS),
    )
    timeline = Timeline(RunContext(scenario.view(HORIZON), N_PATHS, run), REGISTRY)
    ledgers = []
    for month in range(months):
        ledger = Ledger()
        context = MonthContext(month, SimpleNamespace(ledger=ledger))
        for phase in (Phase.PAY_GROWTH, Phase.PLANS, Phase.INCOME):
            timeline.step(phase, context)
        ledgers.append(ledger)
    return ledgers


def test_example_partner_has_a_current_job() -> None:
    """Check that the example's partner job is current and the offers start at month 0."""
    primary, partner = EXAMPLE.household.members
    assert primary.current_job is None
    assert partner.current_job.config.member == "partner"
    for scenario in resolve_scenarios(EXAMPLE):
        (offer,) = [e for e in scenario.events if e.type == "job"]
        assert offer.timing.start == 0


def test_current_job_grows_and_vests_from_month_0() -> None:
    """Check that a current job pays like a job event that starts at month 0."""
    job = OFFER_A
    current = _run_current(_with_current(CurrentJob(job)), 25)
    event = _run(_job("primary_job", job), months=25)

    for month in (0, 3, 12, 24):
        np.testing.assert_array_equal(_income(current[month]), _income(event[month]))


def test_new_job_replaces_the_current_job() -> None:
    """Check that a new job replaces the current job, also from month 0."""
    offer = dataclasses.replace(STEADY, base_salary_gbp=60_000.0)
    later = _run_current(_with_current(CurrentJob(STEADY), _job("offer", offer, 4)), 6)
    now = _run_current(_with_current(CurrentJob(STEADY), _job("offer", offer, 0)), 2)

    np.testing.assert_allclose(_income(later[3]), _net(90_000.0))
    np.testing.assert_allclose(_income(later[4]), _net(60_000.0))
    np.testing.assert_allclose(_income(now[0]), _net(60_000.0))


def test_current_job_end_leaves_no_job() -> None:
    """Check that a current job stops at its end."""
    ledgers = _run_current(_with_current(CurrentJob(STEADY, 5)), 6)

    assert "primary" in ledgers[4].net_income
    assert "primary" not in ledgers[5].net_income


@pytest.mark.parametrize(
    ("end", "override", "expected"),
    [
        (None, Override(f"{CURRENT}.base_salary_gbp", 50_000.0), (50_000.0, None)),
        (None, Override(f"{CURRENT}.end", 12), (90_000.0, 12)),
        (12, Override(f"{CURRENT}.end", None), (90_000.0, None)),
        (None, Override(CURRENT, None), None),
    ],
)
def test_scenarios_can_override_a_current_job(
    end: int | None, override: Override, expected: tuple[float, int | None] | None
) -> None:
    """Check that a scenario can change, end, extend, or remove a current job."""
    job = (
        _with_current(CurrentJob(STEADY, end), overrides=(override,))
        .household.members[0]
        .current_job
    )

    if expected is None:
        assert job is None
    else:
        assert (job.config.base_salary_gbp, job.end) == expected


@pytest.mark.parametrize(
    ("override", "key"),
    [
        (Override(CURRENT, 1.0), "overrides[0].value"),
        (Override(f"{CURRENT}.missing", 1.0), "overrides[0].key"),
        (Override(f"{CURRENT}.member", "partner"), "overrides[0].key"),
        (Override(f"{CURRENT}.base_salary_gbp", None), "overrides[0].value"),
    ],
)
def test_invalid_current_job_overrides_are_rejected(override: Override, key: str) -> None:
    """Check that a bad current job override names its key."""
    with pytest.raises(ConfigError) as caught:
        _with_current(CurrentJob(STEADY), overrides=(override,))
    assert caught.value.key == key


def test_invalid_current_jobs_are_located_on_the_member() -> None:
    """Check that errors in a current job name its household key."""
    bad = dataclasses.replace(STEADY, base_salary_gbp=-1.0)
    with pytest.raises(ConfigError) as caught:
        _with_current(CurrentJob(bad)).view(HORIZON)
    assert caught.value.key == f"{CURRENT}.base_salary_gbp"

    with pytest.raises(ConfigError) as caught:
        _with_current(CurrentJob(STEADY, 0)).view(HORIZON)
    assert caught.value.key == f"{CURRENT}.end"

    with pytest.raises(ConfigError, match=f"{CURRENT}.member"):
        _with_current(CurrentJob(FLAT))


NOTE_JOB = JobConfig(
    member="primary",
    base_salary_gbp=60_000.0,
    salary_growth_mean=0.0,
    salary_growth_std=0.0,
    bonus_target_pct=None,
    bonus_std=None,
    bonus_max_pct=None,
    bonus_month_of_year=None,
    employee_pension_pct=0.10,
    employer_pension_pct=0.10,
    salary_sacrifice=True,
    paid_parental_leave_weeks=0,
    rsu_total_usd=None,
    rsu_vest_years=None,
    rsu_cliff_months=None,
    pay_rules="full",
    bonus_net_share=0.6,
)


def _cash(ledger: Ledger, member: str = "primary") -> np.ndarray:
    """Return a member's cash income, counting pension spillover as cash."""
    return _income(ledger, member) + entries_total(ledger.pension_spillover)


def _pension(ledger: Ledger, member: str = "primary") -> np.ndarray:
    """Return a member's pension contribution in one month."""
    return channel_total(ledger.pension_contribution, member)


def test_example_jobs_leave_the_sign_on_bonus_empty() -> None:
    """Check that the example and a current job leave the sign-on bonus null."""
    for member in EXAMPLE.household.members:
        if member.current_job is not None:
            assert member.current_job.config.sign_on_bonus_gbp is None
    for scenario in EXAMPLE.scenarios:
        for event in scenario.events:
            if isinstance(event.config, JobConfig):
                assert event.config.sign_on_bonus_gbp is None
    loaded = load_value(JobConfig, dataclasses.asdict(OFFER_A), "config", "household", "Example")
    assert loaded.sign_on_bonus_gbp is None


def test_sign_on_bonus_cash_example() -> None:
    """Check that a cash sign-on bonus is paid only in the start month."""
    job = dataclasses.replace(NOTE_JOB, sign_on_bonus_gbp=10_000.0)
    start = _run(_job("offer", job), months=8)
    later = _run(_job("offer", job, 6), months=8)
    plain = _run(_job("offer", NOTE_JOB), months=8)
    later_plain = _run(_job("offer", NOTE_JOB, 6), months=8)

    np.testing.assert_allclose(_cash(start[0]) - _cash(plain[0]), 5_800.0)
    np.testing.assert_allclose(_cash(start[1]) - _cash(plain[1]), 0.0)
    np.testing.assert_allclose(_cash(later[6]) - _cash(later_plain[6]), 5_800.0)
    np.testing.assert_allclose(_cash(later[5]) - _cash(later_plain[5]), 0.0)


def test_sign_on_bonus_income_cap_example() -> None:
    """Check that an active income cap pays the sign-on bonus into the pension."""
    job = dataclasses.replace(NOTE_JOB, sign_on_bonus_gbp=2_000.0)
    cap = _capped(IncomeCap("primary", 48_000.0, 0, None))
    ledgers = _run(_job("offer", job), cap, months=2)
    plain = _run(_job("offer", NOTE_JOB), cap, months=2)

    np.testing.assert_allclose(_pension(plain[0]), 1_500.0)
    np.testing.assert_allclose(_pension(ledgers[0]), 3_500.0)
    np.testing.assert_allclose(_cash(ledgers[0]), _cash(plain[0]))


def test_one_off_contribution_within_the_yearly_allowance_example() -> None:
    """Check that a one-off contribution above a twelfth of the allowance is not spilled."""
    job = dataclasses.replace(NOTE_JOB, sign_on_bonus_gbp=10_000.0)
    cap = _capped(IncomeCap("primary", 48_000.0, 0, None))
    ledgers = _run(_job("offer", job), cap, months=1)
    plain = _run(_job("offer", NOTE_JOB), cap, months=1)

    np.testing.assert_allclose(_pension(ledgers[0]), 11_500.0)
    np.testing.assert_allclose(_cash(ledgers[0]), _cash(plain[0]))


def test_variable_pay_below_the_cap_example() -> None:
    """Check that variable pay below the cap is taxed and paid as cash."""
    job = dataclasses.replace(NOTE_JOB, sign_on_bonus_gbp=10_000.0)
    cap = _capped(IncomeCap("primary", 100_000.0, 0, None))
    ledgers = _run(_job("offer", job), cap, months=1)
    plain = _run(_job("offer", NOTE_JOB), cap, months=1)

    np.testing.assert_allclose(_pension(ledgers[0]), 1_000.0)
    np.testing.assert_allclose(_cash(ledgers[0]) - _cash(plain[0]), 5_800.0)
    np.testing.assert_allclose(adjusted_net_income(ledgers[0], "primary"), 64_000.0)


def test_sign_on_bonus_after_the_cap_ends_example() -> None:
    """Check that a sign-on bonus is paid as cash in the month the income cap ends."""
    job = dataclasses.replace(NOTE_JOB, sign_on_bonus_gbp=10_000.0)
    cap = _capped(IncomeCap("primary", 48_000.0, 0, 6))
    ledgers = _run(_job("offer", job, 6), cap, months=7)
    plain = _run(_job("offer", NOTE_JOB, 6), cap, months=7)

    np.testing.assert_allclose(_cash(ledgers[6]) - _cash(plain[6]), 5_800.0)


def test_sign_on_bonus_with_an_annual_bonus_example() -> None:
    """Check that a sign-on bonus and an annual bonus in one month both go into the pension."""
    job = dataclasses.replace(
        NOTE_JOB,
        bonus_target_pct=0.05,
        bonus_std=0.0,
        bonus_max_pct=0.05,
        bonus_month_of_year=0,
        bonus_variation=False,
        sign_on_bonus_gbp=2_000.0,
    )
    without = dataclasses.replace(job, sign_on_bonus_gbp=None)
    cap = _capped(IncomeCap("primary", 48_000.0, 0, None))
    ledgers = _run(_job("offer", job), cap, months=1)
    plain = _run(_job("offer", without), cap, months=1)

    np.testing.assert_allclose(_pension(plain[0]), 4_500.0)
    np.testing.assert_allclose(_pension(ledgers[0]) - _pension(plain[0]), 2_000.0)
    np.testing.assert_allclose(_cash(ledgers[0]), _cash(plain[0]))


def test_sign_on_bonus_flat_salary_example() -> None:
    """Check that a flat-salary job pays the sign-on bonus at its bonus net share."""
    job = dataclasses.replace(
        NOTE_JOB, pay_rules="flat_salary", bonus_net_share=0.6, sign_on_bonus_gbp=10_000.0
    )
    ledgers = _run(_job("offer", job), months=2)
    plain = _run(_job("offer", dataclasses.replace(job, sign_on_bonus_gbp=None)), months=2)

    np.testing.assert_allclose(_cash(ledgers[0]) - _cash(plain[0]), 6_000.0)
    np.testing.assert_allclose(_cash(ledgers[1]) - _cash(plain[1]), 0.0)


def test_sign_on_bonus_parental_leave_example() -> None:
    """Check that a sign-on bonus is paid in full during paid and unpaid parental leave."""
    unpaid = dataclasses.replace(NOTE_JOB, sign_on_bonus_gbp=10_000.0)
    paid = dataclasses.replace(unpaid, paid_parental_leave_weeks=12)
    flat = dataclasses.replace(unpaid, pay_rules="flat_salary", bonus_net_share=0.6)
    unpaid_ledgers = _run(_job("offer", unpaid, 12), months=13, leave_from=12)
    paid_ledgers = _run(_job("offer", paid, 12), months=13, leave_from=12)
    paid_plain = _run(
        _job("offer", dataclasses.replace(paid, sign_on_bonus_gbp=None), 12),
        months=13,
        leave_from=12,
    )
    flat_ledgers = _run(_job("offer", flat, 12), months=13, leave_from=12)

    np.testing.assert_allclose(_cash(unpaid_ledgers[12]), 6_550.0)
    np.testing.assert_allclose(_cash(flat_ledgers[12]), 6_750.0)
    np.testing.assert_allclose(_cash(paid_ledgers[12]) - _cash(paid_plain[12]), 5_800.0)


def test_current_job_rejects_a_sign_on_bonus() -> None:
    """Check that a current job cannot set a sign-on bonus, including zero."""
    for amount in (0.0, 10_000.0):
        with pytest.raises(ConfigError) as caught:
            _with_current(CurrentJob(dataclasses.replace(STEADY, sign_on_bonus_gbp=amount))).view(
                HORIZON
            )
        assert caught.value.key == f"{CURRENT}.sign_on_bonus_gbp"


def test_a_negative_sign_on_bonus_is_rejected() -> None:
    """Check that a New job's sign-on bonus cannot be negative."""
    with pytest.raises(ConfigError, match="config.sign_on_bonus_gbp"):
        _run(_job("offer", dataclasses.replace(NOTE_JOB, sign_on_bonus_gbp=-1.0)), months=1)


def test_income_cap_applies_to_a_current_job() -> None:
    """Check that a cap covers a current job and the job that replaces it."""
    cap = _capped(IncomeCap("primary", 70_000.0, 0, 8))
    ledgers = _run_current(_with_current(CurrentJob(STEADY), _job("offer", STEADY, 4), cap), 9)

    assert all(INCOME_CAP_ACTIVE in ledger.facts for ledger in ledgers[:8])
    assert INCOME_CAP_ACTIVE not in ledgers[8].facts
    np.testing.assert_array_equal(_income(ledgers[3]), _income(ledgers[4]))
    assert np.all(_income(ledgers[3]) < _net(90_000.0))


BARE = dataclasses.replace(NOTE_JOB, employee_pension_pct=0.0, employer_pension_pct=0.0)


def _with_bonus(job: JobConfig, salary: float, bonus: float, month: int = 3) -> JobConfig:
    """Return a job with a fixed salary and a fixed annual bonus."""
    share = bonus / salary
    return dataclasses.replace(
        job,
        base_salary_gbp=salary,
        bonus_target_pct=share,
        bonus_std=0.0,
        bonus_max_pct=share,
        bonus_month_of_year=month,
        bonus_variation=False,
    )


def _extra_cash(job: JobConfig, *events: EventConfig, month: int = 0) -> np.ndarray:
    """Return the cash that a job's variable pay adds in `month`."""
    plain = dataclasses.replace(job, sign_on_bonus_gbp=None, bonus_target_pct=None)
    paid = _run(_job("offer", job), *events, months=month + 1)[month]
    unpaid = _run(_job("offer", plain), *events, months=month + 1)[month]
    return _cash(paid) - _cash(unpaid)


@pytest.mark.parametrize(
    ("salary", "variable", "cash"),
    [
        (30_000.0, 5_000.0, 3_600.00),
        (45_000.0, 10_000.0, 6_537.80),
        (60_000.0, 10_000.0, 5_800.00),
        (100_000.0, 10_000.0, 3_800.00),
        (120_000.0, 10_000.0, 4_529.00),
        (150_000.0, 10_000.0, 5_300.00),
    ],
)
def test_marginal_tax_examples(salary: float, variable: float, cash: float) -> None:
    """Check that variable pay is taxed at the marginal rates above salary."""
    job = dataclasses.replace(BARE, base_salary_gbp=salary, sign_on_bonus_gbp=variable)

    np.testing.assert_allclose(_extra_cash(job), cash, atol=0.005)


def test_two_payments_in_one_year_example() -> None:
    """Check that payments stack within a year and the total resets in the next."""
    job = dataclasses.replace(_with_bonus(BARE, 45_000.0, 5_000.0), sign_on_bonus_gbp=5_000.0)
    ledgers = _run(_job("offer", job), months=16)
    salary = _cash(ledgers[1])

    np.testing.assert_allclose(_cash(ledgers[0]) - salary, 3_600.0)
    np.testing.assert_allclose(_cash(ledgers[3]) - salary, 2_937.8)
    np.testing.assert_allclose(_cash(ledgers[15]) - salary, 3_600.0)
    np.testing.assert_allclose(adjusted_net_income(ledgers[11], "primary"), 55_000.0)
    np.testing.assert_allclose(adjusted_net_income(ledgers[12], "primary"), 45_000.0)


def test_taxed_pay_carries_over_to_a_new_job() -> None:
    """Check that the year's taxed variable pay follows the member into a new job."""
    first = dataclasses.replace(BARE, base_salary_gbp=45_000.0, sign_on_bonus_gbp=5_000.0)
    ledgers = _run(_job("first", first), _job("second", first, 3), months=5)

    np.testing.assert_allclose(_cash(ledgers[3]) - _cash(ledgers[4]), 2_937.8)


def test_variable_pay_without_salary_sacrifice_example() -> None:
    """Check that National Insurance starts from gross salary without salary sacrifice."""
    job = dataclasses.replace(
        BARE,
        base_salary_gbp=50_000.0,
        employee_pension_pct=0.10,
        salary_sacrifice=False,
        sign_on_bonus_gbp=5_000.0,
    )

    np.testing.assert_allclose(_extra_cash(job), 3_883.8)
    np.testing.assert_allclose(
        adjusted_net_income(_run(_job("offer", job), months=1)[0], "primary"), 50_000.0
    )


FIVE_EACH = dataclasses.replace(NOTE_JOB, employee_pension_pct=0.05, employer_pension_pct=0.05)


@pytest.mark.parametrize(("sacrifice", "cash"), [(True, 8_410.0), (False, 8_300.0)])
def test_variable_pay_partly_above_the_cap_example(sacrifice: bool, cash: float) -> None:
    """Check that only the part above the cap goes into the pension."""
    job = dataclasses.replace(
        _with_bonus(FIVE_EACH, 90_000.0, 20_000.0), salary_sacrifice=sacrifice
    )
    cap = _capped(IncomeCap("primary", 100_000.0, 0, None))
    ledgers = _run(_job("offer", job), cap, months=4)

    np.testing.assert_allclose(adjusted_net_income(ledgers[2], "primary"), 85_500.0)
    np.testing.assert_allclose(_cash(ledgers[3]) - _cash(ledgers[2]), cash)
    np.testing.assert_allclose(_pension(ledgers[3]), 6_250.0)
    np.testing.assert_allclose(adjusted_net_income(ledgers[3], "primary"), 100_000.0)


def test_variable_pay_fully_above_the_cap_example() -> None:
    """Check that all variable pay goes into the pension when salary is at the cap."""
    job = _with_bonus(FIVE_EACH, 110_000.0, 10_000.0)
    ledgers = _run(_job("offer", job), _capped(IncomeCap("primary", 100_000.0, 0, None)), months=12)

    np.testing.assert_allclose(_pension(ledgers[3]), 11_291.67, atol=0.005)
    np.testing.assert_allclose(sum(_pension(ledger) for ledger in ledgers), 25_500.0)


def test_used_up_allowance_example() -> None:
    """Check that regular contributions come first and the excess is taxed."""
    job = _with_bonus(NOTE_JOB, 150_000.0, 10_000.0)
    ledgers = _run(_job("offer", job), _capped(IncomeCap("primary", 100_000.0, 0, None)), months=13)

    np.testing.assert_allclose(_cash(ledgers[3]) - _cash(ledgers[2]), 3_800.0)
    np.testing.assert_allclose(_cash(ledgers[10]), _cash(ledgers[2]))
    np.testing.assert_allclose(_cash(ledgers[11]) - _cash(ledgers[2]), 1_900.0)
    np.testing.assert_allclose(sum(_pension(ledger) for ledger in ledgers[:12]), 60_000.0)
    np.testing.assert_allclose(adjusted_net_income(ledgers[11], "primary"), 115_000.0)
    np.testing.assert_allclose(_pension(ledgers[12]), _pension(ledgers[0]))


def test_variable_pay_leaves_room_for_later_regular_contributions() -> None:
    """Check that capped variable pay uses only the allowance the year has spare."""
    job = dataclasses.replace(NOTE_JOB, sign_on_bonus_gbp=50_000.0)
    ledgers = _run(_job("offer", job), _capped(IncomeCap("primary", 48_000.0, 0, None)), months=12)

    np.testing.assert_allclose(_pension(ledgers[0]), 1_500.0 + 42_000.0)
    np.testing.assert_allclose(_pension(ledgers[11]), 1_500.0)
    np.testing.assert_allclose(adjusted_net_income(ledgers[0], "primary"), 56_000.0)


def test_adjusted_net_income_for_flat_salary_and_without_a_job() -> None:
    """Check that flat salary counts gross bonuses and a member without a job has none."""
    job = dataclasses.replace(_with_bonus(NOTE_JOB, 60_000.0, 6_000.0), pay_rules="flat_salary")
    ledgers = _run(_job("offer", job, 0, 5), months=6)

    np.testing.assert_allclose(adjusted_net_income(ledgers[2], "primary"), 54_000.0)
    np.testing.assert_allclose(adjusted_net_income(ledgers[4], "primary"), 60_000.0)
    assert adjusted_net_income(ledgers[4], "partner") == 0.0
    assert "partner" not in ledgers[4].facts[ADJUSTED_NET_INCOME]
    assert adjusted_net_income(ledgers[5], "primary") == 0.0
