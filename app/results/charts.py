"""Comparison charts for the results column."""

from __future__ import annotations

import base64
import io
import math
import statistics
import textwrap
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Any, cast

import matplotlib
import seaborn as sns
from matplotlib.axes import Axes
from matplotlib.axis import Axis
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter, MaxNLocator
from nicegui import ui

from app.adapter import ScenarioResult, StressOutcome, stress_data_help
from app.fits import LoadedFits
from app.outputs import (
    ASSUMPTIONS_TOPIC,
    DRIVER_GROUPS,
    DRIVERS_NOTE,
    PESSIMISTIC_NOTE,
    START_MONTH_NOTE,
    STRESS_BADGE,
    STRESS_CASES,
    STRESS_FAILED,
    STRESS_PENDING,
    STRESS_TITLE,
    STRESS_TOPIC,
    TODAYS_MONEY_NOTE,
    Output,
    assumption_lead,
    housing_note,
    is_budget,
    is_price,
    month_label,
    pension_tax_note,
    stress_about,
    stress_label,
    stress_money,
    stress_note,
)
from app.results import compare, fold
from app.style import box, button, dot, text

if TYPE_CHECKING:
    from app.layout import Shell
    from app.state import AppState

TARGET_KEY = "house_budget_target"
"""The display setting that holds the target house budget range as `[low, high]` in pounds."""

INK = "#1d2430"
MUTED = "#5d6776"
LINE = "#dfe3e8"
TARGET_FILL = "#e3e5e8"
HATCH = "////"
_STYLE: dict[Any, Any] = {
    "font.size": 9,
    "text.color": INK,
    "axes.labelcolor": MUTED,
    "axes.edgecolor": LINE,
    "xtick.color": MUTED,
    "ytick.color": MUTED,
    "hatch.color": "white",
    "hatch.linewidth": 1.5,
}

CSS = """
.hp-charts:empty, .hp-folded-charts:empty { display: none; }
.hp-folded-charts { display: flex; flex-direction: column; gap: 8px; }
.hp-folded-charts .hp-chart-box { max-width: 640px; }
.hp-charts {
  align-items: start; display: grid; grid-template-columns: repeat(auto-fit, minmax(min(340px, 100%), 1fr)); gap: 12px;
}
.hp-topic {
  font-size: 12px; font-weight: 650; color: var(--muted); text-transform: uppercase;
  letter-spacing: .04em;
}
.hp-chart { display: none; width: 100%; height: auto; }
.hp-chart-box { container-type: inline-size; }
.hp-chart-medium { display: block; max-width: 640px; }
@container (min-width: 760px) {
  .hp-chart-box.hp-full .hp-chart-medium { display: none; }
  .hp-chart-wide { display: block; }
}
@container (max-width: 400px) {
  .hp-chart-medium { display: none; }
  .hp-chart-narrow { display: block; }
}
.hp-legend { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: 13px; color: var(--muted); }
.hp-legend > span { display: inline-flex; align-items: center; gap: 6px; overflow-wrap: anywhere; }
.hp-swatch { width: 14px; height: 12px; flex: none; display: inline-block; background: #8b97a6; }
.hp-swatch.hp-sample { height: 1px; width: 16px; opacity: .45; }
.hp-swatch.hp-hatched {
  background: repeating-linear-gradient(45deg, #8b97a6 0 2px, #fff 2px 4px);
  border: 1px solid #8b97a6;
}
.hp-swatch.hp-target { background: #e3e5e8; border: 1px solid #c9cfd7; }
.hp-swatch.hp-price {
  background: repeating-linear-gradient(90deg, #5d6776 0 4px, #fff 4px 7px);
  border: 1px solid #5d6776;
}
.hp-target-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.hp-target-row .q-field { flex: 1 1 120px; min-width: 0; }
.hp-target-row .q-field__control, .hp-target-row .q-field__native { min-height: 40px; }
.hp-target-error { color: var(--err); font-size: 13px; }
.hp-target-error:empty { display: none; }
.hp-no-housing {
  background: var(--soft); border-radius: 8px; padding: 8px 10px; font-size: 13px;
  color: var(--muted); overflow-wrap: anywhere;
}
.hp-trust {
  display: grid; grid-template-columns: minmax(0, 1.45fr) minmax(240px, .9fr);
  gap: 12px; align-items: stretch; min-width: 0; container-type: inline-size;
}
.hp-assumptions { min-width: 0; }
.hp-assumptions h3 { overflow-wrap: anywhere; }
.hp-facts { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.hp-fact { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.hp-fact strong { font-size: 14px; }
.hp-fact p, .hp-assumption-line { color: var(--muted); font-size: 13px; overflow-wrap: anywhere; }
.hp-driver-links { display: flex; flex-wrap: wrap; gap: 6px; min-width: 0; }
.hp button.hp-driver-link {
  min-height: 40px; padding: 7px 10px; overflow-wrap: anywhere; white-space: normal;
}
@container (max-width: 860px) {
  .hp-trust { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 860px) {
  .hp-trust { grid-template-columns: minmax(0, 1fr); }
}
.hp-stress { min-width: 0; background: #f7f1e8; border-color: #e2d3bf; }
.hp-stress h3 { overflow-wrap: anywhere; }
.hp-stress-missing { overflow-wrap: anywhere; font-size: 13px; }
.hp-stress-badge {
  display: inline-flex; align-items: center; width: fit-content; font-size: 11px;
  font-weight: 650; padding: 2px 8px; border-radius: 99px; background: #efe2d0; color: #5c4a32;
}
.hp-stress-grid {
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; min-width: 0;
}
.hp-stress-card {
  background: var(--surface); border: 1px solid #e2d3bf; border-radius: 9px; padding: 12px;
  display: flex; flex-direction: column; gap: 8px; min-width: 0;
}
.hp-stress-card.hp-stress-error { border-color: #e3b4b0; background: #fdecea; }
.hp-stress-card h3, .hp-stress-card p { overflow-wrap: anywhere; }
.hp-case-rows { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.hp-case-row {
  display: flex; justify-content: space-between; gap: 8px; align-items: baseline; min-width: 0;
}
.hp-case-row > span:first-child {
  display: flex; align-items: center; gap: 6px; min-width: 0; overflow-wrap: anywhere;
}
.hp-case-row > span:last-child {
  font-weight: 650; white-space: nowrap; font-variant-numeric: tabular-nums;
}
.hp-stress .hp-btn { align-self: flex-start; }
@container (max-width: 860px) {
  .hp-stress-grid { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 860px) {
  .hp-stress-grid { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 400px) {
  .hp-case-row { flex-wrap: wrap; }
  .hp-case-row > span:last-child { white-space: normal; }
}
"""


