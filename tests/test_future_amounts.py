"""Tests for carrying future amounts forward with inflation."""

import dataclasses
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    EventSchema,
    GrowthSetting,
    load_event_household,
    load_market_priors,
    load_value,
)
from household_planner.config_io import event_household_from_mapping, event_household_to_mapping
from household_planner.config_migration import migrate_household
from household_planner.draws import DrawSource
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, MonthContext, Phase, RunContext, Timing
from household_planner.events.child import ChildConfig, IncomeCap
from household_planner.events.job import INCOME_CAP_ACTIVE, JobConfig, extra_sacrifice
from household_planner.events.timeline import Timeline, resolve_scenario
from household_planner.fits import read_fit
from household_planner.growth import (
    carry_forward,
    carry_forward_factor,
    typical_carry_forward_factor,
)
from household_planner.jurisdictions.uk import UKJurisdiction
from household_planner.ledger import Ledger, Outflow, channel_total, entries_total
from household_planner.macro import Inflation
from tests.synthetic_fits import FITS_FOLDER

HORIZON = 120
N_PATHS = 4
PRIORS = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
UK = UKJurisdiction()
SCHEMA = EventSchema(EventConfig, Timing, REGISTRY.config_types())
HOUSEHOLD = SimpleNamespace(declare_account=lambda *args, **kwargs: None)

PLAIN = JobConfig(
    member="primary",
    base_salary_gbp=50_000.0,
    salary_growth_mean=None,
    salary_growth_std=None,
    bonus_target_pct=None,
    bonus_std=None,
    bonus_max_pct=None,
    bonus_month_of_year=None,
    employee_pension_pct=0.0,
    employer_pension_pct=0.0,
    salary_sacrifice=False,
    paid_parental_leave_weeks=0,
    rsu_total_usd=None,
    rsu_vest_years=None,
    rsu_cliff_months=None,
    pay_rules="full",
    bonus_net_share=0.0,
    amount_basis="today",
)
CHILD = ChildConfig(
    parental_leave=(),
    childcare_start_age_months=0,
    childcare_end_age_months=60,
    childcare_early_monthly_gbp=1_000.0,
    childcare_late_monthly_gbp=1_000.0,
    childcare_fee_change_age_months=36,
    childcare_support_monthly_gbp=150.0,
    income_caps=(),
    after_childcare_monthly_gbp=0.0,
    savings_start_age_months=0,
    savings_monthly_gbp=0.0,
)


def _inflation(month: int, yearly: float | np.ndarray = 0.03) -> Inflation:
    """Return constant yearly inflation for `month`."""
    annual = np.broadcast_to(np.asarray(yearly, dtype=float), (N_PATHS,)).copy()
    monthly = (1.0 + annual) ** (1.0 / 12.0) - 1.0
    return Inflation(annual, monthly, (1.0 + annual) ** ((month + 1) / 12.0))


def _job(event_id: str, config: JobConfig, start: int = 0) -> EventConfig:
    """Return a job event."""
    return EventConfig(event_id, "job", event_id, Timing(start, None), config)


def _run(
    *events: EventConfig,
    months: int,
    yearly: float | np.ndarray = 0.03,
    priors: Any = PRIORS,
) -> list[Ledger]:
    """Run events under constant inflation and return each month's ledger."""
    view = resolve_scenario(events, HORIZON, "Example", ("primary", "partner"), REGISTRY)
    run = SimpleNamespace(
        priors=priors, draws=DrawSource(1, N_PATHS), jurisdiction=UK, household=HOUSEHOLD
    )
    timeline = Timeline(RunContext(view, N_PATHS, run), REGISTRY)
    ledgers = []
    for month in range(months):
        ledger = Ledger()
        context = MonthContext(
            month, SimpleNamespace(ledger=ledger, inflation=_inflation(month, yearly))
        )
        for phase in (Phase.PAY_GROWTH, Phase.PLANS, Phase.INCOME, Phase.SPENDING):
            timeline.step(phase, context)
        ledgers.append(ledger)
    return ledgers


def _income(ledger: Ledger, member: str = "primary") -> np.ndarray:
    """Return a member's net income in one month."""
    return channel_total(ledger.net_income, member)


