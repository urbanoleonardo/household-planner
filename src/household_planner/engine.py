"""Stage 2: Vectorized forward Monte Carlo of household wealth."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from household_planner.config import (
    EmergencyFundConfig,
    HouseholdConfig,
    MarketPriors,
    ScenarioConfig,
)
from household_planner.draws import DrawSource
from household_planner.events import REGISTRY
from household_planner.events.base import MonthContext, Phase, RunContext
from household_planner.events.legacy import built_events, legacy_events
from household_planner.events.timeline import Timeline, resolve_scenario
from household_planner.jurisdictions.base import Jurisdiction
from household_planner.jurisdictions.uk import UKJurisdiction
from household_planner.ledger import ISA, Growth, HouseholdState, Ledger, Mortgage, Outflow
from household_planner.macro import Inflation, Macro, cash_isa_monthly_rate
from household_planner.result import SimulationResult
from household_planner.settlement import settle
from household_planner.spending import Spending
from household_planner.tax_and_mortgage import ltv_rate_spread, monthly_pmt, solve_max_house

HOUSE_REPORTS = ("age6_house", "age7_house", "age9_house")
"""Result fields for the house budgets, in report order."""


@dataclass
class RunState:
    """State shared by the core loop and every event instance of one run.

    Attributes:
        household: Household balances.
        draws: The run's draw source.
        priors: Market assumptions.
        macro: Inflation and investment returns.
        jurisdiction: Active country rules.
        emergency: Emergency fund targets.
        reports: Values recorded for the result.
    """

    household: HouseholdState
    draws: DrawSource
    priors: MarketPriors
    macro: Macro
    jurisdiction: Jurisdiction
    emergency: EmergencyFundConfig
    reports: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class MonthState:
    """State of one simulated month."""

    ledger: Ledger
    inflation: Inflation


def run_10y_sim(
    household: HouseholdConfig,
    scenario: ScenarioConfig,
    priors: MarketPriors,
    jurisdiction: Jurisdiction | None = None,
    use_rpi_estate_charge: bool = False,
    n_paths: int = 50_000,
    months: int = 120,
    seed: int = 2026,
) -> SimulationResult:
    """Simulate one scenario for a household.

    Args:
        household: Household inputs.
        scenario: Scenario settings, including which job offer to take.
        priors: Market assumptions.
        jurisdiction: Country rules. Defaults to the UK.
        use_rpi_estate_charge: Whether to add the estate charge on top of fixed bills.
        n_paths: Number of simulated paths.
        months: Number of months to simulate.
        seed: Seed for the random draws.

    Returns:
        The scenario name and its 12 summary outputs.

    Raises:
        ValueError: If a house budget report month falls outside the simulated months.
    """
    jobs = household.jobs
    offer = {"offer_a": jobs.offer_a, "offer_b": jobs.offer_b}[scenario.offer_key]
    partner = jobs.partner
    balances = household.starting_balances
    emergency = household.emergency_fund
    savings = household.savings_pot
    child = household.child
    mortgage = household.housing.mortgage
    remortgage = household.housing.remortgage
    goal = household.housing.goal
    report_months = goal.budget_report_months
    if any(not 0 <= month < months for month in report_months):
        raise ValueError("House budget report months must fall within the simulated months.")

    draws = DrawSource(seed, n_paths)
    jur = jurisdiction or UKJurisdiction()

    state = HouseholdState(
        n_paths,
        cash=balances.cash_gbp,
        pensions={"primary": balances.pension_gbp, "partner": balances.partner_pension_gbp},
        mortgage=Mortgage.from_config(mortgage, n_paths),
        home_value=mortgage.purchase_price_gbp,
    )
    loan = state.mortgage
    ltv_pot = state.declare_account(
        "ltv_pot", Growth.CASH_ISA, liquid=True, transfer_after=Outflow.MORTGAGE
    )
    isa = state.declare_account(ISA, Growth.ISA, liquid=True, balance=balances.isa_gbp)
    savings_pot = state.declare_account(
        "savings_pot", Growth.NONE, liquid=True, cap=savings.target_gbp
    )
    child_savings = state.declare_account("child_savings", Growth.ISA, liquid=False)

    gross = np.full(n_paths, offer.base_salary_gbp)
    spending = Spending(
        household.spending, household.estate_charge, priors, draws, n_paths, use_rpi_estate_charge
    )

    corr = priors.macro_correlation
    macro = Macro(priors, draws, n_paths)
    z_macro = macro.shared_shock
    r_cash_isa_m = cash_isa_monthly_rate(priors)
    reserve = emergency.later_target_gbp + goal.contingency_gbp
    remort_m = mortgage.remortgage_month_offset
    leave_end = child.birth_month + child.parental_leave_months
    paid_months = offer.paid_parental_leave_weeks / priors.weeks_per_month

    events = built_events(legacy_events(household, scenario), REGISTRY)
    view = resolve_scenario(events, months, scenario.name, state.members, REGISTRY)
    run = RunState(state, draws, priors, macro, jur, emergency)
    run.reports.update(p_under_85=0.0, pmt_p50=mortgage.monthly_payment_gbp)
    timeline = Timeline(RunContext(view, n_paths, run), REGISTRY)

    for m in range(months):
        ledger = Ledger()
        inflation = macro.inflation(m)
        cpi_cum = inflation.cumulative
        context = MonthContext(m, MonthState(ledger, inflation))

        timeline.step(Phase.HOME_VALUE, context)

        if m == remort_m:
            z_val = -corr * z_macro + np.sqrt(1.0 - corr**2) * draws.normal(
                "housing.valuation", 0.0, 1.0
            )
            state.home_value = mortgage.purchase_price_gbp * np.clip(
                priors.remortgage_valuation_mean + priors.remortgage_valuation_std * z_val,
                *priors.remortgage_valuation_bounds,
            )
        elif m > remort_m and (m - remort_m) % 12 == 0:
            state.home_value *= np.clip(
                draws.normal(
                    "housing.home_value_growth",
                    priors.home_value_growth_mean,
                    priors.home_value_growth_std,
                ),
                *priors.home_value_growth_bounds,
            )

        timeline.step(Phase.PAY_GROWTH, context)
        if m > 0 and m % 12 == 0:
            gross *= 1.0 + draws.normal(
                "job.salary_growth", offer.salary_growth_mean, offer.salary_growth_std
            )

        timeline.step(Phase.FINANCING, context)
        if m >= remort_m and (m - remort_m) % remortgage.interval_months == 0:
            if m == remort_m:
                needed = np.maximum(0.0, loan.balance - remortgage.target_ltv * state.home_value)
                if scenario.ltv_mode == "lump_always":
                    lump = np.minimum(needed, ltv_pot.balance + np.maximum(0.0, isa.balance))
                else:
                    lump = np.where(
                        needed <= scenario.lump_trigger_gbp,
                        np.minimum(needed, ltv_pot.balance),
                        0.0,
                    )
                state.pay_down_mortgage(lump, "ltv_pot")

            ltv = loan.balance / state.home_value
            z_rate = corr * z_macro + np.sqrt(1.0 - corr**2) * draws.normal(
                "housing.mortgage_rate", 0.0, 1.0
            )
            u_rate = np.clip(
                1.0 / (1.0 + np.exp(-priors.mortgage_rate_mapping_slope * z_rate)),
                *priors.mortgage_rate_mapping_bounds,
            )
            lo, md, hi = priors.mortgage_rate_triangle
            fc = (md - lo) / (hi - lo)
            r_base = np.where(
                u_rate < fc,
                lo + np.sqrt(u_rate * (hi - lo) * (md - lo)),
                hi - np.sqrt((1.0 - u_rate) * (hi - lo) * (hi - md)),
            )
            loan.rate = np.clip(r_base + ltv_rate_spread(ltv), *priors.mortgage_rate_bounds)
            loan.payment = monthly_pmt(
                loan.balance,
                loan.rate,
                np.maximum(loan.remaining_months, priors.min_remaining_term_months),
            )
            if m == remort_m:
                ledger.reports["p_under_85"] = float(
                    np.mean(ltv <= priors.ltv_report_threshold) * 100.0
                )
                ledger.reports["pmt_p50"] = float(np.percentile(loan.payment, 50))

        timeline.step(Phase.PLANS, context)
        cap_active = scenario.use_ani_cap and (m < child.childcare_end_month)
        ledger.facts["income_cap_active"] = cap_active

        timeline.step(Phase.INCOME, context)
        rsu_vest_gbp = np.zeros(n_paths)
        if (
            offer.rsu_total_usd > 0
            and offer.rsu_cliff_months <= m <= offer.rsu_vest_years * 12
            and (m % 12 == 0)
        ):
            multiplier = np.clip(
                draws.normal(
                    "job.rsu", priors.rsu_value_multiplier_mean, priors.rsu_value_multiplier_std
                ),
                *priors.rsu_value_multiplier_bounds,
            )
            rsu_vest_gbp = (
                (offer.rsu_total_usd / offer.rsu_vest_years) * offer.usd_to_gbp * multiplier
            )

        bonus = (
            np.clip(
                draws.normal("job.bonus", offer.bonus_target_pct, offer.bonus_std),
                0.0,
                offer.bonus_max_pct,
            )
            if (offer.bonus_target_pct > 0 and m % 12 == offer.bonus_month_of_year)
            else np.zeros(n_paths)
        )
        partner_bonus = (
            np.clip(
                draws.normal("job.bonus", partner.bonus_target_pct, partner.bonus_std),
                0.0,
                partner.bonus_max_pct,
            )
            if (m % 12 == partner.bonus_month_of_year)
            else np.zeros(n_paths)
        )

        extra_sacrifice = (
            np.maximum(0.0, gross * (1.0 - offer.employee_pension_pct) - scenario.ani_cap_gbp)
            if cap_active
            else np.zeros(n_paths)
        )
        net_yr, employee_yr = jur.net_pay(
            gross, offer.employee_pension_pct, extra_sacrifice, offer.salary_sacrifice
        )
        partner_net_yr, partner_employee_yr = jur.net_pay(
            np.full(n_paths, partner.base_salary_gbp),
            partner.employee_pension_pct,
            0.0,
            partner.salary_sacrifice,
        )

        net_m = net_yr / 12.0
        pension_raw_m = (employee_yr + gross * offer.employer_pension_pct) / 12.0
        if child.birth_month <= m < leave_end and (m - child.birth_month) >= paid_months:
            net_m = np.full(n_paths, child.unpaid_leave_monthly_pay_gbp)
        if cap_active:
            pension_raw_m += gross * bonus + rsu_vest_gbp
        else:
            net_m += (gross * bonus + rsu_vest_gbp) * (1.0 - priors.spillover_tax_rate)

        aa_cap_mo = jur.annual_pension_allowance / 12.0
        pension_spill_net = np.maximum(0.0, pension_raw_m - aa_cap_mo) * (
            1.0 - priors.spillover_tax_rate
        )
        pension_m = np.minimum(pension_raw_m, aa_cap_mo)

        partner_net_m = (
            partner_net_yr / 12.0
            + partner.base_salary_gbp * partner_bonus * jobs.partner_bonus_net_share
        )
        partner_pension_m = (
            partner_employee_yr + partner.base_salary_gbp * partner.employer_pension_pct
        ) / 12.0

        ledger.add_income("primary", net_m)
        ledger.add_income("partner", partner_net_m)
        ledger.add_pension("primary", pension_m)
        ledger.add_pension("partner", partner_pension_m)
        ledger.add_spillover(pension_spill_net)

        ledger.add_outflow(Outflow.BILLS, spending.bills(m, inflation))
        ledger.add_outflow(Outflow.LIVING, spending.living(inflation))
        ledger.add_outflow(Outflow.DISCRETIONARY, spending.discretionary(inflation))

        timeline.step(Phase.SPENDING, context)
        for pot in household.goal_pots:
            if m < pot.active_until_month:
                ledger.add_outflow(Outflow.OUTFLOW_GOALS, pot.monthly_gbp)

        child_m = np.zeros(n_paths)
        if child.childcare_start_month <= m < child.childcare_end_month:
            base_fee = (
                child.childcare_early_monthly_gbp
                if (m - child.birth_month) < child.childcare_fee_change_age_months
                else child.childcare_late_monthly_gbp
            )
            support = (
                child.childcare_support_monthly_gbp if ledger.facts["income_cap_active"] else 0.0
            )
            child_m = np.maximum(0.0, base_fee * cpi_cum - support)
        elif m >= child.childcare_end_month:
            child_m = child.after_childcare_monthly_gbp * cpi_cum

        ledger.add_outflow(Outflow.CHILD, child_m)
        ledger.add_outflow(Outflow.SHOCK, spending.shock())

        loan.balance = np.maximum(
            0.0, loan.balance - np.maximum(0.0, loan.payment - loan.balance * (loan.rate / 12.0))
        )
        loan.remaining_months = np.maximum(0.0, loan.remaining_months - 1.0)
        ledger.add_outflow(Outflow.MORTGAGE, loan.payment)

        timeline.step(Phase.SAVING, context)

        ledger.add_transfer("ltv_pot", mortgage.ltv_pot_monthly_gbp if m < remort_m else 0.0)
        ledger.add_transfer(
            "child_savings", child.savings_monthly_gbp if m >= child.savings_start_month else 0.0
        )
        ledger.add_surplus_saving(
            "savings_pot",
            np.minimum(
                savings.max_monthly_gbp, np.maximum(0.0, savings.target_gbp - savings_pot.balance)
            ),
        )

        settle(state, ledger, m, cpi_cum, emergency, macro, r_cash_isa_m)

        timeline.step(Phase.REPORT, context)
        if m in report_months:
            r_m = loan.rate / 12.0
            term = goal.mortgage_term_months
            max_loan = (
                goal.max_monthly_mortgage_gbp
                * ((1.0 + r_m) ** term - 1.0)
                / (r_m * (1.0 + r_m) ** term)
            )
            usable = (
                max(
                    0.0,
                    float(
                        np.percentile(
                            np.maximum(0.0, state.home_value - loan.balance) / cpi_cum, 50
                        )
                    ),
                )
                + float(np.percentile(state.liquid_wealth() / cpi_cum, 50))
                - reserve
            )
            budget = solve_max_house(
                float(np.percentile(max_loan, 50)), usable, goal.move_fees_gbp, jur
            )
            for name, month in zip(HOUSE_REPORTS, report_months, strict=True):
                if month == m:
                    ledger.reports[name] = budget
        run.reports.update(ledger.reports)

    liq_real = state.liquid_wealth() / cpi_cum
    pen_real = state.total_pension() / cpi_cum
    tot_real = liq_real + pen_real
    return SimulationResult(
        name=scenario.name,
        p_under_85=round(run.reports["p_under_85"], 1),
        pmt_p50=round(run.reports["pmt_p50"]),
        y10_liq=round(float(np.percentile(liq_real, 50))),
        y10_pen=round(float(np.percentile(pen_real, 50))),
        y10_jisa=round(float(np.percentile(child_savings.balance / cpi_cum, 50))),
        y10_p10=round(float(np.percentile(tot_real, 10))),
        y10_p50=round(float(np.percentile(tot_real, 50))),
        y10_p90=round(float(np.percentile(tot_real, 90))),
        crunch_pct=round(float(np.mean(state.cash_stress) * 100.0), 2),
        age6_house=round(run.reports["age6_house"]),
        age7_house=round(run.reports["age7_house"]),
        age9_house=round(run.reports["age9_house"]),
    )