@dataclass(frozen=True)
class Series:
    """One scenario's outputs and color."""

    name: str
    color: str
    outputs: dict[str, Output]

    def value(self, key: str) -> float:
        """Return the value of an output that is present."""
        value = self.outputs[key].value
        if value is None:
            raise ValueError(f"'{self.name}' has no value for '{key}'.")
        return float(value)

    @property
    def budgets(self) -> list[Output]:
        """The house budgets present in check order."""
        return [o for o in self.outputs.values() if is_budget(o.key) and o.value is not None]

    @property
    def prices(self) -> list[Output]:
        """The new-home prices present in check order."""
        return [o for o in self.outputs.values() if is_price(o.key) and o.value is not None]

    @property
    def has_remortgage(self) -> bool:
        """Whether the remortgage outputs are present."""
        return all(
            self.outputs[key].value is not None
            for key in ("ltv_within_threshold_pct", "remortgage_payment_p50")
        )

    @property
    def has_new_home(self) -> bool:
        """Whether the scenario has a New home event, even if its checks fall after the end."""
        return any(
            o.value is not None or o.after_end for o in self.outputs.values() if is_budget(o.key)
        )

    @property
    def remortgages(self) -> bool:
        """Whether the current home remortgages, even if the first remortgage is after the end."""
        return self.has_remortgage or self.outputs["ltv_within_threshold_pct"].after_end


def series_of(state: AppState) -> list[Series]:
    """Return each result with its scenario color."""
    return [_series(run, state.color(run.name)) for run in state.results]


def _series(run: ScenarioResult, color: str) -> Series:
    period = (month_label(run.period.start), month_label(run.period.end))
    return Series(run.name, color, {o.key: replace(o, period=period) for o in run.outputs})


def short_money(value: float) -> str:
    """Format pounds compactly, such as `£892k` or `£1.38m`."""
    sign = "-" if value < 0 else ""
    size = abs(value)
    if size >= 999_500:
        body = f"{size / 1e6:.2f}".rstrip("0").rstrip(".") + "m"
    elif size >= 1_000:
        body = f"{size / 1e3:.0f}k"
    else:
        body = f"{size:.0f}"
    return f"{sign}£{body}"


def percent(value: float) -> str:
    """Format a rate as a percentage with two decimals."""
    return f"{value:.2f}%"


def _pair(rows: Sequence[Series], reference: str, key: str) -> tuple[Series, Series | None]:
    """Return the reference and the highest other scenario on a measure.

    When the reference is not among `rows`, the highest scenario takes its place.
    """
    ranked = sorted(rows, key=lambda row: row.value(key), reverse=True)
    base = next((row for row in rows if row.name == reference), ranked[0])
    other = next((row for row in ranked if row is not base), None)
    return base, other


def _end(rows: Sequence[Series]) -> str:
    return rows[0].outputs["end_wealth_p50"].period[1]


def wealth_title(rows: Sequence[Series], reference: str) -> str:
    """Compare the reference's typical total wealth with the best other scenario."""
    base, other = _pair(rows, reference, "end_wealth_p50")
    if other is None:
        return f"{base.name} typically ends with {short_money(base.value('end_wealth_p50'))}"
    gap = base.value("end_wealth_p50") - other.value("end_wealth_p50")
    if gap == 0:
        return f"{base.name} and {other.name} typically end with the same total wealth"
    side = "ahead of" if gap > 0 else "behind"
    title = f"{base.name} typically ends {short_money(abs(gap))} {side} {other.name}"
    ahead, behind = (base, other) if gap > 0 else (other, base)
    if behind.value("end_wealth_p10") > ahead.value("end_wealth_p10"):
        title += f", but {behind.name} holds up better in a pessimistic future"
    return title


def split_title(rows: Sequence[Series], reference: str) -> str:
    """Compare the reference's accessible savings with the highest other scenario."""
    base, other = _pair(rows, reference, "end_liquid")
    if other is None:
        return f"{base.name} typically holds {short_money(base.value('end_liquid'))} in accessible savings"
    gap = base.value("end_liquid") - other.value("end_liquid")
    if gap == 0:
        return f"{base.name} typically holds the same accessible savings as {other.name}"
    word = "more" if gap > 0 else "less"
    return f"{base.name} typically holds {short_money(abs(gap))} {word} accessible savings than {other.name}"


def _reached(row: Series, target: float) -> Output | None:
    """Return the first check at which a scenario's budget reaches the target."""
    budgets = sorted(row.budgets, key=lambda o: o.check_month or 0)
    return next((o for o in budgets if float(o.value or 0) >= target), None)


def _price_at(row: Series, budget: Output) -> Output | None:
    """Return the price that shares a budget check month."""
    return next(
        (
            price
            for price in row.prices
            if price.check_month == budget.check_month and price.value is not None
        ),
        None,
    )


