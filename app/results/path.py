"""The total-wealth path over the simulation period."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

import seaborn as sns
from matplotlib.figure import Figure
from nicegui import ui

from app.adapter import ScenarioResult
from app.outputs import month_label
from app.results import charts, compare, monthly
from app.style import box, dot, text
from app.wealth_path import SAMPLE_COUNT
from household_planner.calendar import Calendar, CalendarMonth
from household_planner.result import MonthlyRange

if TYPE_CHECKING:
    from app.layout import Shell

BAND = 0.18
SAMPLE_ALPHA = 0.35
RANGE_STYLE = "--"

CAPTION = (
    "Each solid line is typical total wealth. For {name}, the dashed lines are the "
    "pessimistic and optimistic outcomes through time, and the thin lines are a few "
    "simulated futures. "
    "A simulated future can rise and fall from month to month. Each percentile is that "
    "month's own figure, so those lines can look smoother than one future. Amounts are "
    "in today's money."
)
MISSING = "These results have no monthly wealth. Run the simulation again to see wealth over time."


@dataclass(frozen=True)
class PathView:
    """What the wealth path chart draws.

    Attributes:
        rows: Each scenario's ending outputs and color.
        wealth: Each scenario's monthly total wealth, in the same order as `rows`.
        samples: Sampled futures of the reference scenario.
        reference: Name of the reference scenario.
        months: Number of simulated months.
        start: First calendar month of the run.
    """

    rows: tuple[charts.Series, ...]
    wealth: tuple[MonthlyRange, ...]
    samples: tuple[tuple[float, ...], ...]
    reference: str
    months: int
    start: CalendarMonth

    def month(self, offset: int) -> str:
        """Return the calendar month at an offset of the run."""
        return month_label(Calendar(self.start).month_at(offset))


def _wealth(run: ScenarioResult) -> MonthlyRange | None:
    """Return monthly total wealth, or `None` if the run has none."""
    values = (run.result.monthly or {}).get("total_wealth")
    return values if isinstance(values, MonthlyRange) else None


def build_view(shell: Shell) -> PathView | None:
    """Gather the wealth path for the current results.

    Returns `None` when any result lacks monthly total wealth.
    """
    state = shell.state
    rows = charts.series_of(state)
    wealth = []
    for run in state.results:
        series = _wealth(run)
        if series is None or len(series.p50) != run.period.months:
            return None
        wealth.append(series)
    reference = compare.reference(state)
    samples = reference.wealth_paths
    start = state.results[0].period.start
    return PathView(
        tuple(rows),
        tuple(wealth),
        samples,
        reference.name,
        state.results[0].period.months,
        start,
    )


def title(view: PathView) -> str:
    """Compare typical total wealth in the last month."""
    last = {row.name: wealth.p50[-1] for row, wealth in zip(view.rows, view.wealth, strict=True)}
    base = view.reference
    mine = last[base]
    others = [name for name in last if name != base]
    when = view.month(view.months - 1)
    if not others:
        return f"Typical total wealth in {when} is {charts.short_money(mine)} for {base}"
    other = max(others, key=lambda name: last[name])
    gap = mine - last[other]
    if gap == 0:
        return f"Typical total wealth in {when} is the same for {base} and {other}"
    side = "higher" if gap > 0 else "lower"
    amount = charts.short_money(abs(gap))
    return f"Typical total wealth in {when} is {amount} {side} for {base} than for {other}"


def _limits(view: PathView) -> tuple[float, float]:
    """Return the value axis span, including the sampled futures."""
    shown: list[float] = []
    for wealth in view.wealth:
        shown += [min(wealth.p10), max(wealth.p90)]
    for sample in view.samples:
        shown += [min(sample), max(sample)]
    low, high = min(shown), max(shown)
    if low == high:
        pad = abs(high) * 0.1 or 100.0
        return low - pad, high + pad
    pad = (high - low) * 0.1
    return low - pad, high + pad


def path_chart(view: PathView, width: float) -> Figure:
    """Draw typical wealth, the reference range, and a few simulated futures."""
    narrow = width < 5
    figure, axes = charts._figure(width, 3.2 if narrow else 3.8)
    months = list(range(view.months))
    reference = next(row for row in view.rows if row.name == view.reference)
    ref_wealth = view.wealth[view.rows.index(reference)]
    axes.fill_between(
        months, ref_wealth.p10, ref_wealth.p90, color=reference.color, alpha=BAND, linewidth=0
    )
    for sample in view.samples:
        axes.plot(
            months,
            sample,
            color=reference.color,
            linewidth=0.8,
            alpha=SAMPLE_ALPHA,
            solid_capstyle="round",
        )
    axes.plot(months, ref_wealth.p10, color=reference.color, linewidth=1.3, linestyle=RANGE_STYLE)
    axes.plot(months, ref_wealth.p90, color=reference.color, linewidth=1.3, linestyle=RANGE_STYLE)
    for row, wealth in zip(view.rows, view.wealth, strict=True):
        sns.lineplot(
            x=months,
            y=list(wealth.p50),
            color=row.color,
            linewidth=2.6 if row.name == view.reference else 1.9,
            estimator=None,
            legend=False,
            ax=axes,
        )
    axes.set_xlim(0, max(view.months - 1, 0))
    axes.set_ylim(*_limits(view))
    axes.grid(axis="y", color=charts.LINE, linewidth=0.6)
    axes.set_axisbelow(True)
    charts._money_axis(axes.yaxis, 4 if narrow else 5)
    axes.set_ylabel("Total wealth\n(£, today's money)")
    axes.set_xlabel("Calendar month")
    if view.months == 1:
        axes.set_xticks([0], [view.month(0)])
    else:
        ticks = monthly._month_ticks(view.months, width)
        charts._label_months(axes, {month: view.month(month) for month in ticks})
    return figure


def _legend(view: PathView) -> None:
    """Name the scenarios and the range marks."""
    with box("hp-legend"):
        for row in view.rows:
            with box(tag="span"):
                dot(row.color)
                text(row.name, tag="span")
    charts._legend(
        [
            ("Typical (median)", "hp-line"),
            ("Pessimistic and optimistic lines", "hp-band"),
            ("A few simulated futures", "hp-sample"),
        ]
    )


def render(shell: Shell) -> None:
    """Draw total wealth over the months of the run."""
    ui.html(charts.CSS, sanitize=False, tag="style")
    view = build_view(shell)
    if view is None:
        with charts._card("Wealth over time", "No wealth over time to show", MISSING, "chart:path"):
            return
    heading = title(view)
    caption = CAPTION.format(name=view.reference)
    with charts._card("Wealth over time", heading, caption, "chart:path"):
        data = (
            tuple(
                (row.name, row.color, wealth.p10, wealth.p50, wealth.p90)
                for row, wealth in zip(view.rows, view.wealth, strict=True)
            ),
            view.samples,
            view.reference,
        )
        sizes = [("wide", 9.0), ("medium", 5.0), ("narrow", 3.4)]
        with box("hp-chart-box hp-full"):
            for kind, size in sizes:
                image = box(f"hp-chart hp-chart-{kind}", "img")
                image.props["src"] = charts._cached((data, "path"), partial(path_chart, view), size)
                image.props["alt"] = heading
        _legend(view)
        if view.samples:
            count = len(view.samples)
            noun = "future" if count == 1 else "futures"
            text(
                f"The thin lines are {count} of the simulated {noun} for {view.reference}.",
                "hp-muted",
            )
        elif SAMPLE_COUNT:
            text("This run has no sampled futures to draw.", "hp-muted")
