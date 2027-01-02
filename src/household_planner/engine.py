"""Stage 2: Vectorized forward Monte Carlo of household wealth."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from household_planner.comparison import (
    member_results,
    per_path_results,
    savings_breakdown,
    unpaid_summary,
)
from household_planner.config import (
    ConfigError,
    EmergencyFundConfig,
    MarketPriors,
    check_market_priors,
    check_starting_household,
    require_mortgage,
)
from household_planner.draws import DrawSource
from household_planner.events import REGISTRY
from household_planner.events.base import MonthContext, Phase, RunContext
from household_planner.events.child import child_savings
from household_planner.events.housing import COULD_NOT_BUY, PRICE_REPORTS
from household_planner.events.scenario import ResolvedScenario
from household_planner.events.timeline import Timeline
from household_planner.house_prices import home_growth
from household_planner.jurisdictions import load_jurisdiction
from household_planner.jurisdictions.base import Jurisdiction
from household_planner.ledger import ISA, Growth, HouseholdState, Ledger, Mortgage, Outflow
from household_planner.macro import Fits, Inflation, Macro, _require_complete, cash_isa_monthly_rate
from household_planner.market_paths import (
    MarketPathRecorder,
    MarketPathsMode,
    SuppliedPathMap,
    SuppliedPaths,
)
from household_planner.monthly import MonthlyRecorder
from household_planner.result import SimulationResult
from household_planner.settlement import settle
from household_planner.spending import Spending
from household_planner.tax_and_mortgage import mortgage_cash_payment, mortgage_closing_balance
from household_planner.trace import TraceCallback, Tracer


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
        house_price_index: Nominal house price growth compounded through this month.
    """

    household: HouseholdState
    draws: DrawSource
    priors: MarketPriors
    macro: Macro
    jurisdiction: Jurisdiction
    emergency: EmergencyFundConfig
    reports: dict[str, float] = field(default_factory=dict)
    house_price_index: np.ndarray | float = 1.0


@dataclass(frozen=True)
class MonthState:
    """State of one simulated month."""

    ledger: Ledger
    inflation: Inflation


def _housing_outputs(reports: dict[str, float]) -> dict[str, Any]:
    """Round the recorded housing reports. Missing reports stay empty."""
    return {
        name: round(value, 1) if name == "ltv_within_threshold_pct" else round(value)
        for name, value in reports.items()
    }


def _check_run(name: str, n_paths: int, months: int, seed: int) -> None:
    """Reject invalid run settings."""
    for key, value in (("n_paths", n_paths), ("months", months)):
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ConfigError(
                f"scenario '{name}', {key}: must be a positive integer.", name, key=key
            )
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ConfigError(
            f"scenario '{name}', seed: must be a non-negative integer.", name, key="seed"
        )