def house_title(rows: Sequence[Series], reference: str, target: tuple[float, float] | None) -> str:
    """Compare next-home budgets with the price, and say when a set target is reached."""
    shared = [
        o.key for o in rows[0].budgets if all(r.outputs[o.key].value is not None for r in rows)
    ]
    if not shared:
        base = next((row for row in rows if row.name == reference), rows[0])
        return house_title([base], base.name, target)
    first = shared[0]
    last = shared[-1]
    base, other = _pair(rows, reference, first)
    if target is None:
        budget = base.outputs[last]
        price = _price_at(base, budget)
        amount, date = short_money(float(budget.value or 0)), budget.check_date
        if price is not None:
            asked = short_money(float(price.value or 0))
            if float(budget.value or 0) >= float(price.value or 0):
                title = f"{base.name} can typically afford the {asked} home in {date}"
            else:
                gap = short_money(float(price.value or 0) - float(budget.value or 0))
                title = f"{base.name} typically falls {gap} short of the {asked} home in {date}"
            if other is None:
                return title
            theirs = base.outputs[first]
            rival = other.outputs[first]
            if theirs.value != rival.value:
                side = "higher" if float(theirs.value or 0) > float(rival.value or 0) else "lower"
                gap = short_money(abs(float(theirs.value or 0) - float(rival.value or 0)))
                return (
                    f"{title}. {base.name} has a next-home budget {gap} {side} than "
                    f"{other.name} in {theirs.check_date}"
                )
            return title
        if other is None:
            title = f"{base.name} typically has a {amount} next-home budget in {date}"
        else:
            gap = base.value(first) - other.value(first)
            if gap == 0:
                title = f"{base.name} and {other.name} have the same next-home budget in {date}"
            else:
                side = "higher" if gap > 0 else "lower"
                title = (
                    f"{base.name} has a next-home budget {short_money(abs(gap))} {side} than "
                    f"{other.name} in {date}"
                )
        return f"{title}. Set your own target to see who reaches it"
    goal = short_money(target[0])
    hit = _reached(base, target[0])
    if hit is None:
        title = f"{base.name} does not reach your {goal} target"
    else:
        title = f"{base.name} reaches your {goal} target by {hit.check_date}"
    if other is None:
        return title
    theirs = _reached(other, target[0])
    if hit is None:
        if theirs is None:
            return f"Neither {base.name} nor {other.name} reaches your {goal} target"
        return f"{title}, while {other.name} does by {theirs.check_date}"
    if theirs is None:
        return f"{title}, while {other.name} does not"
    mine, rival = hit.check_month or 0, theirs.check_month or 0
    if mine == rival:
        return f"{title}, at the same time as {other.name}"
    return f"{title}, {'before' if mine < rival else 'after'} {other.name}"


def _article(value: float) -> str:
    shown = f"{value:.2f}"
    whole = shown.split(".")[0]
    return "an" if whole.startswith("8") or whole in ("11", "18") else "a"


def remortgage_title(rows: Sequence[Series], reference: str) -> str:
    """Compare the reference's chance of meeting the loan-to-value threshold."""
    base, other = _pair(rows, reference, "ltv_within_threshold_pct")
    threshold = percent(base.outputs["ltv_within_threshold_pct"].threshold or 0.0)
    chance = base.value("ltv_within_threshold_pct")
    title = (
        f"{base.name} has {_article(chance)} {percent(chance)} chance of a loan-to-value "
        f"at or below {threshold}"
    )
    if other is None:
        return title
    theirs = percent(other.value("ltv_within_threshold_pct"))
    if theirs == percent(chance):
        return f"{title}, the same as {other.name}"
    return f"{title}, against {theirs} for {other.name}"


def stress_title(rows: Sequence[Series], reference: str) -> str:
    """Compare the reference's chance of running low on cash with the most exposed other."""
    base, other = _pair(rows, reference, "low_cash_pct")
    mine = base.value("low_cash_pct")
    if other is None:
        if mine == 0:
            return f"{base.name} does not run low on cash"
        return f"{base.name} has {_article(mine)} {percent(mine)} chance of running low on cash"
    theirs = other.value("low_cash_pct")
    if mine == theirs == 0:
        return "No scenario runs low on cash"
    if mine == theirs:
        return (
            f"{base.name} and {other.name} are equally likely to run low on cash ({percent(mine)})"
        )
    higher, lower = (other, base) if theirs > mine else (base, other)
    return (
        f"{higher.name} is more likely to run low on cash than {lower.name} "
        f"({percent(higher.value('low_cash_pct'))} against {percent(lower.value('low_cash_pct'))})"
    )


def default_target(rows: Sequence[Series]) -> tuple[float, float]:
    """Return a starting target range from the median first-check budget to 10% above it."""
    middle = statistics.median(float(row.budgets[0].value or 0) for row in rows)
    middle = max(middle, 10_000.0)
    step = 10 ** (math.floor(math.log10(middle)) - 1)
    low = round(middle / step) * step
    high = math.ceil(low * 1.1 / step) * step
    return float(low), float(high)


def target_problem(low: float | None, high: float | None) -> str | None:
    """Return why a target range cannot be used, or `None` if it can."""
    if low is None or high is None or not (math.isfinite(low) and math.isfinite(high)):
        return "Enter both ends of the target range."
    if low < 0 or high < 0:
        return "The target range cannot be negative."
    if low > high:
        return "The lower end of the target range must not exceed the upper end."
    return None


def stored_target(state: AppState) -> tuple[float, float] | None:
    """Return the target range the user set, or `None`."""
    stored = state.display_settings.get(TARGET_KEY)
    if isinstance(stored, list | tuple) and len(stored) == 2:
        low, high = stored
        if all(isinstance(v, int | float) for v in stored) and target_problem(low, high) is None:
            return float(low), float(high)
    return None


def target_range(state: AppState, rows: Sequence[Series]) -> tuple[float, float]:
    """Return the stored target range, or a default drawn from the results."""
    return stored_target(state) or default_target(rows)


def _figure(width: float, height: float) -> tuple[Figure, Axes]:
    figure = Figure(figsize=(width, height), dpi=120, layout="constrained")
    axes = figure.add_subplot()
    for side in ("top", "right", "left"):
        axes.spines[side].set_visible(False)
    return figure, axes


