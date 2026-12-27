"""Temporary adapter from the current household config to life events."""

from __future__ import annotations

from household_planner.config import ChildConfig as LegacyChild
from household_planner.config import HouseholdConfig, JobOffer, ScenarioConfig
from household_planner.events import PrimitiveRegistry
from household_planner.events.base import EventConfig, Timing, TimingReference
from household_planner.events.child import ChildConfig, ParentalLeave
from household_planner.events.country import CountryConfig
from household_planner.events.housing import HousingConfig, HousingGoalConfig, RemortgageConfig
from household_planner.events.job import IncomeCap, JobConfig
from household_planner.events.spending_goal import SpendingGoalConfig


def _job(
    event_id: str,
    member: str,
    offer: JobOffer,
    income_cap: IncomeCap,
    pay_rules: str,
    bonus_net_share: float,
) -> EventConfig[JobConfig]:
    """Build a job event that lasts the whole horizon."""
    config = JobConfig(
        member=member,
        base_salary_gbp=offer.base_salary_gbp,
        salary_growth_mean=offer.salary_growth_mean,
        salary_growth_std=offer.salary_growth_std,
        bonus_target_pct=offer.bonus_target_pct,
        bonus_std=offer.bonus_std,
        bonus_max_pct=offer.bonus_max_pct,
        bonus_month_of_year=offer.bonus_month_of_year,
        employee_pension_pct=offer.employee_pension_pct,
        employer_pension_pct=offer.employer_pension_pct,
        salary_sacrifice=offer.salary_sacrifice,
        paid_parental_leave_weeks=offer.paid_parental_leave_weeks,
        rsu_total_usd=offer.rsu_total_usd,
        rsu_vest_years=offer.rsu_vest_years,
        rsu_cliff_months=offer.rsu_cliff_months,
        usd_to_gbp=offer.usd_to_gbp,
        income_cap=income_cap,
        pay_rules=pay_rules,
        bonus_net_share=bonus_net_share,
    )
    return EventConfig(event_id, "job", offer.name, Timing(0, None), config)


def _child(child: LegacyChild) -> EventConfig[ChildConfig]:
    """Build the child event, with the primary member on leave."""
    birth = child.birth_month
    config = ChildConfig(
        parental_leave=(
            ParentalLeave(
                "primary", child.parental_leave_months, child.unpaid_leave_monthly_pay_gbp
            ),
        ),
        childcare_start_age_months=child.childcare_start_month - birth,
        childcare_end_age_months=child.childcare_end_month - birth,
        childcare_early_monthly_gbp=child.childcare_early_monthly_gbp,
        childcare_late_monthly_gbp=child.childcare_late_monthly_gbp,
        childcare_fee_change_age_months=child.childcare_fee_change_age_months,
        childcare_support_monthly_gbp=child.childcare_support_monthly_gbp,
        after_childcare_monthly_gbp=child.after_childcare_monthly_gbp,
        savings_start_age_months=child.savings_start_month - birth,
        savings_monthly_gbp=child.savings_monthly_gbp,
    )
    return EventConfig("child_1", "child", "Child", Timing(birth, None), config)


def _housing(household: HouseholdConfig, scenario: ScenarioConfig) -> EventConfig[HousingConfig]:
    """Build the housing event for one scenario."""
    housing = household.housing
    goal = housing.goal
    config = HousingConfig(
        remortgage=RemortgageConfig(
            offset_months=housing.mortgage.remortgage_month_offset,
            ltv_pot_monthly_gbp=housing.mortgage.ltv_pot_monthly_gbp,
            target_ltv=housing.remortgage.target_ltv,
            interval_months=housing.remortgage.interval_months,
            ltv_mode=scenario.ltv_mode,
            lump_trigger_gbp=scenario.lump_trigger_gbp,
        ),
        goal=HousingGoalConfig(
            contingency_gbp=goal.contingency_gbp,
            max_monthly_mortgage_gbp=goal.max_monthly_mortgage_gbp,
            mortgage_term_months=goal.mortgage_term_months,
            move_fees_gbp=goal.move_fees_gbp,
            report_offsets_months=goal.budget_report_months,
        ),
    )
    return EventConfig("home", "housing", "Home", Timing(0, None), config)


def legacy_events(household: HouseholdConfig, scenario: ScenarioConfig) -> tuple[EventConfig, ...]:
    """Translate one scenario of the current household config into events."""
    jobs = household.jobs
    offer = {"offer_a": jobs.offer_a, "offer_b": jobs.offer_b}[scenario.offer_key]
    goals = tuple(
        EventConfig(
            f"goal_{i}",
            "spending_goal",
            pot.name,
            Timing(0, pot.active_until_month),
            SpendingGoalConfig("outflow", pot.monthly_gbp, 0.0),
        )
        for i, pot in enumerate(household.goal_pots)
        if pot.active_until_month > 0
    )
    savings = household.savings_pot
    return (
        EventConfig("country", "country", "United Kingdom", Timing(0, None), CountryConfig("uk")),
        _job(
            "partner_job",
            "partner",
            jobs.partner,
            IncomeCap(False, 0.0, None),
            "flat_salary",
            jobs.partner_bonus_net_share,
        ),
        _child(household.child),
        *goals,
        EventConfig(
            "savings_pot",
            "spending_goal",
            "Savings pot",
            Timing(0, None),
            SpendingGoalConfig("reserve", savings.max_monthly_gbp, savings.target_gbp),
        ),
        _housing(household, scenario),
        _job(
            "primary_job",
            "primary",
            offer,
            IncomeCap(
                scenario.use_ani_cap,
                scenario.ani_cap_gbp,
                TimingReference("child_1", "childcare_end", 0),
            ),
            "full",
            0.0,
        ),
    )


def built_events(
    events: tuple[EventConfig, ...], registry: PrimitiveRegistry
) -> tuple[EventConfig, ...]:
    """Return the events whose primitive is registered."""
    return tuple(event for event in events if event.type in registry)
