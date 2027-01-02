"""Per-path results and paired differences between two simulation results."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np

from household_planner.events.child import child_savings
from household_planner.ledger import ISA, HouseholdState
from household_planner.result import (
    PER_PATH_WEALTH,
    MemberResult,
    OutputBasis,
    PerPathResults,
    SavingsBreakdown,
    SimulationResult,
    UnpaidSummary,
)

PERCENTILES = (10, 50, 90)


@dataclass(frozen=True, eq=False)
class PairedDifference:
    """The scenario's value minus the reference's value on each shared future.

    Attributes:
        basis: What the difference measures.
        values: The unrounded difference for each future.
        p10: The 10th percentile of the differences.
        p50: The median of the differences.
        p90: The 90th percentile of the differences.
        ahead_pct: Share of futures in which the scenario ends ahead, on a 0 to 100 scale.
    """

    basis: OutputBasis
    values: np.ndarray
    p10: int
    p50: int
    p90: int
    ahead_pct: float

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, PairedDifference):
            return NotImplemented
        return np.array_equal(self.values, other.values) and (
            self.basis,
            self.p10,
            self.p50,
            self.p90,
            self.ahead_pct,
        ) == (other.basis, other.p10, other.p50, other.p90, other.ahead_pct)


def _read_only(values: np.ndarray) -> np.ndarray:
    """Return a read-only copy of an array."""
    copy = np.array(values, copy=True)
    copy.flags.writeable = False
    return copy


def _median_pounds(values: np.ndarray) -> int:
    """Return the median of a per-path amount, rounded to whole pounds."""
    return round(float(np.percentile(values, 50)))


def savings_breakdown(state: HouseholdState, cpi_cum: np.ndarray) -> SavingsBreakdown:
    """Return the median cash, ISA, and other savings in today's money."""
    cash = state.cash / cpi_cum
    isa = state.account(ISA).balance / cpi_cum
    other = (state.liquid_wealth() - state.cash - state.account(ISA).balance) / cpi_cum
    return SavingsBreakdown(
        emergency_cash=_median_pounds(cash),
        isa=_median_pounds(isa),
        other_savings=_median_pounds(other),
    )


def unpaid_summary(state: HouseholdState, cpi_cum: np.ndarray) -> UnpaidSummary:
    """Return the unpaid balance in today's money and the shares of futures that had one."""
    p10, p50, p90 = (round(float(v)) for v in np.percentile(state.unpaid / cpi_cum, PERCENTILES))
    return UnpaidSummary(
        end_p10=p10,
        end_p50=p50,
        end_p90=p90,
        ever_pct=round(float(np.mean(state.ever_unpaid) * 100.0), 2),
        end_pct=round(float(np.mean(state.unpaid > 0.0) * 100.0), 2),
    )


def member_results(
    state: HouseholdState,
    cpi_cum: np.ndarray,
    start_pensions: Mapping[str, float],
    start_savings: float,
    start_equity: float,
) -> tuple[MemberResult, ...]:
    """Return each adult's ending pension, savings share, and wealth.

    Each adult keeps that adult's pension. Starting and ending pensions are after the
    effective tax rate. Accessible savings and home equity are split
    equally among the adults. Children get no share. A one-adult household gives that person
    all of the savings and all of the equity. Negative equity and the unpaid balance are shared the same way. Wealth
    added is ending wealth minus starting wealth. Starting wealth uses each person's starting
    pension and an equal share of starting cash, ISA, and home equity.
    """
    adults = state.members
    if not adults:
        raise ValueError("A household needs at least one adult.")
    liquid = state.liquid_wealth() / cpi_cum
    equity = state.home_equity() / cpi_cum
    share = liquid / len(adults)
    equity_share = equity / len(adults)
    unpaid_share = state.unpaid / cpi_cum / len(adults)
    start_share = (start_savings + start_equity) / len(adults)
    results = []
    for member in adults:
        pension = state.after_pension_tax(state.pensions[member]) / cpi_cum
        start_pension = state.after_pension_tax(start_pensions[member])
        end_pension = _median_pounds(pension)
        end_wealth = _median_pounds(pension + share + equity_share - unpaid_share)
        start_wealth = start_pension + start_share
        results.append(
            MemberResult(
                member=member,
                end_pension=end_pension,
                pension_added=end_pension - round(start_pension),
                savings_share=_median_pounds(share),
                equity_share=_median_pounds(equity_share),
                end_wealth=end_wealth,
                wealth_added=end_wealth - round(start_wealth),
                unpaid_share=_median_pounds(unpaid_share),
            )
        )
    return tuple(results)


def per_path_results(
    state: HouseholdState, cpi_cum: np.ndarray, seed: int, months: int
) -> PerPathResults:
    """Return each future's final wealth in today's money and whether its cash ran low."""
    liquid = state.liquid_wealth() / cpi_cum
    pension = state.reported_pension() / cpi_cum
    equity = state.home_equity() / cpi_cum
    unpaid = state.unpaid / cpi_cum
    return PerPathResults(
        seed=seed,
        months=months,
        total_wealth=_read_only(liquid + pension + equity - unpaid),
        accessible_savings=_read_only(liquid),
        pension=_read_only(pension),
        home_equity=_read_only(equity),
        child_savings=_read_only(child_savings(state) / cpi_cum),
        low_cash=_read_only(state.cash_stress),
        unpaid=_read_only(unpaid),
    )


def _paths(result: SimulationResult) -> PerPathResults:
    """Return a result's per-path results, or raise if the run did not keep them."""
    if result.per_path is None:
        raise ValueError(
            f"Scenario '{result.name}' has no per-path results. Run it with per_path=True."
        )
    return result.per_path


def _check_paired(scenario: PerPathResults, reference: PerPathResults) -> None:
    """Raise if two runs do not share the same simulated futures."""
    settings = (
        ("seeds", scenario.seed, reference.seed),
        ("numbers of futures", len(scenario.total_wealth), len(reference.total_wealth)),
        ("lengths in months", scenario.months, reference.months),
    )
    for label, ours, theirs in settings:
        if ours != theirs:
            raise ValueError(f"Cannot compare results with different {label}: {ours} and {theirs}.")


def _difference(scenario: np.ndarray, reference: np.ndarray) -> PairedDifference:
    """Summarize the paired difference of one wealth metric."""
    values = _read_only(scenario - reference)
    p10, p50, p90 = (round(float(value)) for value in np.percentile(values, PERCENTILES))
    ahead = round(float(np.mean(values > 0) * 100.0), 2)
    return PairedDifference(OutputBasis.TODAYS_MONEY, values, p10, p50, p90, ahead)


def compare_results(
    scenario: SimulationResult, reference: SimulationResult
) -> Mapping[str, PairedDifference]:
    """Compare two results future by future at the end of the run.

    Args:
        scenario: The result to compare, run with `per_path=True`.
        reference: The result to compare against, run with `per_path=True`.

    Returns:
        The paired difference of each wealth metric, by metric name.

    Raises:
        ValueError: If either result has no per-path results, or the runs differ in seed,
            number of futures, or length.
    """
    ours, theirs = _paths(scenario), _paths(reference)
    _check_paired(ours, theirs)
    return {
        name: _difference(getattr(ours, name), getattr(theirs, name)) for name in PER_PATH_WEALTH
    }