def _money_axis(axis: Axis, ticks: int) -> None:
    axis.set_major_locator(MaxNLocator(ticks))
    axis.set_major_formatter(FuncFormatter(lambda value, _: short_money(value)))


def _narrow(width: float) -> bool:
    return width < 5


_PER_INCH = 10.5


def _stacked(rows: Sequence[Series], notes: Sequence[str], width: float) -> bool:
    """Return whether labels need their own line below the scenario names."""
    room = int(width * _PER_INCH)
    return _narrow(width) or any(
        len(row.name) + len(note) + 3 > room for row, note in zip(rows, notes, strict=True)
    )


def _rows_height(rows: Sequence[Series], stacked: bool) -> float:
    return 0.8 + (0.85 if stacked else 0.58) * len(rows)


def _rows_figure(rows: Sequence[Series], width: float, stacked: bool) -> tuple[Figure, Axes]:
    """Return a figure with one row per scenario and room for labels above each bar."""
    figure, axes = _figure(width, _rows_height(rows, stacked))
    _fit_rows(axes, rows, stacked)
    return figure, axes


def _fit_rows(axes: Axes, rows: Sequence[Series], stacked: bool) -> None:
    axes.set_yticks([])
    axes.set_ylabel("")
    axes.set_ylim(len(rows) - 0.7, -0.95 if stacked else -0.75)


def _row_label(axes: Axes, index: int, name: str, note: str, width: float, stacked: bool) -> None:
    """Write a scenario's name and its key value above its bar."""
    room = max(8, int(width * _PER_INCH) - (0 if stacked else len(note) + 3))
    shown = name if len(name) <= room else name[: room - 1].rstrip() + "…"
    transform = axes.get_yaxis_transform()
    style = {"transform": transform, "va": "bottom", "parse_math": False}
    if stacked:
        size = 8 if len(note) > int(width * 12) else 9
        axes.text(0, index - 0.54, shown, fontweight="bold", **style)
        axes.text(0, index - 0.27, note, color=MUTED, fontsize=size, **style)
    else:
        axes.text(0, index - 0.28, shown, fontweight="bold", **style)
        axes.text(1, index - 0.28, note, ha="right", **style)


def _ticks(width: float) -> int:
    return 3 if _narrow(width) else 5


def _axis_label(label: str, width: float) -> str:
    return textwrap.fill(label, int(width * 12), break_on_hyphens=False)


def wealth_chart(rows: Sequence[Series], width: float) -> Figure:
    """Draw each scenario's wealth from the 10th to the 90th percentile."""
    notes = [
        f"Typical {short_money(row.value('end_wealth_p50'))} "
        f"({short_money(row.value('end_wealth_p10'))}–{short_money(row.value('end_wealth_p90'))})"
        for row in rows
    ]
    stacked = _stacked(rows, notes, width)
    figure, axes = _rows_figure(rows, width, stacked)
    for index, row in enumerate(rows):
        low, mid, high = (
            row.value("end_wealth_p10"),
            row.value("end_wealth_p50"),
            row.value("end_wealth_p90"),
        )
        axes.barh(index, high - low, left=low, height=0.36, color=row.color)
        axes.plot([mid, mid], [index - 0.22, index + 0.24], color=INK, linewidth=2)
        _row_label(axes, index, row.name, notes[index], width, stacked)
    axes.margins(x=0.03)
    _money_axis(axes.xaxis, _ticks(width))
    axes.set_xlabel(_axis_label(f"Total wealth in {_end(rows)} (£, today's money)", width))
    return figure


def split_chart(rows: Sequence[Series], width: float) -> Figure:
    """Draw accessible savings and pension as one stacked bar per scenario."""
    notes = [
        f"{short_money(row.value('end_liquid'))} savings · "
        f"{short_money(row.value('end_pension'))} pension after tax"
        for row in rows
    ]
    stacked = _stacked(rows, notes, width)
    figure, axes = _rows_figure(rows, width, stacked)
    for index, row in enumerate(rows):
        liquid, pension = row.value("end_liquid"), row.value("end_pension")
        axes.barh(index, liquid, height=0.36, color=row.color, label="Accessible savings")
        axes.barh(
            index,
            pension,
            left=max(liquid, 0.0),
            height=0.36,
            color=row.color,
            hatch=HATCH,
            edgecolor=row.color,
            linewidth=1,
            label="Pension after tax",
        )
        _row_label(axes, index, row.name, notes[index], width, stacked)
    axes.margins(x=0.03)
    _money_axis(axes.xaxis, _ticks(width))
    axes.set_xlabel(_axis_label(f"Typical balance in {_end(rows)} (£, today's money)", width))
    return figure


def rate_chart(
    rows: Sequence[Series],
    key: str,
    label: str,
    width: float,
    extra: Callable[[Series], str] = lambda _: "",
) -> Figure:
    """Draw one rate per scenario."""
    names = [row.name for row in rows]
    values = [row.value(key) for row in rows]
    notes = [percent(value) + extra(row) for row, value in zip(rows, values, strict=True)]
    stacked = _stacked(rows, notes, width)
    figure, axes = _figure(width, _rows_height(rows, stacked))
    sns.barplot(
        x=values,
        y=names,
        hue=names,
        palette={row.name: row.color for row in rows},
        orient="h",
        width=0.36,
        saturation=1,
        legend=False,
        ax=axes,
    )
    _fit_rows(axes, rows, stacked)
    top = min(100.0, max(1.0, max(values) * 1.1))
    axes.set_xlim(0, top)
    axes.xaxis.set_major_locator(MaxNLocator(2 if _narrow(width) else 3))
    axes.xaxis.set_major_formatter(FuncFormatter(lambda value, _: percent(value)))
    axes.set_xlabel(_axis_label(label, width))
    for index, row in enumerate(rows):
        _row_label(axes, index, row.name, notes[index], width, stacked)
    return figure


