"""Compares results against a reference scenario."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.adapter import ScenarioResult
from app.outputs import Basis, Output
from household_planner.comparison import compare_results

if TYPE_CHECKING:
    from app.state import AppState

REFERENCE_KEY = "reference"
"""The display setting that holds the name of the reference scenario."""

MAIN_MEASURES: frozenset[str] = frozenset(
    {
        "end_wealth_p50",
        "end_liquid",
        "end_pension",
        "end_wealth_p10",
        "home_budget_1",
        "low_cash_pct",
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

AHEAD_HEADING = "How often one scenario ends ahead"
"""The heading of the paired share of futures."""

AHEAD_NOTE = (
    "Each scenario is run on the same simulated futures. "
    "The share is rounded to the nearest percent. "
    "It counts those futures. It is not a forecast to the last decimal."
)
"""What the paired share means, without claiming extra precision."""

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
    return gap < 0 if output.key in LOWER_IS_BETTER else gap > 0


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


def ahead_pct(run: ScenarioResult, base: ScenarioResult) -> float | None:
    """Return the share of paired futures in which `run` ends with more total wealth.

    Returns `None` when the two results cannot be paired, including a comparison of a
    scenario with itself.
    """
    if run is base or run.name == base.name or not can_pair(run, base):
        return None
    return compare_results(run.result, base.result)["total_wealth"].ahead_pct


def format_ahead_share(share: float) -> str:
    """Round a paired share to a household phrase, without extra decimals."""
    if share <= 0:
        return "none of them"
    if share >= 100:
        return "every one of them"
    shown = round(share)
    if shown <= 0:
        return "under 1% of them"
    if shown >= 100:
        return "over 99% of them"
    return f"about {shown}% of them"


def ahead_sentence(run: ScenarioResult, base: ScenarioResult) -> str:
    """Say how often `run` ends ahead of the reference on the same futures."""
    share = ahead_pct(run, base)
    paths = run.result.per_path
    if share is None or paths is None:
        return UNPAIRED_NOTE
    n_paths = len(paths.total_wealth)
    return (
        f"On the same {n_paths:,} futures, {run.name} ends with more total wealth than "
        f"{base.name} in {format_ahead_share(share)}."
    )