def _net(salary: float) -> np.ndarray:
    """Return the monthly net pay of a salary with no pension contribution."""
    net, _ = UK.net_pay(np.full(N_PATHS, salary), 0.0, np.zeros(N_PATHS), False)
    return net / 12.0


def _cash(ledger: Ledger) -> np.ndarray:
    """Return cash income, counting pension spillover as cash."""
    return _income(ledger) + entries_total(ledger.pension_spillover)


def test_typical_factor_matches_the_illustrative_example() -> None:
    """Check the note's typical factor from the saved CPI fit at month 24."""
    fit = read_fit(FITS_FOLDER / "cpi.json")
    factor = typical_carry_forward_factor(PRIORS, 24, fit)
    assert factor > 1.0
    assert typical_carry_forward_factor(PRIORS, 0, fit) == 1.0


def test_carry_forward_factor_matches_the_note() -> None:
    """Check the CPI factor at months 0, 6, 12, and 24 with 3% inflation."""
    np.testing.assert_allclose(carry_forward_factor(_inflation(0)), 1.0)
    np.testing.assert_allclose(carry_forward_factor(_inflation(6)), 1.03**0.5)
    np.testing.assert_allclose(carry_forward_factor(_inflation(12)), 1.03)
    np.testing.assert_allclose(carry_forward_factor(_inflation(24)), 1.03**2)


def test_month_0_salary_stays_unchanged() -> None:
    """Check that a job starting at month 0 keeps a £50,000 salary."""
    ledgers = _run(_job("offer", PLAIN), months=1)

    np.testing.assert_allclose(_income(ledgers[0]), _net(50_000.0))


@pytest.mark.parametrize(
    ("start", "salary"),
    [(6, 50_744.46), (12, 51_500.0), (24, 53_045.0)],
)
def test_salary_is_carried_to_the_start_month(start: int, salary: float) -> None:
    """Check that a later £50,000 salary is scaled by CPI before the start month."""
    ledgers = _run(_job("offer", PLAIN, start), months=start + 1)

    np.testing.assert_allclose(_income(ledgers[start]), _net(salary), rtol=1e-6)


def test_fixed_raise_applies_to_the_scaled_salary() -> None:
    """Check that a 2% raise turns the scaled month-12 salary into £52,530 at month 24."""
    job = dataclasses.replace(PLAIN, growth=GrowthSetting("fixed", 0.02))
    ledgers = _run(_job("offer", job, 12), months=25)

    np.testing.assert_allclose(_income(ledgers[12]), _net(51_500.0))
    np.testing.assert_allclose(_income(ledgers[24]), _net(52_530.0))


def test_linked_raise_counts_cpi_since_the_job_started() -> None:
    """Check that CPI plus 1% turns the scaled month-12 salary into £53,560 at month 24."""
    job = dataclasses.replace(PLAIN, growth=GrowthSetting("linked", 0.01))
    ledgers = _run(_job("offer", job, 12), months=25)

    np.testing.assert_allclose(_income(ledgers[24]), _net(53_560.0))


def test_flat_salary_uses_the_scaled_salary() -> None:
    """Check that a flat-salary job starting at month 12 pays the scaled salary."""
    job = dataclasses.replace(PLAIN, pay_rules="flat_salary")
    ledgers = _run(_job("offer", job, 12), months=13)

    np.testing.assert_allclose(_income(ledgers[12]), _net(51_500.0))


def test_sign_on_bonus_is_carried_forward() -> None:
    """Check that a £5,000 sign-on bonus for a job at month 12 is £5,150 before tax."""
    job = dataclasses.replace(PLAIN, sign_on_bonus_gbp=5_000.0)
    ledgers = _run(_job("offer", job, 12), months=13)
    plain = _run(_job("offer", PLAIN, 12), months=13)
    kept = 0.58  # 40% Income Tax and 2% National Insurance

    np.testing.assert_allclose(_cash(ledgers[12]) - _cash(plain[12]), 5_150.0 * kept)