def _label_months(axes: Axes, dates: dict[int, str]) -> None:
    """Label the check months whose dates fit side by side, keeping the first and last."""
    months = sorted(dates)
    axes.set_xticks(months, [dates[m] for m in months])
    if len(months) < 3:
        return
    figure = cast(Figure, axes.figure)
    figure.draw_without_rendering()
    boxes = [label.get_window_extent() for label in axes.get_xticklabels()]
    space = 4 * figure.dpi / 72
    shown = [0]
    for index in range(1, len(months) - 1):
        extent = boxes[index]
        if extent.x0 >= boxes[shown[-1]].x1 + space and extent.x1 + space <= boxes[-1].x0:
            shown.append(index)
    shown.append(len(months) - 1)
    kept = [months[i] for i in shown]
    axes.set_xticks(kept, [dates[m] for m in kept])


def house_chart(rows: Sequence[Series], target: tuple[float, float], width: float) -> Figure:
    """Draw each scenario's house budget at its check months against the target range."""
    figure, axes = _figure(width, 3.0 if _narrow(width) else 3.4)
    axes.axhspan(*target, color=TARGET_FILL, zorder=0, gid="target")
    dates: dict[int, str] = {}
    for row in rows:
        budgets = sorted(row.budgets, key=lambda o: o.check_month or 0)
        months = [o.check_month or 0 for o in budgets]
        dates.update({m: o.check_date or "" for m, o in zip(months, budgets, strict=True)})
        sns.lineplot(
            x=months,
            y=[float(o.value or 0) for o in budgets],
            color=row.color,
            linewidth=2.2,
            marker="o",
            markersize=6,
            markeredgecolor=INK,
            markeredgewidth=0.6,
            estimator=None,
            legend=False,
            ax=axes,
        )
        prices = sorted(row.prices, key=lambda o: o.check_month or 0)
        if prices:
            sns.lineplot(
                x=[o.check_month or 0 for o in prices],
                y=[float(o.value or 0) for o in prices],
                color=row.color,
                linewidth=1.6,
                linestyle="--",
                marker="s",
                markersize=5,
                markeredgecolor=INK,
                markeredgewidth=0.6,
                estimator=None,
                legend=False,
                ax=axes,
            )
    axes.margins(x=0.12, y=0.1)
    axes.grid(axis="y", color=LINE, linewidth=0.6)
    axes.set_axisbelow(True)
    _money_axis(axes.yaxis, 4)
    axes.set_xlabel("Check date (month and year)")
    axes.set_ylabel("Typical next-home budget\n(£, check month)")
    _label_months(axes, dates)
    return figure


def _png(draw: Callable[[float], Figure], width: float) -> str:
    with matplotlib.rc_context(_STYLE):
        figure = draw(width)
        buffer = io.BytesIO()
        figure.savefig(buffer, format="png", facecolor="white")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


_CACHE: dict[tuple[object, ...], str] = {}
_CACHE_SIZE = 40


def _cached(key: tuple[object, ...], draw: Callable[[float], Figure], width: float) -> str:
    """Return a chart image, reusing one drawn from the same data."""
    full = (*key, width)
    if full not in _CACHE:
        if len(_CACHE) >= _CACHE_SIZE:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[full] = _png(draw, width)
    return _CACHE[full]


def _image(
    draw: Callable[[float], Figure],
    title: str,
    rows: Sequence[Series],
    *extra: object,
    full: bool = False,
) -> None:
    """Show a chart drawn for each container width it may fill."""
    data = tuple((row.name, row.color, tuple(row.outputs.values())) for row in rows)
    sizes = [("medium", 5.0), ("narrow", 3.4)]
    if full:
        sizes.insert(0, ("wide", 9.0))
    with box("hp-chart-box hp-full" if full else "hp-chart-box"):
        for kind, size in sizes:
            image = box(f"hp-chart hp-chart-{kind}", "img")
            image.props["src"] = _cached((data, *extra), draw, size)
            image.props["alt"] = title


def _card(topic: str, title: str, caption: str, marker: str) -> ui.element:
    card = box("hp-card").mark(marker)
    with card:
        text(topic, "hp-topic")
        text(title, tag="h3").style("overflow-wrap: anywhere")
        text(caption, "hp-muted")
    return card


def _legend(items: Sequence[tuple[str, str]]) -> None:
    with box("hp-legend"):
        for label, classes in items:
            with box(tag="span"):
                box(f"hp-swatch {classes}", "i")
                text(label, tag="span")


def _missing(
    rows: Sequence[Series], present: Callable[[Series], bool], note: str, late: str | None
) -> None:
    """Name the scenarios without a result and those whose months fall after the end."""
    missing = [row.name for row in rows if not present(row)]
    if missing:
        text(f"{note} {', '.join(missing)}.", "hp-no-housing")
    if late:
        text(late, "hp-no-housing")


def _who(names: Sequence[str], rows: Sequence[Series]) -> str:
    return "every scenario" if len(rows) > 1 and len(names) == len(rows) else ", ".join(names)


def _late_budgets(rows: Sequence[Series]) -> str | None:
    late: dict[str, list[str]] = {}
    for row in rows:
        dates = [
            o.check_date or "" for o in row.outputs.values() if is_budget(o.key) and o.after_end
        ]
        if dates:
            late.setdefault(", ".join(dates), []).append(row.name)
    if not late:
        return None
    notes = "; ".join(f"{dates} for {_who(names, rows)}" for dates, names in late.items())
    return f"Next-home budget checks after the simulation ends: {notes}."


def _late_remortgages(rows: Sequence[Series]) -> str | None:
    names = [row.name for row in rows if row.outputs["ltv_within_threshold_pct"].after_end]
    if not names:
        return None
    return (
        f"The current home's first remortgage falls after the simulation ends in "
        f"{_who(names, rows)}."
    )