def run_simulation(
    scenario: ResolvedScenario,
    priors: MarketPriors,
    jurisdiction: Jurisdiction | None = None,
    use_rpi_estate_charge: bool | None = None,
    n_paths: int = 50_000,
    months: int | None = None,
    seed: int = 2026,
    monthly: bool = False,
    per_path: bool = False,
    fits: Fits | None = None,
    market_paths: MarketPathsMode | str | None = None,
    supplied_paths: SuppliedPathMap | None = None,
    trace: TraceCallback | None = None,
) -> SimulationResult:
    """Simulate one scenario for a household.

    Args:
        scenario: The resolved scenario, with its starting household and events.
        priors: Market assumptions.
        jurisdiction: Country rules that replace those of the household's country.
        use_rpi_estate_charge: Whether to add the estate charge on top of fixed bills.
            `None` follows `household.estate_charge.enabled`.
        n_paths: Number of simulated paths.
        months: Number of months to simulate. Defaults to the scenario's simulation length.
        seed: Seed for the random draws.
        monthly: Whether to also return the monthly wealth, flow, home, and risk metrics.
        per_path: Whether to also return each future's final results.
        fits: Complete saved fits by economic driver. A missing or incomplete set stops the run.
        market_paths: Whether to also return the market drivers of each month: `paths` for
            every future's values or `percentiles` for their 10th, 50th, and 90th percentiles.
        supplied_paths: Market drivers to use in place of simulated ones, by driver name. Each
            is a `MarketPath` or an array of shape (months, futures) in the driver's unit.
            Drivers left out are simulated.
        trace: Function called at the end of each month with that month's balances and flows
            for every future. The run does not keep earlier months.

    Returns:
        The scenario name and its 12 summary outputs, with the monthly metrics if asked for.

    Raises:
        ConfigError: If a run setting or input is invalid or the scenario's events are invalid.
    """
    if months is None:
        months = scenario.period.months
    _check_run(scenario.name, n_paths, months, seed)
    _require_complete(fits or {})
    check_market_priors(priors, scenario=scenario.name)
    check_starting_household(scenario.household, "household", scenario.name)
    view = scenario.view(months, REGISTRY)
    household = scenario.household
    balances = household.starting_balances
    emergency = household.emergency_fund
    if household.rent is not None and household.mortgage is not None:
        raise ConfigError(
            f"scenario '{scenario.name}', rent: cannot be set together with mortgage.",
            scenario.name,
            key="rent",
        )

    draws = DrawSource(seed, n_paths)

    if household.rent is not None:
        state = HouseholdState(
            n_paths,
            cash=balances.cash_gbp,
            pensions={member.id: member.pension_gbp for member in household.members},
            mortgage=Mortgage.absent(n_paths),
            home_value=0.0,
            owns_home=False,
        )
        rent_monthly = household.rent.monthly_gbp
        mortgage = None
    else:
        mortgage = require_mortgage(household, "household", scenario.name)
        state = HouseholdState(
            n_paths,
            cash=balances.cash_gbp,
            pensions={member.id: member.pension_gbp for member in household.members},
            mortgage=Mortgage.from_config(mortgage, n_paths),
            home_value=mortgage.purchase_price_gbp,
        )
        rent_monthly = None
    loan = state.mortgage
    state.pension_tax_rate = household.pension_tax_rate
    state.declare_account(ISA, Growth.ISA, liquid=True, balance=balances.isa_gbp)

    spending = Spending(
        household.spending,
        household.estate_charge,
        priors,
        draws,
        n_paths,
        household.estate_charge.enabled if use_rpi_estate_charge is None else use_rpi_estate_charge,
        rent_monthly,
    )

    macro = Macro(priors, draws, n_paths, fits, scenario.calendar)
    if macro.investments is not None:
        macro.investments.follow(household)
    house_prices = home_growth(macro, mortgage)
    r_cash_isa_m = cash_isa_monthly_rate(priors)
    supplied = None
    if supplied_paths is not None:
        supplied = SuppliedPaths(supplied_paths, macro, draws, household, n_paths, months)

    rules = load_jurisdiction(household.country) if jurisdiction is None else jurisdiction
    run = RunState(state, draws, priors, macro, rules, emergency)
    timeline = Timeline(RunContext(view, n_paths, run), REGISTRY, household)
    recorder = MonthlyRecorder() if monthly else None
    market = None
    if market_paths is not None:
        market = MarketPathRecorder(market_paths, macro, priors, draws, household, n_paths, months)
    tracer = None if trace is None else Tracer(state, trace)

    cpi_cum = np.ones(n_paths)
    for m in range(months):
        draws.set_month(m)
        if tracer is not None:
            tracer.open(m)
        ledger = Ledger()
        inflation = macro.inflation(m)
        cpi_cum = inflation.cumulative
        if macro.interest_rates is not None:
            r_cash_isa_m = macro.interest_rates.savings_monthly
        elif supplied is not None:
            r_cash_isa_m = supplied.cash_isa_rate(r_cash_isa_m)
        if house_prices is not None:
            growth = 1.0 + house_prices.step(m, inflation)
            run.house_price_index = run.house_price_index * growth
            grown = state.home_value * growth
            state.home_value = np.where(state.owns_home, grown, state.home_value)
        context = MonthContext(m, MonthState(ledger, inflation))

        timeline.step(Phase.HOME_VALUE, context)
        if tracer is not None:
            tracer.home_grown()

        timeline.step(Phase.PAY_GROWTH, context)
        timeline.step(Phase.FINANCING, context)
        if tracer is not None:
            tracer.before_plans()
        timeline.step(Phase.PLANS, context)
        if tracer is not None:
            tracer.purchase()
        timeline.step(Phase.INCOME, context)

        ledger.add_outflow(Outflow.BILLS, spending.bills(m, inflation))
        ledger.add_outflow(Outflow.LIVING, spending.living(inflation))
        ledger.add_outflow(Outflow.DISCRETIONARY, spending.discretionary(inflation))

        timeline.step(Phase.SPENDING, context)

        ledger.add_outflow(Outflow.SHOCK, spending.shock(inflation))

        rent = spending.rent(inflation)
        owns = state.owns_home
        if rent is not None:
            ledger.add_outflow(Outflow.RENT, np.where(owns, 0.0, rent))
        if rent is None or np.any(owns):
            if tracer is not None:
                tracer.repay()
            charged = mortgage_cash_payment(loan.balance, loan.rate, loan.payment)
            closing = mortgage_closing_balance(loan.balance, loan.rate, loan.payment)
            remaining = np.maximum(0.0, loan.remaining_months - 1.0)
            loan.balance = np.where(owns, closing, loan.balance)
            loan.remaining_months = np.where(owns, remaining, loan.remaining_months)
            ledger.add_outflow(Outflow.MORTGAGE, np.where(owns, charged, 0.0))

        timeline.step(Phase.SAVING, context)

        if tracer is None:
            settle(state, ledger, m, cpi_cum, emergency, macro, r_cash_isa_m)
        else:
            settle(state, ledger, m, cpi_cum, emergency, macro, r_cash_isa_m, tracer)

        timeline.step(Phase.REPORT, context)
        run.reports.update(ledger.reports)
        if recorder is not None:
            recorder.record(state, cpi_cum, ledger)
        if market is not None:
            market.record(inflation)
        if tracer is not None:
            tracer.close(ledger, cpi_cum)

    liq_real = state.liquid_wealth() / cpi_cum
    pen_real = state.reported_pension() / cpi_cum
    equity_real = state.home_equity() / cpi_cum
    tot_real = liq_real + pen_real + equity_real - state.unpaid / cpi_cum
    return SimulationResult(
        name=scenario.name,
        end_liquid=round(float(np.percentile(liq_real, 50))),
        end_pension=round(float(np.percentile(pen_real, 50))),
        end_home_equity=round(float(np.percentile(equity_real, 50))),
        end_child_savings=round(float(np.percentile(child_savings(state) / cpi_cum, 50))),
        end_wealth_p10=round(float(np.percentile(tot_real, 10))),
        end_wealth_p50=round(float(np.percentile(tot_real, 50))),
        end_wealth_p90=round(float(np.percentile(tot_real, 90))),
        low_cash_pct=round(float(np.mean(state.cash_stress) * 100.0), 2),
        could_not_buy_pct=(
            None
            if COULD_NOT_BUY not in run.reports
            else round(float(run.reports[COULD_NOT_BUY]), 2)
        ),
        **_housing_outputs(
            {
                name: value
                for name, value in run.reports.items()
                if name != COULD_NOT_BUY and name not in PRICE_REPORTS
            }
        ),
        monthly=None if recorder is None else recorder.metrics(),
        per_path=per_path_results(state, cpi_cum, seed, months) if per_path else None,
        market_paths=None if market is None else market.outputs(),
        members=member_results(
            state,
            cpi_cum,
            {member.id: member.pension_gbp for member in household.members},
            balances.cash_gbp + balances.isa_gbp,
            0.0 if mortgage is None else mortgage.purchase_price_gbp - mortgage.current_balance_gbp,
        ),
        savings=savings_breakdown(state, cpi_cum),
        unpaid=unpaid_summary(state, cpi_cum),
        home_prices=tuple(
            round(run.reports[name]) for name in PRICE_REPORTS if name in run.reports
        ),
    )