def test_rsu_grant_is_carried_forward() -> None:
    """Check that a US$20,000 grant at month 12 vests at £4,120 a year."""
    job = dataclasses.replace(
        PLAIN,
        rsu_total_usd=20_000.0,
        rsu_vest_years=4,
        rsu_cliff_months=12,
    )
    priors = dataclasses.replace(
        PRIORS, rsu_value_multiplier_mean=1.0, rsu_value_multiplier_std=0.0
    )
    ledgers = _run(_job("offer", job, 12), months=25, priors=priors)
    plain = _run(_job("offer", PLAIN, 12), months=25, priors=priors)
    kept = 0.58  # 40% Income Tax and 2% National Insurance

    np.testing.assert_allclose(_cash(ledgers[24]) - _cash(plain[24]), 4_120.0 * kept)


def test_falling_prices_reduce_a_later_salary() -> None:
    """Check that CPI of -1% for a year turns a £50,000 salary at month 12 into £49,500."""
    ledgers = _run(_job("offer", PLAIN, 12), months=13, yearly=-0.01)

    np.testing.assert_allclose(_income(ledgers[12]), _net(49_500.0))


def test_income_cap_stays_at_the_figure_entered() -> None:
    """Check that a scaled £80,000 salary adds £2,400 of yearly sacrifice under an £80,000 cap."""
    job = dataclasses.replace(PLAIN, base_salary_gbp=80_000.0)
    cap = EventConfig(
        "child_1",
        "child",
        "child_1",
        Timing(0, None),
        dataclasses.replace(CHILD, income_caps=(IncomeCap("primary", 80_000.0, 0, None),)),
    )
    ledgers = _run(_job("offer", job, 12), cap, months=13)

    np.testing.assert_allclose(extra_sacrifice(np.array([82_400.0]), 0.0, 80_000.0), [2_400.0])
    assert ledgers[12].facts[INCOME_CAP_ACTIVE] == {"primary"}
    np.testing.assert_allclose(
        channel_total(ledgers[12].pension_contribution, "primary"),
        2_400.0 / 12.0,
    )


def test_childcare_support_stays_at_the_figure_entered() -> None:
    """Check that a £1,000 fee grows with CPI and £150 of support does not."""
    job = dataclasses.replace(PLAIN, base_salary_gbp=80_000.0)
    cap = EventConfig(
        "child_1",
        "child",
        "child_1",
        Timing(0, None),
        dataclasses.replace(CHILD, income_caps=(IncomeCap("primary", 80_000.0, 0, None),)),
    )
    partner = _job("partner_job", dataclasses.replace(PLAIN, member="partner"))
    ledgers = _run(_job("offer", job), partner, cap, months=25)
    fee = 1_000.0 * float((1.03) ** (25 / 12))

    assert fee == pytest.approx(1_063.52, abs=0.005)
    np.testing.assert_allclose(channel_total(ledgers[24].outflow, Outflow.CHILD), fee - 150.0)


def test_start_month_basis_keeps_the_entered_salary() -> None:
    """Check that a start-month salary at month 12 stays £50,000."""
    job = dataclasses.replace(PLAIN, amount_basis="start_month")
    ledgers = _run(_job("offer", job, 12), months=13)

    np.testing.assert_allclose(_income(ledgers[12]), _net(50_000.0))


def test_each_path_uses_its_own_factor() -> None:
    """Check that later salaries follow each path's CPI."""
    yearly = np.array([0.01, 0.02, 0.03, 0.04])
    ledgers = _run(_job("offer", PLAIN, 12), months=13, yearly=yearly)
    expected = np.array([_net(50_000.0 * (1.0 + rate))[0] for rate in yearly])

    np.testing.assert_allclose(_income(ledgers[12]), expected)


def test_the_factor_is_not_updated_after_the_start_month() -> None:
    """Check that pay after the start month keeps the start-month factor."""
    ledgers = _run(_job("offer", PLAIN, 12), months=15)

    np.testing.assert_allclose(_income(ledgers[12]), _net(51_500.0))
    np.testing.assert_allclose(_income(ledgers[14]), _net(51_500.0))