def _empty_result(
    topic: str,
    title: str,
    marker: str,
    rows: Sequence[Series],
    late: str | None,
    empty: str,
    present: Callable[[Series], bool],
    missing: str,
) -> None:
    if late is None:
        _card(topic, title, empty, marker)
        return
    with _card(topic, title, "These results fall after the simulation ends.", marker):
        _missing(rows, present, missing, late)


def _housed_title(
    rows: Sequence[Series],
    everyone: Sequence[Series],
    reference: str,
    title: Callable[[str], str],
    present: Callable[[Series], bool],
    missing: str,
) -> str:
    """Return a housing title, saying so when the reference has no such result."""
    if any(row.name == reference for row in rows):
        return title(reference)
    chosen = next(row for row in everyone if row.name == reference)
    if present(chosen):
        reason = f"This falls after the simulation ends for {reference}."
    else:
        reason = missing
    return f"{reason} {title(rows[0].name)}"


def fit_versions(fits: LoadedFits) -> tuple[str, ...]:
    """Return the data versions of the fits a run used."""
    return tuple(source.version for loaded in fits.values() for source in loaded.fit.data)


def run_fit_versions(shell: Shell) -> tuple[str, ...]:
    """Return the data versions of the fits that produced the quoted range."""
    results = shell.state.results
    return fit_versions(results[0].fits) if results else ()


def _open_driver(shell: Shell, driver_id: str) -> None:
    """Open the Models page for one fitted driver group."""
    shell.models.open_driver(driver_id)


def render_assumptions(shell: Shell) -> None:
    """Draw the assumptions that produced the wealth range."""
    versions = run_fit_versions(shell)
    with box("hp-card hp-assumptions").mark("assumptions"):
        text(ASSUMPTIONS_TOPIC, "hp-topic")
        text(assumption_lead(versions), tag="h3")
        with box("hp-facts"):
            with box("hp-fact"):
                text("Money basis", tag="strong")
                text(TODAYS_MONEY_NOTE, tag="p")
                ran = shell.state.ran_with or shell.state.config
                if ran is not None:
                    rate = ran.household.household.pension_tax_rate
                    text(pension_tax_note(rate), tag="p").mark("assumptions-pension-tax")
            with box("hp-fact"):
                text("What Pessimistic means", tag="strong")
                text(PESSIMISTIC_NOTE, tag="p")
            with box("hp-fact"):
                text("Drivers in this run", tag="strong")
                text(DRIVERS_NOTE, tag="p")
                with box("hp-driver-links"):
                    for label, driver_id in DRIVER_GROUPS:
                        link = button(
                            label,
                            partial(_open_driver, shell, driver_id),
                            "hp-driver-link",
                        )
                        link.mark(f"assumptions:{driver_id}")
                        link.props(f'aria-label="How {label.lower()} is modeled"')


def _stress_outcome(state: AppState, case: str, scenario: str) -> StressOutcome | None:
    """Return the stored outcome for one case and scenario, if the run has it."""
    return next(
        (item for item in state.stress if item.case == case and item.scenario == scenario),
        None,
    )


def render_stress_cases(shell: Shell, names: tuple[str, ...] | None = None) -> None:
    """Draw the named stress cases, with the action that runs them."""
    rows = [row for row in series_of(shell.state) if names is None or row.name in names]
    if not rows:
        return
    ui.html(CSS, sanitize=False, tag="style")
    section = box("hp-card hp-stress").mark("stress-cases")

    def draw() -> None:
        section.clear()
        with section:
            _stress_body(shell, rows)

    draw()
    shell.runner.on_stress_change(section, draw)


def _stress_body(shell: Shell, rows: Sequence[Series]) -> None:
    """Fill the stress-case section for the scenarios on screen."""
    state, runner = shell.state, shell.runner
    done = {item.case for item in state.stress}
    missing = tuple(case for case in runner.missing_stress() if case not in done)
    cases = [case for case, _label, _about in STRESS_CASES if case not in missing]
    text(STRESS_TOPIC, "hp-topic")
    text(STRESS_BADGE, "hp-stress-badge", "span")
    text("Named cases to test" if missing else STRESS_TITLE, tag="h3")
    text(stress_note(_end(rows)), "hp-muted")
    if missing:
        labels = [stress_label(case) for case in missing]
        listed = ", ".join(labels)
        text(
            f"Market data is missing for: {listed}. {stress_data_help(state.config_folder)}",
            "hp-stress-missing",
        ).mark("stress-missing")
    if not state.stress and not runner.stressing:
        text(f"Available: {', '.join(map(stress_label, cases))}.", "hp-muted")
        action = button("Run stress cases", runner.run_stress).mark("stress-run")
        if state.running:
            action.props("disabled")
        return
    with box("hp-stress-grid"):
        for case in cases:
            _stress_card(shell, case, rows)
    if any(item.error for item in state.stress) and not runner.stressing:
        retry = button("Try stress cases again", runner.run_stress).mark("stress-retry")
        if state.running:
            retry.props("disabled")


def _stress_card(shell: Shell, case: str, rows: Sequence[Series]) -> None:
    """Draw one named stress case for the scenarios on screen."""
    outcomes = [_stress_outcome(shell.state, case, row.name) for row in rows]
    error = next((item.error for item in outcomes if item is not None and item.error), None)
    classes = "hp-stress-card hp-stress-error" if error else "hp-stress-card"
    with box(classes).mark(f"stress:{case}"):
        text(stress_label(case), tag="h3")
        text(stress_about(case), "hp-muted")
        with box("hp-case-rows"):
            for row, outcome in zip(rows, outcomes, strict=True):
                with box("hp-case-row"):
                    with box(tag="span"):
                        dot(row.color)
                        text(row.name, tag="span")
                    if outcome is None:
                        pending = STRESS_PENDING if shell.runner.stressing else "Not run yet."
                        text(pending, tag="span")
                    elif outcome.end_wealth_p50 is None:
                        text("Did not finish", tag="span")
                    else:
                        text(stress_money(outcome.end_wealth_p50), tag="span")
        if error:
            text(error)
            text(STRESS_FAILED, "hp-muted")


