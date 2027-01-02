"""Compares results against a reference scenario."""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from app.adapter import ScenarioResult, wealth_gap
from app.outputs import UNPAID_CHANCE, Basis, Output, is_unpaid

if TYPE_CHECKING:
    from app.state import AppState
    from household_planner.comparison import PairedDifference

REFERENCE_KEY = "reference"
"""The display setting that holds the name of the reference scenario."""

MAIN_MEASURES: frozenset[str] = frozenset(
    {
        "end_wealth_p50",
        "end_liquid",
        "end_pension",
        "end_wealth_p10",
        "home_budget_1",
        "unpaid_p50",
        "low_cash_pct",
        UNPAID_CHANCE,
    }
)
"""Outputs shown on a mobile scenario card before it is expanded."""

LOWER_IS_BETTER: frozenset[str] = frozenset(
    {"remortgage_payment_p50", "low_cash_pct", "could_not_buy_pct"}
)
"""Outputs for which a smaller value is the better result."""

RATE_NOTE = (
    "Differences in chances are in percentage points (pp): "
    "a rise from 10.00% to 12.00% is +2.00 pp."
)

LEAD_NOTE = (
    "Total wealth in today's money, compared future by future. "
    "Gaps can differ from the charts below."
)
"""What the paired share and gap measure."""

AHEAD_NOTE = (
    "Every scenario runs on the same simulated futures. Shares are rounded to the nearest percent."
)
"""What the paired share means, without claiming extra precision."""

GAP_NOTE = (
    "The typical gap is the median of the gaps in "
    "each future, so it can differ from the gap between the typical outcomes in the charts "
    "below. The range runs from the 10th to the 90th percentile."
)
"""How to read the paired gap in total wealth."""

UNPAIRED_NOTE = (
    "These results cannot be paired future by future, so there is no share of the same "
    "futures in which one scenario ends ahead."
)
"""Shown when two runs do not share the same seed, path count, and length."""


def color_note(reference_name: str) -> str:
    """Explain the colors of the differences from the reference."""
    return f"Green is better than {reference_name}, red is worse."


def reference(state: AppState) -> ScenarioResult:
    """Return the reference scenario's result.

    The chosen scenario is used while it has results. Otherwise the first result is the
    reference.
    """
    chosen = state.display_settings.get(REFERENCE_KEY)
    for run in state.results:
        if run.name == chosen:
            return run
    return state.results[0]


def set_reference(state: AppState, name: str) -> None:
    """Make a scenario with results the reference.

    Raises:
        ValueError: If no result has that name.
    """
    if name not in {run.name for run in state.results}:
        raise ValueError(f"No results for scenario '{name}'.")
    state.display_settings[REFERENCE_KEY] = name


def _shown(output: Output, value: float) -> float:
    """Round a value to the precision at which it is displayed."""
    digits = 2 if output.basis is Basis.PERCENTAGE else 0
    return float(f"{value:.{digits}f}")


def difference(output: Output, base: Output) -> float | None:
    """Return an output minus the reference's output, or `None` if either is empty.

    Both values are rounded as displayed first, so the difference matches the shown values.

    Raises:
        ValueError: If the outputs are different measures.
    """
    if output.key != base.key:
        raise ValueError(f"Cannot compare '{output.key}' with '{base.key}'.")
    if output.value is None or base.value is None:
        return None
    return _shown(output, _shown(output, output.value) - _shown(base, base.value))


def format_difference(output: Output, gap: float | None) -> str:
    """Format a difference as signed pounds or percentage points."""
    if gap is None:
        return "no comparison"
    if gap == 0:
        return "no change"
    sign = "+" if gap > 0 else "−"
    if output.basis is Basis.PERCENTAGE:
        return f"{sign}{abs(gap):.2f} pp"
    return f"{sign}£{abs(gap):,.0f}"


def is_better(output: Output, gap: float | None) -> bool | None:
    """Return whether a difference is an improvement, or `None` if there is none."""
    if not gap:
        return None
    lower = output.key in LOWER_IS_BETTER or is_unpaid(output.key)
    return gap < 0 if lower else gap > 0


def can_pair(run: ScenarioResult, base: ScenarioResult) -> bool:
    """Return whether two results share the same simulated futures."""
    ours, theirs = run.result.per_path, base.result.per_path
    if ours is None or theirs is None:
        return False
    return (
        ours.seed == theirs.seed
        and ours.months == theirs.months
        and len(ours.total_wealth) == len(theirs.total_wealth)
    )


def paired_gap(run: ScenarioResult, base: ScenarioResult) -> PairedDifference | None:
    """Return the engine's paired difference in total wealth.

    Returns `None` when the two results cannot be paired, including a comparison of a
    scenario with itself.
    """
    if run is base or run.name == base.name or not can_pair(run, base):
        return None
    return wealth_gap(run, base)


def _wins(gap: PairedDifference) -> tuple[int, int]:
    """Count the futures ahead exactly, since the engine rounds its share."""
    return int(np.count_nonzero(gap.values > 0)), len(gap.values)


def ahead_wins(run: ScenarioResult, base: ScenarioResult) -> tuple[int, int] | None:
    """Return how many paired futures `run` ends ahead on, and how many futures there are.

    The count uses each future's unrounded total wealth. Returns `None` when the two results
    cannot be paired, including a comparison of a scenario with itself.
    """
    gap = paired_gap(run, base)
    return None if gap is None else _wins(gap)


def format_ahead_share(wins: int, n_paths: int) -> str:
    """Round a paired win count to a household phrase, without extra decimals.

    "None" and "every" are used only when the count is exactly 0 or exactly every future.
    """
    if n_paths <= 0:
        raise ValueError("A paired share needs at least one future.")
    if wins <= 0:
        return "none of the futures"
    if wins >= n_paths:
        return "every future"
    shown = round(wins / n_paths * 100.0)
    if shown <= 0:
        return "under 1% of futures"
    if shown >= 100:
        return "over 99% of futures"
    return f"about {shown}% of futures"


def ahead_sentence(
    run: ScenarioResult, base: ScenarioResult, gap: PairedDifference | None = None
) -> str:
    """Say how often `run` ends ahead of the reference on the same futures."""
    gap = paired_gap(run, base) if gap is None else gap
    if gap is None:
        return UNPAIRED_NOTE
    if is_level(gap):
        return "Level in every future"
    wins, n_paths = _wins(gap)
    if wins == 0:
        return "Never ahead"
    return f"Ahead in {format_ahead_share(wins, n_paths)}"


def is_level(gap: PairedDifference) -> bool:
    """Whether two scenarios end with the same total wealth in every future."""
    return not np.any(gap.values)


def format_gap(value: int) -> str:
    """Format a paired gap as signed whole pounds."""
    if value == 0:
        return "£0"
    return f"{'+' if value > 0 else '−'}£{abs(value):,}"


def gap_sentence(gap: PairedDifference) -> str:
    """Say the typical paired gap and its 10th to 90th percentile range."""
    return (
        f"Typical gap {format_gap(gap.p50)}\n"
        f"8 in 10 gaps: {format_gap(gap.p10)} to {format_gap(gap.p90)}"
    )
