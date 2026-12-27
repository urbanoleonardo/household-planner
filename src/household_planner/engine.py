"""Stage 2: Vectorized forward Monte Carlo of household wealth."""

from __future__ import annotations

import numpy as np

from household_planner.config import HouseholdConfig, MarketPriors, ScenarioConfig
from household_planner.draws import DrawSource
from household_planner.inflation import EstateChargeConfig, RpiWedgeConfig, step_estate_charge
from household_planner.jurisdictions.base import Jurisdiction
from household_planner.jurisdictions.uk import UKJurisdiction
from household_planner.result import SimulationResult
from household_planner.tax_and_mortgage import ltv_rate_spread, monthly_pmt, solve_max_house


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
    spending = household.spending
    emergency = household.emergency_fund
    estate = household.estate_charge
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

    mort_bal = np.full(n_paths, mortgage.current_balance_gbp)
    mort_rate = np.full(n_paths, mortgage.initial_rate)
    rem_term = np.full(n_paths, float(mortgage.remaining_months))
    mort_pmt = np.full(n_paths, mortgage.monthly_payment_gbp)

    cash = np.full(n_paths, balances.cash_gbp)
    cash_isa = np.zeros(n_paths)
    isa = np.full(n_paths, balances.isa_gbp)
    savings_pot = np.zeros(n_paths)
    child_savings = np.zeros(n_paths)
    pension = np.full(n_paths, balances.pension_gbp)
    partner_pension = np.full(n_paths, balances.partner_pension_gbp)

    gross = np.full(n_paths, offer.base_salary_gbp)
    living = np.full(n_paths, spending.living_monthly_gbp)
    fixed_bills = np.full(n_paths, spending.fixed_bills_monthly_gbp)
    estate_charge = np.full(n_paths, estate.initial_monthly_gbp)
    estate_cfg = EstateChargeConfig(
        initial_monthly_gbp=estate.initial_monthly_gbp,
        index_type=estate.index_type,
        fixed_annual_pct=estate.fixed_annual_pct,
        annual_reset_month=estate.annual_reset_month,
    )
    wedge_cfg = RpiWedgeConfig(
        wedge_pre_2030=priors.rpi_wedge_pre_reform,
        wedge_post_2030=priors.rpi_wedge_post_reform,
        reform_month_offset=priors.rpi_reform_month_offset,
    )

    cpi_cum = np.ones(n_paths)
    home_val = np.full(n_paths, mortgage.purchase_price_gbp)
    cash_stress = np.zeros(n_paths, dtype=bool)
    snapshots: dict[int, float] = {}
    p_under_85 = 0.0
    pmt_p50 = mortgage.monthly_payment_gbp

    corr = priors.macro_correlation
    isa_df = priors.isa_tail_df
    isa_tail_scale = np.sqrt(isa_df / (isa_df - 2.0))
    isa_loading = priors.isa_macro_loading * corr
    z_macro = draws.normal("macro.shared", 0.0, 1.0)
    cash_isa_rate = max(
        priors.cash_isa_rate_floor,
        priors.central_bank_rate_initial + priors.cash_isa_tracker_spread,
    )
    r_cash_isa_m = (1.0 + cash_isa_rate) ** (1.0 / 12.0) - 1.0
    reserve = emergency.later_target_gbp + goal.contingency_gbp
    remort_m = mortgage.remortgage_month_offset
    leave_end = child.birth_month + child.parental_leave_months
    paid_months = offer.paid_parental_leave_weeks / priors.weeks_per_month

    for m in range(months):
        yr = min(m // 12, len(priors.cpi_path) - 1)
        z_cpi = corr * z_macro + np.sqrt(1.0 - corr**2) * draws.normal("macro.cpi", 0.0, 1.0)
        cpi_yr = np.clip(priors.cpi_path[yr] + priors.cpi_std * z_cpi, *priors.cpi_bounds)
        cpi_m = (1.0 + cpi_yr) ** (1.0 / 12.0) - 1.0
        cpi_cum *= 1.0 + cpi_m

        if m == remort_m:
            z_val = -corr * z_macro + np.sqrt(1.0 - corr**2) * draws.normal(
                "housing.valuation", 0.0, 1.0
            )
            home_val = mortgage.purchase_price_gbp * np.clip(
                priors.remortgage_valuation_mean + priors.remortgage_valuation_std * z_val,
                *priors.remortgage_valuation_bounds,
            )
        elif m > remort_m and (m - remort_m) % 12 == 0:
            home_val *= np.clip(
                draws.normal(
                    "housing.home_value_growth",
                    priors.home_value_growth_mean,
                    priors.home_value_growth_std,
                ),
                *priors.home_value_growth_bounds,
            )

        if m > 0 and m % 12 == 0:
            gross *= 1.0 + draws.normal(
                "job.salary_growth", offer.salary_growth_mean, offer.salary_growth_std
            )

        if m >= remort_m and (m - remort_m) % remortgage.interval_months == 0:
            if m == remort_m:
                needed = np.maximum(0.0, mort_bal - remortgage.target_ltv * home_val)
                if scenario.ltv_mode == "lump_always":
                    lump = np.minimum(needed, cash_isa + np.maximum(0.0, isa))
                else:
                    lump = np.where(
                        needed <= scenario.lump_trigger_gbp, np.minimum(needed, cash_isa), 0.0
                    )
                from_cash_isa = np.minimum(lump, cash_isa)
                from_isa = np.maximum(0.0, lump - from_cash_isa)
                mort_bal = np.maximum(0.0, mort_bal - lump)
                cash_isa = np.maximum(0.0, cash_isa - from_cash_isa)
                isa = np.maximum(0.0, isa - from_isa) + cash_isa
                cash_isa[:] = 0.0

            ltv = mort_bal / home_val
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
            mort_rate = np.clip(r_base + ltv_rate_spread(ltv), *priors.mortgage_rate_bounds)
            mort_pmt = monthly_pmt(
                mort_bal, mort_rate, np.maximum(rem_term, priors.min_remaining_term_months)
            )
            if m == remort_m:
                p_under_85 = float(np.mean(ltv <= priors.ltv_report_threshold) * 100.0)
                pmt_p50 = float(np.percentile(mort_pmt, 50))

        cap_active = scenario.use_ani_cap and (m < child.childcare_end_month)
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

        fixed_bills *= 1.0 + cpi_m * priors.fixed_bills_cpi_multiplier
        if use_rpi_estate_charge:
            estate_charge = step_estate_charge(estate_charge, cpi_yr, m, estate_cfg, wedge_cfg)
            bills_outflow = fixed_bills + estate_charge
        else:
            bills_outflow = fixed_bills

        living = np.maximum(
            spending.living_floor_monthly_gbp,
            living * (1.0 + cpi_m)
            + draws.normal("spending.living", 0.0, spending.living_noise_std_gbp),
        )
        pot_outflow = spending.discretionary_monthly_gbp * cpi_cum + sum(
            pot.monthly_gbp for pot in household.goal_pots if m < pot.active_until_month
        )

        child_m = np.zeros(n_paths)
        if child.childcare_start_month <= m < child.childcare_end_month:
            base_fee = (
                child.childcare_early_monthly_gbp
                if (m - child.birth_month) < child.childcare_fee_change_age_months
                else child.childcare_late_monthly_gbp
            )
            support = child.childcare_support_monthly_gbp if cap_active else 0.0
            child_m = np.maximum(0.0, base_fee * cpi_cum - support)
        elif m >= child.childcare_end_month:
            child_m = child.after_childcare_monthly_gbp * cpi_cum

        shock = (
            draws.random("spending.shock") < (spending.shock_annual_probability / 12.0)
        ) * draws.uniform("spending.shock_size", spending.shock_min_gbp, spending.shock_max_gbp)

        mort_bal = np.maximum(
            0.0, mort_bal - np.maximum(0.0, mort_pmt - mort_bal * (mort_rate / 12.0))
        )
        rem_term = np.maximum(0.0, rem_term - 1.0)

        cash_isa_add = mortgage.ltv_pot_monthly_gbp if m < remort_m else 0.0
        child_savings_add = child.savings_monthly_gbp if m >= child.savings_start_month else 0.0
        savings_add = np.minimum(
            savings.max_monthly_gbp, np.maximum(0.0, savings.target_gbp - savings_pot)
        )

        surplus = (net_m + partner_net_m + pension_spill_net) - (
            mort_pmt
            + cash_isa_add
            + bills_outflow
            + living
            + pot_outflow
            + child_m
            + shock
            + child_savings_add
        )
        emergency_cap = (
            emergency.initial_target_gbp
            if m < emergency.switch_month
            else emergency.later_target_gbp
        ) * cpi_cum
        to_cash = np.minimum(
            np.maximum(surplus - savings_add, 0.0), np.maximum(0.0, emergency_cap - cash)
        )
        to_isa = np.maximum(surplus - savings_add - to_cash, 0.0)
        cash = np.maximum(0.0, cash + to_cash + np.minimum(surplus - savings_add, 0.0))
        cash_isa = cash_isa * (1.0 + r_cash_isa_m) + cash_isa_add
        savings_pot = np.minimum(savings.target_gbp, savings_pot + savings_add)

        z_t = draws.standard_t("macro.isa", isa_df) / isa_tail_scale
        z_isa = -isa_loading * z_macro + np.sqrt(1.0 - isa_loading**2) * z_t
        r_isa = priors.isa_return_mean / 12.0 + (priors.isa_return_std / np.sqrt(12.0)) * z_isa
        r_pen = draws.normal(
            "macro.pension",
            priors.pension_return_mean / 12.0,
            priors.pension_return_std / np.sqrt(12.0),
        )
        isa = np.maximum(0.0, isa * (1.0 + r_isa) + to_isa)
        child_savings = np.maximum(0.0, child_savings * (1.0 + r_isa) + child_savings_add)
        pension = np.maximum(0.0, pension * (1.0 + r_pen) + pension_m)
        partner_pension = np.maximum(0.0, partner_pension * (1.0 + r_pen) + partner_pension_m)

        cash_stress |= cash < emergency.cash_stress_threshold_gbp
        if m in report_months:
            r_m = mort_rate / 12.0
            term = goal.mortgage_term_months
            max_loan = (
                goal.max_monthly_mortgage_gbp
                * ((1.0 + r_m) ** term - 1.0)
                / (r_m * (1.0 + r_m) ** term)
            )
            usable = (
                max(0.0, float(np.percentile(np.maximum(0.0, home_val - mort_bal) / cpi_cum, 50)))
                + float(np.percentile((cash + cash_isa + isa + savings_pot) / cpi_cum, 50))
                - reserve
            )
            snapshots[m] = solve_max_house(
                float(np.percentile(max_loan, 50)), usable, goal.move_fees_gbp, jur
            )

    liq_real = (cash + cash_isa + isa + savings_pot) / cpi_cum
    pen_real = (pension + partner_pension) / cpi_cum
    tot_real = liq_real + pen_real
    return SimulationResult(
        name=scenario.name,
        p_under_85=round(p_under_85, 1),
        pmt_p50=round(pmt_p50),
        y10_liq=round(float(np.percentile(liq_real, 50))),
        y10_pen=round(float(np.percentile(pen_real, 50))),
        y10_jisa=round(float(np.percentile(child_savings / cpi_cum, 50))),
        y10_p10=round(float(np.percentile(tot_real, 10))),
        y10_p50=round(float(np.percentile(tot_real, 50))),
        y10_p90=round(float(np.percentile(tot_real, 90))),
        crunch_pct=round(float(np.mean(cash_stress) * 100.0), 2),
        age6_house=round(snapshots[report_months[0]]),
        age7_house=round(snapshots[report_months[1]]),
        age9_house=round(snapshots[report_months[2]]),
    )