def render_wealth(shell: Shell) -> None:
    """Draw the wealth range chart and the assumptions beside it."""
    rows = series_of(shell.state)
    ui.html(CSS, sanitize=False, tag="style")
    title = wealth_title(rows, compare.reference(shell.state).name)
    caption = (
        "The bar runs from the pessimistic to the optimistic outcome, the dark line is typical, "
        "and 8 in 10 simulated futures fall inside the bar."
    )
    with box("hp-trust"):
        with _card(f"Wealth in {_end(rows)}", title, caption, "chart:wealth"):
            _image(partial(wealth_chart, rows), title, rows, "wealth", full=True)
        render_assumptions(shell)


def _has_unpaid(rows: Sequence[Series]) -> bool:
    """Whether any future in these scenarios has an unpaid balance."""
    return any(
        "unpaid_ever_pct" in row.outputs and row.outputs["unpaid_ever_pct"].value for row in rows
    )


def _split(rows: Sequence[Series], reference: str) -> None:
    title = split_title(rows, reference)
    caption = "Typical accessible savings beside typical pension after tax."
    if _has_unpaid(rows):
        caption += " The unpaid balance is left out here. The Side by side table shows it."
    with _card("Where the wealth sits", title, caption, "chart:split"):
        _image(partial(split_chart, rows), title, rows, "split")
        _legend([("Accessible savings (solid)", ""), ("Pension after tax (hatched)", "hp-hatched")])


def _house(
    state: AppState,
    rows: Sequence[Series],
    reference: str,
    on_target: Callable[[], None] | None = None,
) -> None:
    topic = "Affording the next home"
    housed = [row for row in rows if row.budgets]
    if not housed:
        _empty_result(
            topic,
            "No next-home budget to show",
            "chart:house",
            rows,
            _late_budgets(rows),
            "Add a New home event to a scenario to see this.",
            lambda row: row.has_new_home,
            "No New home event in",
        )
        return
    target = target_range(state, housed)
    card = box("hp-card").mark("chart:house")
    with card:
        text(topic, "hp-topic")
        title = text("", tag="h3").style("overflow-wrap: anywhere")
        note = housing_note(output for row in housed for output in row.outputs.values())
        sentence = (
            "Typical next-home budget at each date against the price, on the same price basis."
            if note != START_MONTH_NOTE
            else (
                "Each budget is in the money of the month that checks it. "
                "The price is in the money of the start month."
            )
        )
        text(sentence, "hp-muted")
        chart = box()
        with box("hp-legend"):
            for row in housed:
                with box(tag="span"):
                    dot(row.color)
                    text(row.name, tag="span")
            if any(row.prices for row in housed):
                with box(tag="span"):
                    box("hp-swatch hp-price", "i")
                    text("Dashed lines: new home price", tag="span")
        band = box()
        with box("hp-target-row"):
            low = ui.number("Target from (£)", value=target[0], format="%.0f", step=10_000)
            high = ui.number("Target to (£)", value=target[1], format="%.0f", step=10_000)
            low.props("outlined dense").mark("target-low")
            high.props("outlined dense").mark("target-high")
            button("Update range", lambda: update()).mark("target-apply")
        error = text("", "hp-target-error").props("role=alert")
        text(note, "hp-muted")
        chance = next(
            (
                row.outputs["could_not_buy_pct"]
                for row in housed
                if row.name == reference and row.outputs["could_not_buy_pct"].value is not None
            ),
            None,
        )
        if chance is not None:
            text(
                f"{reference}: {float(chance.value or 0):.2f}% of simulated futures "
                "could not buy the new home.",
                "hp-muted",
            ).mark("could-not-buy")
        _missing(rows, lambda row: row.has_new_home, "No New home event in", _late_budgets(rows))

    def draw(current: tuple[float, float]) -> None:
        chosen = stored_target(state)
        heading = _housed_title(
            housed,
            rows,
            reference,
            lambda name: house_title(housed, name, chosen),
            lambda row: row.has_new_home,
            f"{reference} has no New home event.",
        )
        title.set_text(heading)
        chart.clear()
        band.clear()
        with chart:
            _image(partial(house_chart, housed, current), heading, housed, "house", current)
        with band:
            kind = "Target range" if chosen else "Example target range"
            _legend([(f"{kind} £{current[0]:,.0f} to £{current[1]:,.0f}", "hp-target")])

    def update() -> None:
        problem = target_problem(low.value, high.value)
        error.set_text(problem or "")
        if problem is None and low.value is not None and high.value is not None:
            current = (float(low.value), float(high.value))
            state.display_settings[TARGET_KEY] = list(current)
            draw(current)
            if on_target is not None:
                on_target()

    for field in (low, high):
        field.on("keydown.enter", update)
    draw(target)


def _remortgage(rows: Sequence[Series], reference: str) -> None:
    topic = "First remortgage"
    housed = [row for row in rows if row.has_remortgage]
    if not housed:
        late = _late_remortgages(rows)
        _empty_result(
            topic,
            "No remortgage results to show",
            "chart:remortgage",
            rows,
            late,
            "Turn remortgaging on for the current home to see this.",
            lambda row: row.remortgages,
            "The current home does not remortgage in",
        )
        return
    title = _housed_title(
        housed,
        rows,
        reference,
        partial(remortgage_title, housed),
        lambda row: row.remortgages,
        f"The current home in {reference} does not remortgage.",
    )
    threshold = percent(housed[0].outputs["ltv_within_threshold_pct"].threshold or 0.0)
    caption = (
        "Chance that the mortgage is within that share of the home's value, with the typical "
        "payment afterwards in future pounds."
    )

    def payment(row: Series) -> str:
        return f" · typical payment £{row.value('remortgage_payment_p50'):,.0f} a month"

    label = f"Share of simulated futures with loan-to-value at or below {threshold} (%)"
    with _card(topic, title, caption, "chart:remortgage"):
        draw = partial(rate_chart, housed, "ltv_within_threshold_pct", label, extra=payment)
        _image(draw, title, housed, "ltv")
        _missing(
            rows,
            lambda row: row.remortgages,
            "The current home does not remortgage in",
            _late_remortgages(rows),
        )


