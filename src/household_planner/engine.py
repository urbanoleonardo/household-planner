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
from household_planner.events.base import MonthContext, Phase, RunContext, event_error
from household_planner.events.child import child_savings
from household_planner.events.legacy import built_events, legacy_events
from household_planner.events.timeline import Timeline, resolve_scenario
from household_planner.jurisdictions.base import Jurisdiction
from household_planner.ledger import ISA, Growth, HouseholdState, Ledger, Mortgage, Outflow
from household_planner.macro import Inflation, Macro, cash_isa_monthly_rate
from household_planner.result import SimulationResult
from household_planner.settlement import settle
from household_planner.spending import Spending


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
    jurisdiction: Jurisdiction | None
    emergency: EmergencyFundConfig
    reports: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class MonthState:
    """State of one simulated month."""

    ledger: Ledger
    inflation: Inflation


def _housing_outputs(reports: dict[str, float]) -> dict[str, float]:
    """Round the recorded housing reports. Missing reports stay empty."""
    return {
        name: round(value, 1) if name == "p_under_85" else round(value)
        for name, value in reports.items()
    }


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
        jurisdiction: Country rules that replace those of the scenario's `country` events.
        use_rpi_estate_charge: Whether to add the estate charge on top of fixed bills.
        n_paths: Number of simulated paths.
        months: Number of months to simulate.
        seed: Seed for the random draws.

    Returns:
        The scenario name and its 12 summary outputs.

    Raises:
        ValueError: If the scenario's events are invalid, such as a house budget report month
            outside the simulated months.
    """
    balances = household.starting_balances
    emergency = household.emergency_fund
    mortgage = household.housing.mortgage
    if any(not 0 <= month < months for month in household.housing.goal.budget_report_months):
        raise ValueError("House budget report months must fall within the simulated months.")

    draws = DrawSource(seed, n_paths)

    state = HouseholdState(
        n_paths,
        cash=balances.cash_gbp,
        pensions={"primary": balances.pension_gbp, "partner": balances.partner_pension_gbp},
        mortgage=Mortgage.from_config(mortgage, n_paths),
        home_value=mortgage.purchase_price_gbp,
    )
    loan = state.mortgage
    state.declare_account(ISA, Growth.ISA, liquid=True, balance=balances.isa_gbp)

    spending = Spending(
        household.spending, household.estate_charge, priors, draws, n_paths, use_rpi_estate_charge
    )

    macro = Macro(priors, draws, n_paths)
    r_cash_isa_m = cash_isa_monthly_rate(priors)

    events = built_events(legacy_events(household, scenario), REGISTRY)
    view = resolve_scenario(events, months, scenario.name, state.members, REGISTRY)
    if not any(event.type == "country" for event in view.events):
        raise event_error(scenario.name, "country", "type", "a country event is required.")
    run = RunState(state, draws, priors, macro, None, emergency)
    timeline = Timeline(RunContext(view, n_paths, run), REGISTRY)

    for m in range(months):
        ledger = Ledger()
        inflation = macro.inflation(m)
        cpi_cum = inflation.cumulative
        context = MonthContext(m, MonthState(ledger, inflation))

        timeline.step(Phase.HOME_VALUE, context)
        if jurisdiction is not None:
            run.jurisdiction = jurisdiction

        timeline.step(Phase.PAY_GROWTH, context)
        timeline.step(Phase.FINANCING, context)
        timeline.step(Phase.PLANS, context)
        timeline.step(Phase.INCOME, context)

        ledger.add_outflow(Outflow.BILLS, spending.bills(m, inflation))
        ledger.add_outflow(Outflow.LIVING, spending.living(inflation))
        ledger.add_outflow(Outflow.DISCRETIONARY, spending.discretionary(inflation))

        timeline.step(Phase.SPENDING, context)

        ledger.add_outflow(Outflow.SHOCK, spending.shock())

        loan.balance = np.maximum(
            0.0, loan.balance - np.maximum(0.0, loan.payment - loan.balance * (loan.rate / 12.0))
        )
        loan.remaining_months = np.maximum(0.0, loan.remaining_months - 1.0)
        ledger.add_outflow(Outflow.MORTGAGE, loan.payment)

        timeline.step(Phase.SAVING, context)

        settle(state, ledger, m, cpi_cum, emergency, macro, r_cash_isa_m)

        timeline.step(Phase.REPORT, context)
        run.reports.update(ledger.reports)

    liq_real = state.liquid_wealth() / cpi_cum
    pen_real = state.total_pension() / cpi_cum
    tot_real = liq_real + pen_real
    return SimulationResult(
        name=scenario.name,
        y10_liq=round(float(np.percentile(liq_real, 50))),
        y10_pen=round(float(np.percentile(pen_real, 50))),
        y10_jisa=round(float(np.percentile(child_savings(state) / cpi_cum, 50))),
        y10_p10=round(float(np.percentile(tot_real, 10))),
        y10_p50=round(float(np.percentile(tot_real, 50))),
        y10_p90=round(float(np.percentile(tot_real, 90))),
        crunch_pct=round(float(np.mean(state.cash_stress) * 100.0), 2),
        **_housing_outputs(run.reports),
    )