def test_reusable_factor_scales_later_event_amounts() -> None:
    """Check the note's Spending change and New home amounts with the shared factor."""
    month_12 = carry_forward(200.0, _inflation(12))
    grown = month_12 * (1.06 ** (1 / 12))
    later = month_12 * (1.06 ** (12 / 12))
    cpi_item = 200.0 * float(_inflation(12).cumulative[0])
    month_60 = _inflation(60)
    month_48 = _inflation(48)

    np.testing.assert_allclose(month_12, 206.0)
    np.testing.assert_allclose(grown, 207.00, atol=0.005)
    np.testing.assert_allclose(later, 218.36, atol=0.005)
    np.testing.assert_allclose(cpi_item, 206.51, atol=0.005)
    np.testing.assert_allclose(carry_forward(400_000.0, month_60), 463_709.63, atol=0.005)
    np.testing.assert_allclose(carry_forward(2_500.0, month_60), 2_898.19, atol=0.005)
    np.testing.assert_allclose(carry_forward(8_000.0, month_60), 9_274.19, atol=0.005)
    np.testing.assert_allclose(carry_forward(15_000.0, month_60), 17_389.11, atol=0.005)
    np.testing.assert_allclose(carry_forward(400_000.0, month_48), 450_203.52, atol=0.005)


def test_missing_amount_basis_is_start_month() -> None:
    """Check that a job without amount_basis keeps the entered later salary."""
    values = dataclasses.asdict(PLAIN)
    values.pop("amount_basis")
    loaded = load_value(JobConfig, values, "config", "household", "Example")
    example = load_event_household(DEFAULT_CONFIG_FOLDER / "example_household.yaml", SCHEMA)

    assert loaded.amount_basis == "start_month"
    for scenario in example.scenarios:
        for event in scenario.events:
            if isinstance(event.config, JobConfig):
                assert event.config.amount_basis == "start_month"


def test_export_writes_each_new_job_basis() -> None:
    """Check that saving a config writes each New job's amount basis."""
    household = load_event_household(DEFAULT_CONFIG_FOLDER / "example_household.yaml", SCHEMA)
    raw = event_household_to_mapping(household)

    for scenario in raw["scenarios"]:
        for event in scenario["events"]:
            if event["type"] == "job":
                assert event["config"]["amount_basis"] == "start_month"
    today = dataclasses.replace(household.scenarios[0].events[0].config, amount_basis="today")
    changed = dataclasses.replace(
        household,
        scenarios=(
            dataclasses.replace(
                household.scenarios[0],
                events=(
                    dataclasses.replace(household.scenarios[0].events[0], config=today),
                    *household.scenarios[0].events[1:],
                ),
            ),
            *household.scenarios[1:],
        ),
    )
    written = event_household_to_mapping(changed)
    assert written["scenarios"][0]["events"][0]["config"]["amount_basis"] == "today"
    assert event_household_from_mapping(written, SCHEMA) == changed


def test_an_unknown_amount_basis_is_rejected() -> None:
    """Check that any other amount basis names the scenario, event, and key."""
    job = dataclasses.replace(PLAIN, amount_basis="later")
    with pytest.raises(ConfigError, match="scenario 'Example', event 'offer', config.amount_basis"):
        resolve_scenario((_job("offer", job),), HORIZON, "Example", ("primary",), REGISTRY)


def test_converted_new_jobs_store_the_start_month_basis() -> None:
    """Check that converting an earlier config stores start_month on each New job."""
    import copy

    from tests.test_config_migration import _earlier

    raw = _earlier()
    partner = next(event for event in raw["shared_events"] if event["id"] == "partner_job")
    partner["timing"]["end"] = 24
    later = copy.deepcopy(partner)
    later |= {"id": "later_job", "name": "Later offer", "timing": {"start": 24, "end": None}}
    raw["shared_events"].append(later)

    migrated = migrate_household(raw)
    written = next(event for event in migrated["shared_events"] if event["id"] == "later_job")
    loaded = event_household_from_mapping(migrated, SCHEMA)

    assert written["config"]["amount_basis"] == "start_month"
    assert "amount_basis" not in migrated["members"][1]["current_job"]
    for scenario in loaded.scenarios:
        for event in scenario.events:
            if isinstance(event.config, JobConfig):
                assert event.config.amount_basis == "start_month"
