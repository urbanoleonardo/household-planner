"""Comparison charts for the results column."""

from __future__ import annotations

import base64
import io
import math
import statistics
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

import matplotlib
import seaborn as sns
from matplotlib.axes import Axes
from matplotlib.axis import Axis
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter, MaxNLocator
from nicegui import ui

from app.adapter import ScenarioResult
from app.outputs import BASIS_HEADINGS, Basis, Output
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
_STYLE = {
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
.hp-charts {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(min(340px, 100%), 1fr)); gap: 12px;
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
.hp-swatch.hp-hatched {
  background: repeating-linear-gradient(45deg, #8b97a6 0 2px, #fff 2px 4px);
  border: 1px solid #8b97a6;
}
.hp-swatch.hp-target { background: #e3e5e8; border: 1px solid #c9cfd7; }
.hp-target-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.hp-target-row .q-field { flex: 1 1 120px; min-width: 0; }
.hp-target-row .q-field__control, .hp-target-row .q-field__native { min-height: 40px; }
.hp-target-error { color: var(--err); font-size: 13px; }
.hp-target-error:empty { display: none; }
.hp-no-housing {
  background: var(--soft); border-radius: 8px; padding: 8px 10px; font-size: 13px;
  color: var(--muted); overflow-wrap: anywhere;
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
        """The house budgets in check order, empty without housing."""
        return [o for o in self.outputs.values() if o.basis is Basis.MIXED and o.value is not None]


def series_of(state: AppState) -> list[Series]:
    """Return each result with its scenario color."""
    return [_series(run, state.color(run.name)) for run in state.results]


def _series(run: ScenarioResult, color: str) -> Series:
    return Series(run.name, color, {output.key: output for output in run.outputs})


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


def wealth_title(rows: Sequence[Series]) -> str:
    """Return the lead of the best median wealth over the next-best scenario."""
    ranked = sorted(rows, key=lambda row: row.value("y10_p50"), reverse=True)
    best = ranked[0]
    if len(ranked) == 1:
        return f"{best.name} reaches {short_money(best.value('y10_p50'))} at the median"
    runner_up = ranked[1]
    lead = best.value("y10_p50") - runner_up.value("y10_p50")
    if lead == 0:
        return f"{best.name} and {runner_up.name} tie at the median"
    return f"{best.name} leads {runner_up.name} by {short_money(lead)} at the median"


def _pension_share(row: Series) -> float:
    pension, liquid = max(row.value("y10_pen"), 0.0), max(row.value("y10_liq"), 0.0)
    total = pension + liquid
    return pension / total * 100.0 if total else 0.0


def split_title(rows: Sequence[Series]) -> str:
    """Return the scenario with the largest pension share."""
    top = max(rows, key=_pension_share)
    return f"{top.name} has the largest share in pension ({percent(_pension_share(top))})"


def house_title(rows: Sequence[Series], target: tuple[float, float]) -> str:
    """Return how many scenarios reach the target range at their first check."""
    reached = sum(float(row.budgets[0].value or 0) >= target[0] for row in rows)
    noun = "scenario reaches" if len(rows) == 1 else "scenarios reach"
    return f"{reached} of {len(rows)} {noun} the target house budget at the first check"


def remortgage_title(rows: Sequence[Series]) -> str:
    """Return the lowest chance of meeting the LTV threshold."""
    threshold = rows[0].outputs["p_under_85"].threshold or 0.0
    lowest = min(row.value("p_under_85") for row in rows)
    return f"LTV is at or below {percent(threshold)} at remortgage in at least {percent(lowest)} of paths"


def stress_title(rows: Sequence[Series]) -> str:
    """Return the highest chance of cash stress."""
    top = max(rows, key=lambda row: row.value("crunch_pct"))
    peak = top.value("crunch_pct")
    if peak == 0:
        return "No scenario shows cash stress"
    return f"Cash stress peaks at {percent(peak)} of paths in {top.name}"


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


def target_range(state: AppState, rows: Sequence[Series]) -> tuple[float, float]:
    """Return the stored target range, or a default drawn from the results."""
    stored = state.display_settings.get(TARGET_KEY)
    if isinstance(stored, list | tuple) and len(stored) == 2:
        low, high = stored
        if all(isinstance(v, int | float) for v in stored) and target_problem(low, high) is None:
            return float(low), float(high)
    return default_target(rows)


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


def _rows_height(rows: Sequence[Series], width: float) -> float:
    return 0.7 + (0.85 if _narrow(width) else 0.58) * len(rows)


def _rows_figure(rows: Sequence[Series], width: float) -> tuple[Figure, Axes]:
    """Return a figure with one row per scenario and room for labels above each bar."""
    figure, axes = _figure(width, _rows_height(rows, width))
    _fit_rows(axes, rows, width)
    return figure, axes


def _fit_rows(axes: Axes, rows: Sequence[Series], width: float) -> None:
    axes.set_yticks([])
    axes.set_ylabel("")
    axes.set_ylim(len(rows) - 0.7, -0.95 if _narrow(width) else -0.75)


def _row_label(axes: Axes, index: int, name: str, note: str, width: float) -> None:
    """Write a scenario's name and its key value above its bar."""
    narrow = _narrow(width)
    per_inch = 10.5
    room = int(width * per_inch) - (0 if narrow else len(note) + 3)
    room = max(8, room)
    shown = name if len(name) <= room else name[: room - 1].rstrip() + "…"
    transform = axes.get_yaxis_transform()
    style = {"transform": transform, "va": "bottom", "parse_math": False}
    if narrow:
        axes.text(0, index - 0.52, shown, fontweight="bold", **style)
        axes.text(0, index - 0.24, note, color=MUTED, **style)
    else:
        axes.text(0, index - 0.28, shown, fontweight="bold", **style)
        axes.text(1, index - 0.28, note, ha="right", **style)


def _ticks(width: float) -> int:
    return 3 if _narrow(width) else 5


def wealth_chart(rows: Sequence[Series], width: float) -> Figure:
    """Draw each scenario's wealth from the 10th to the 90th percentile."""
    figure, axes = _rows_figure(rows, width)
    for index, row in enumerate(rows):
        low, mid, high = row.value("y10_p10"), row.value("y10_p50"), row.value("y10_p90")
        axes.barh(index, high - low, left=low, height=0.36, color=row.color)
        axes.plot([mid, mid], [index - 0.24, index + 0.24], color=INK, linewidth=2)
        note = f"{short_money(mid)} ({short_money(low)}–{short_money(high)})"
        _row_label(axes, index, row.name, note, width)
    axes.margins(x=0.03)
    _money_axis(axes.xaxis, _ticks(width))
    axes.set_xlabel("Wealth at the end (£, today's money)")
    return figure


def split_chart(rows: Sequence[Series], width: float) -> Figure:
    """Draw liquid savings and pension as one stacked bar per scenario."""
    figure, axes = _rows_figure(rows, width)
    for index, row in enumerate(rows):
        liquid, pension = row.value("y10_liq"), row.value("y10_pen")
        axes.barh(index, liquid, height=0.36, color=row.color, label="Liquid savings")
        axes.barh(
            index,
            pension,
            left=max(liquid, 0.0),
            height=0.36,
            color=row.color,
            hatch=HATCH,
            edgecolor=row.color,
            linewidth=1,
            label="Pension",
        )
        note = f"{short_money(liquid)} + {short_money(pension)}"
        _row_label(axes, index, row.name, note, width)
    axes.margins(x=0.03)
    _money_axis(axes.xaxis, _ticks(width))
    axes.set_xlabel("Median balance (£, today's money)")
    return figure


def rate_chart(
    rows: Sequence[Series],
    key: str,
    label: str,
    width: float,
    extra: Callable[[Series], str] = lambda _: "",
) -> Figure:
    """Draw one rate per scenario."""
    figure, axes = _figure(width, _rows_height(rows, width))
    names = [row.name for row in rows]
    values = [row.value(key) for row in rows]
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
    _fit_rows(axes, rows, width)
    top = min(100.0, max(1.0, max(values) * 1.1))
    axes.set_xlim(0, top)
    axes.xaxis.set_major_locator(MaxNLocator(2 if _narrow(width) else 3))
    axes.xaxis.set_major_formatter(FuncFormatter(lambda value, _: percent(value)))
    axes.set_xlabel(label)
    for index, row in enumerate(rows):
        _row_label(axes, index, row.name, percent(values[index]) + extra(row), width)
    return figure


def _label_months(axes: Axes, dates: dict[int, str]) -> None:
    """Label the check months whose dates fit side by side, keeping the first and last."""
    months = sorted(dates)
    axes.set_xticks(months, [dates[m] for m in months])
    if len(months) < 3:
        return
    figure = axes.figure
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
    axes.margins(x=0.12, y=0.1)
    axes.grid(axis="y", color=LINE, linewidth=0.6)
    axes.set_axisbelow(True)
    _money_axis(axes.yaxis, 4)
    axes.set_xlabel("Check date (month and year)")
    axes.set_ylabel("House budget (£, mixed basis)")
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
            image.props["src"] = _cached((title, data, *extra), draw, size)
            image.props["alt"] = title


def _card(title: str, caption: str, marker: str) -> ui.element:
    card = box("hp-card").mark(marker)
    with card:
        text(title, tag="h3").style("overflow-wrap: anywhere")
        text(caption, "hp-muted")
    return card


def _legend(items: Sequence[tuple[str, str]]) -> None:
    with box("hp-legend"):
        for label, classes in items:
            with box(tag="span"):
                box(f"hp-swatch {classes}", "i")
                text(label, tag="span")


def _missing_housing(rows: Sequence[Series]) -> None:
    missing = [row.name for row in rows if not row.budgets]
    if missing:
        text(
            f"No housing event in {', '.join(missing)}. Add a housing event to see these results.",
            "hp-no-housing",
        )


def _empty_housing(title: str, marker: str) -> None:
    _card(title, "Add a housing event to a scenario to see this.", marker)


def render_wealth(shell: Shell) -> None:
    """Draw the wealth range chart."""
    rows = series_of(shell.state)
    ui.html(CSS, sanitize=False, tag="style")
    title = wealth_title(rows)
    caption = (
        "Each bar spans the 10th to the 90th percentile, and the dark line marks the median. "
        "Labels give the median and that range."
    )
    with _card(title, caption, "chart:wealth"):
        _image(partial(wealth_chart, rows), title, rows, "wealth", full=True)


def _split(rows: Sequence[Series]) -> None:
    title = split_title(rows)
    caption = (
        "Liquid savings plus pension. These are separate medians, so they need not add up to "
        "median wealth. The share is pension as a part of the two together."
    )
    with _card(title, caption, "chart:split"):
        _image(partial(split_chart, rows), title, rows, "split")
        _legend([("Liquid savings (solid)", ""), ("Pension (hatched)", "hp-hatched")])


def _house(state: AppState, rows: Sequence[Series]) -> None:
    housed = [row for row in rows if row.budgets]
    if not housed:
        _empty_housing("No house budget to show", "chart:house")
        return
    target = target_range(state, housed)
    caption = (
        f"{BASIS_HEADINGS[Basis.MIXED]}. Set your own target range below. It is a display "
        "setting and does not change the simulation."
    )
    card = box("hp-card").mark("chart:house")
    with card:
        title = text("", tag="h3")
        text(caption, "hp-muted")
        chart = box()
        with box("hp-legend"):
            for row in housed:
                with box(tag="span"):
                    dot(row.color)
                    text(row.name, tag="span")
        band = box()
        with box("hp-target-row"):
            low = ui.number("Target from (£)", value=target[0], format="%.0f", step=10_000)
            high = ui.number("Target to (£)", value=target[1], format="%.0f", step=10_000)
            low.props("outlined dense").mark("target-low")
            high.props("outlined dense").mark("target-high")
            button("Update range", lambda: update()).mark("target-apply")
        error = text("", "hp-target-error").props("role=alert")
        _missing_housing(rows)

    def draw(current: tuple[float, float]) -> None:
        heading = house_title(housed, current)
        title.set_text(heading)
        chart.clear()
        band.clear()
        with chart:
            _image(partial(house_chart, housed, current), heading, housed, "house", current)
        with band:
            label = f"Target range £{current[0]:,.0f} to £{current[1]:,.0f}"
            _legend([(label, "hp-target")])

    def update() -> None:
        problem = target_problem(low.value, high.value)
        error.set_text(problem or "")
        if problem is None and low.value is not None and high.value is not None:
            current = (float(low.value), float(high.value))
            state.display_settings[TARGET_KEY] = list(current)
            draw(current)

    for field in (low, high):
        field.on("keydown.enter", update)
    draw(target)


def _remortgage(rows: Sequence[Series]) -> None:
    housed = [row for row in rows if row.budgets]
    if not housed:
        _empty_housing("No remortgage results to show", "chart:remortgage")
        return
    title = remortgage_title(housed)
    threshold = percent(housed[0].outputs["p_under_85"].threshold or 0.0)
    caption = (
        "Share of paths at the first remortgage, followed by the median nominal monthly "
        "mortgage payment afterwards."
    )

    def payment(row: Series) -> str:
        return f" · £{row.value('pmt_p50'):,.0f}/mo"

    with _card(title, caption, "chart:remortgage"):
        label = f"Paths with LTV at or below {threshold} (%)"
        _image(
            partial(rate_chart, housed, "p_under_85", label, extra=payment),
            title,
            housed,
            "ltv",
        )
        _missing_housing(rows)


def _stress(rows: Sequence[Series]) -> None:
    title = stress_title(rows)
    caption = "Share of paths where cash ever falls below the cash-stress threshold."
    with _card(title, caption, "chart:stress"):
        draw = partial(rate_chart, rows, "crunch_pct", "Paths with cash stress (%)")
        _image(draw, title, rows, "stress")


def render_others(shell: Shell) -> None:
    """Draw the savings, house budget, remortgage, and cash stress charts."""
    state = shell.state
    rows = series_of(state)
    with box("hp-charts"):
        _split(rows)
        _house(state, rows)
        _remortgage(rows)
        _stress(rows)
