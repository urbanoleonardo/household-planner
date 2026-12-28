"""Tests for the `job` primitive."""

import dataclasses
from types import SimpleNamespace

import numpy as np
import pytest

from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    MarketPriors,
    load_market_priors,
    load_value,
)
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
from household_planner.events.job import (
    DEPENDENTS,
    INCOME_CAP_ACTIVE,
    PARENTAL_LEAVE,
    IncomeCap,
    JobConfig,
    LeaveFact,
    extra_sacrifice,
)
from household_planner.events.timeline import Timeline, resolve_scenario
from household_planner.jurisdictions.uk import UKJurisdiction
from household_planner.ledger import Ledger, channel_total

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
    income_cap=IncomeCap(True, 70_000.0, 72),
    pay_rules="full",
    bonus_net_share=0.0,
)
NO_CAP = IncomeCap(False, 0.0, None)
FLAT = dataclasses.replace(
    OFFER_A,
    member="partner",
    rsu_total_usd=0.0,
    income_cap=NO_CAP,
    pay_rules="flat_salary",
    bonus_net_share=0.6,
)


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
    run = SimpleNamespace(priors=priors, draws=DrawSource(1, N_PATHS), jurisdiction=UK)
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
    ledgers = _run(_job("primary_job", OFFER_A), months=73)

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


def test_overlapping_jobs_are_rejected() -> None:
    """Check that one member cannot hold two jobs in the same month."""
    with pytest.raises(ConfigError, match="job:primary"):
        _run(_job("first", OFFER_A, 0, 48), _job("second", OFFER_A, 36, None))


def test_consecutive_jobs_start_at_their_own_salary() -> None:
    """Check that a following job starts at its base salary and grows on its own anniversary."""
    steady = dataclasses.replace(
        OFFER_A,
        rsu_total_usd=0.0,
        bonus_target_pct=0.0,
        income_cap=NO_CAP,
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


def test_disabled_income_cap_ignores_its_end() -> None:
    """Check that a disabled cap's end is neither resolved nor validated."""
    missing = TimingReference("nobody", "childcare_end", 0)
    config = dataclasses.replace(OFFER_A, income_cap=IncomeCap(False, 70_000.0, missing))

    ledgers = _run(_job("primary_job", config), months=1)

    assert INCOME_CAP_ACTIVE not in ledgers[0].facts


def test_enabled_income_cap_resolves_its_end() -> None:
    """Check that an enabled cap can end at another event's milestone."""
    end = TimingReference("partner_job", "end", 0)
    config = dataclasses.replace(OFFER_A, income_cap=IncomeCap(True, 70_000.0, end))

    ledgers = _run(_job("primary_job", config), _job("partner_job", FLAT, 0, 5), months=6)

    assert INCOME_CAP_ACTIVE in ledgers[4].facts
    assert INCOME_CAP_ACTIVE not in ledgers[5].facts


@pytest.mark.parametrize(
    ("config", "message"),
    [
        (dataclasses.replace(OFFER_A, pay_rules="other"), "config.pay_rules"),
        (dataclasses.replace(FLAT, rsu_total_usd=1.0), "config.rsu_total_usd"),
        (dataclasses.replace(FLAT, income_cap=IncomeCap(True, 1.0, None)), "income_cap.enabled"),
        (
            dataclasses.replace(
                OFFER_A, income_cap=IncomeCap(True, 1.0, TimingReference("nobody", "end", 0))
            ),
            "config.income_cap.end",
        ),
    ],
)
def test_invalid_jobs_are_rejected(config: JobConfig, message: str) -> None:
    """Check that invalid pay rules and cap ends are rejected."""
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
    config = dataclasses.replace(OFFER_A, **EMPTY, income_cap=NO_CAP, pay_rules=pay_rules)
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
        income_cap=NO_CAP,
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
    raw = dataclasses.asdict(dataclasses.replace(OFFER_A, **EMPTY, income_cap=NO_CAP))

    loaded = load_value(JobConfig, raw, "config", "household", "Example")

    assert loaded == dataclasses.replace(OFFER_A, **EMPTY, income_cap=NO_CAP)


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
    config = dataclasses.replace(OFFER_A, bonus_target_pct=None, income_cap=NO_CAP)
    event = _job("primary_job", config)
    base = _run(event, months=13)
    doubled = _run(event, months=13, priors=dataclasses.replace(PRIORS, usd_to_gbp=1.6))
    plain = _run(_job("primary_job", dataclasses.replace(config, rsu_total_usd=None)), months=13)

    rsu = _income(base[12]) - _income(plain[12])
    assert np.all(rsu > 0)
    np.testing.assert_allclose(_income(doubled[12]) - _income(plain[12]), 2 * rsu)