def _stress(rows: Sequence[Series], reference: str) -> None:
    title = stress_title(rows, reference)
    levels = {row.outputs["low_cash_pct"].threshold or 0.0 for row in rows}
    level = f"£{levels.pop():,.0f}" if len(levels) == 1 else "its warning level"
    caption = f"Share of simulated futures in which cash drops below {level} at any point."
    with _card("Running low on cash", title, caption, "chart:stress"):
        draw = partial(rate_chart, rows, "low_cash_pct", "Share of simulated futures (%)")
        _image(draw, title, rows, "stress")


def _shows_remortgage(state: AppState, rows: Sequence[Series]) -> bool:
    """Return whether the remortgage chart applies to these results."""
    if any(row.remortgages for row in rows):
        return True
    config = state.ran_with or state.config
    return config is None or config.household.household.mortgage is not None


def _same(rows: Sequence[Series], keys: Sequence[str]) -> bool:
    """Whether several scenarios share the same values for every key."""
    seen = {
        tuple((r.outputs[k].value, r.outputs[k].check_month, r.outputs[k].threshold) for k in keys)
        for r in rows
    }
    return len(rows) > 1 and len(seen) == 1


def _shared(note: str) -> str:
    return f"Same in every scenario: {note}"


def _house_note(row: Series, target: tuple[float, float] | None) -> str:
    """Summarize the next-home figures that every scenario shares."""
    last = max(row.budgets, key=lambda o: o.check_month or 0)
    budget = float(last.value or 0)
    note = f"{short_money(budget)} budget in {last.check_date}"
    price = _price_at(row, last)
    if price is not None:
        asked = float(price.value or 0)
        verdict = "typically affordable" if budget >= asked else "typically out of reach"
        note += f" against a {short_money(asked)} price, {verdict}"
    if target is not None:
        hit = _reached(row, target[0])
        goal = short_money(target[0])
        note += (
            f". Reaches your {goal} target by {hit.check_date}"
            if hit
            else (f". Does not reach your {goal} target")
        )
    chance = row.outputs["could_not_buy_pct"].value
    if chance is not None:
        note += f". {percent(float(chance))} could not buy"
    return note


def _remortgage_note(row: Series) -> str:
    level = percent(row.outputs["ltv_within_threshold_pct"].threshold or 0.0)
    chance = percent(row.value("ltv_within_threshold_pct"))
    payment = row.value("remortgage_payment_p50")
    return (
        f"{chance} chance of loan-to-value at or below {level}, typical payment "
        f"£{payment:,.0f} a month afterwards (in future pounds)"
    )


def render_late_housing(shell: Shell, name: str | None = None) -> None:
    """Name the housing checks after the run ends whose charts are hidden.

    With a `name`, list every late check of that scenario.
    """
    rows = series_of(shell.state)
    if name is not None:
        rows = [row for row in rows if row.name == name]
    notes = []
    if name is not None or not any(row.budgets for row in rows):
        notes.append(_late_budgets(rows))
    if name is not None or not any(row.has_remortgage for row in rows):
        notes.append(_late_remortgages(rows))
    late = " ".join(note for note in notes if note)
    if late:
        text(late, "hp-no-housing").mark("late-housing")


def render_others(shell: Shell) -> None:
    """Draw the savings, next-home, remortgage, and low-cash charts.

    Charts with the same figures in every scenario are folded, and charts for checks that all
    fall after the run ends are left out.
    """
    state = shell.state
    rows = series_of(state)
    reference = compare.reference(state).name
    first = rows[0]
    grid = box("hp-charts")
    with grid:
        folded = box("hp-folded-charts")

        def show(
            key: str, topic: str, keys: Sequence[str], note: str, draw: Callable[[], None]
        ) -> ui.label | None:
            if not _same(rows, keys):
                draw()
                return None
            with folded:
                section = fold.fold(state, f"chart-{key}", topic, _shared(note), card=True)
            with section.body:
                draw()
            return section.note

        show(
            "split",
            "Where the wealth sits",
            ("end_liquid", "end_pension"),
            f"{short_money(first.value('end_liquid'))} savings, "
            f"{short_money(first.value('end_pension'))} pension after tax",
            partial(_split, rows, reference),
        )
        if any(row.budgets for row in rows):
            header: ui.label | None = None

            def retarget() -> None:
                if header is not None:
                    header.set_text(_shared(_house_note(first, stored_target(state))))

            keys = [k for k in first.outputs if is_budget(k) or is_price(k)]
            header = show(
                "house",
                "Affording the next home",
                [*keys, "could_not_buy_pct"],
                _house_note(first, stored_target(state)) if first.budgets else "",
                partial(_house, state, rows, reference, retarget),
            )
        elif not any(row.has_new_home for row in rows):
            _house(state, rows, reference)
        if any(row.has_remortgage for row in rows):
            show(
                "remortgage",
                "First remortgage",
                ("ltv_within_threshold_pct", "remortgage_payment_p50"),
                _remortgage_note(first) if first.has_remortgage else "",
                partial(_remortgage, rows, reference),
            )
        elif _shows_remortgage(state, rows) and not any(row.remortgages for row in rows):
            _remortgage(rows, reference)
        level = first.outputs["low_cash_pct"].threshold or 0.0
        show(
            "low-cash",
            "Running low on cash",
            ("low_cash_pct",),
            f"{percent(first.value('low_cash_pct'))} chance cash drops below £{level:,.0f} "
            "at any point",
            partial(_stress, rows, reference),
        )
    folded.move(grid, target_index=-1)
    render_late_housing(shell)
