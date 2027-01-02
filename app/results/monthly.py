"""The Month by month view of one metric across the simulation period."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

import seaborn as sns
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter, MaxNLocator
from nicegui import ui
from nicegui.events import GenericEventArguments

from app.adapter import ScenarioResult
from app.outputs import month_label
from app.results import charts, compare, fold
from app.style import box, dot, text
from household_planner.calendar import Calendar, SimulationPeriod
from household_planner.result import (
    MEMBER_PENSION_PREFIX,
    MonthlyMetric,
    MonthlyRange,
    MonthlyShare,
    OutputBasis,
)

if TYPE_CHECKING:
    from app.layout import Shell
    from app.state import AppState

DEFAULT_METRIC = "total_wealth"
GROUPS = ("Wealth", "Each month", "Home", "Risks")
REFERENCE_RANGE, EVERY_RANGE, NO_RANGE = "reference", "every", "none"
WITH_SAMPLES = "samples"
_ONLY = "only:"

BASIS_LABELS: Mapping[OutputBasis, str] = MappingProxyType(
    {
        OutputBasis.TODAYS_MONEY: "today's money",
        OutputBasis.NOMINAL: "in future pounds",
        OutputBasis.PERCENTAGE: "percentage",
        OutputBasis.SHARE_OF_FUTURES: "share of simulated futures",
    }
)
"""How each basis of a monthly metric is described."""

MEDIAN_NOTE = (
    "Each month's typical value is that month's own median, so the line is not one simulated "
    "future."
)

CSS = """
.hp-monthly { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.hp-monthly > .hp-muted { overflow-wrap: anywhere; }
.hp-monthly-controls { display: flex; flex-wrap: wrap; gap: 10px 16px; align-items: end; }
.hp-monthly-controls > * { flex: 0 1 280px; min-width: 0; }
.hp-monthly-field {
  display: flex; flex-direction: column; gap: 4px; min-width: 0; font-size: 13px; font-weight: 600;
}
.hp select.hp-monthly-select {
  width: 100%; min-width: 0; min-height: 40px; padding: 6px 10px; border: 1px solid #c4c9d0;
  border-radius: 8px; background: var(--surface); color: var(--ink); font: inherit;
  font-size: 15px; font-weight: 400; cursor: pointer; text-overflow: ellipsis;
}
.hp select.hp-monthly-select:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.hp-swatch.hp-line { height: 3px; width: 16px; }
.hp-swatch.hp-band { width: 16px; height: 10px; opacity: .35; }
.hp-swatch.hp-mark { width: 0; height: 12px; background: none; border-left: 2px dashed var(--ink); }
.hp-monthly-chart { position: relative; }
.hp-plot-frame { position: absolute; inset: 0; pointer-events: none; }
.hp-plot-medium { max-width: 640px; }
.hp-plot { position: absolute; }
.hp-plot-wide, .hp-plot-narrow { display: none; }
@container (min-width: 760px) {
  .hp-plot-medium { display: none; }
  .hp-plot-wide { display: block; }
}
@container (max-width: 400px) {
  .hp-plot-medium { display: none; }
  .hp-plot-narrow { display: block; }
}
.hp-chosen-mark {
  position: absolute; top: 0; bottom: 0; width: 0; border-left: 1.5px dashed var(--ink);
  transform: translateX(-50%);
}
.hp-monthly.hp-unmarked .hp-chosen-mark, .hp-monthly.hp-unmarked .hp-mark-key { display: none; }
.hp-chosen-mark i {
  position: absolute; left: -0.75px; width: 8px; height: 8px; border-radius: 50%;
  border: 1px solid var(--ink); transform: translate(-50%, -50%);
}
@media (max-width: 860px) {
  .hp-monthly-controls > * { flex: 1 1 100%; }
  .hp select.hp-monthly-select { font-size: 16px; }
}
"""


@dataclass(frozen=True)
class Metric:
    """How one monthly metric is labeled and read.

    Attributes:
        key: The metric's name in `SimulationResult.monthly`.
        group: The picker group it is listed under.
        label: Plain label for display.
        about: What the metric measures.
        basis: What its values measure.
        single: Whether each month has one share and no range.
        flow: Whether it is an amount during each month.
        cost: Whether lower is better and the range ends are Lower and Higher.
        neutral: Whether differences from the reference are neither better nor worse.
        subject: How a title names the metric, or empty for the usual wording.
    """

    key: str
    group: str
    label: str
    about: str
    basis: OutputBasis = OutputBasis.TODAYS_MONEY
    single: bool = False
    flow: bool = False
    cost: bool = False
    neutral: bool = False
    subject: str = ""

    @property
    def is_rate(self) -> bool:
        """Whether values are percentages."""
        return self.basis in (OutputBasis.PERCENTAGE, OutputBasis.SHARE_OF_FUTURES)

    @property
    def basis_label(self) -> str:
        """The basis in plain words."""
        return BASIS_LABELS[self.basis]

    @property
    def ends(self) -> tuple[str, str]:
        """Labels of the 10th and 90th percentiles."""
        low, high = ("Lower", "Higher") if self.cost else ("Pessimistic", "Optimistic")
        return f"{low} (10th percentile)", f"{high} (90th percentile)"


_SPENDING = (
    "Everything paid out during each month, including the mortgage and leaving out transfers "
    "into savings."
)
_LOW_CASH = "Share of simulated futures in which cash has dropped below {cash} by that month."
_W, _F, _H, _R = GROUPS
_ROWS: tuple[tuple[str, str, str, str], ...] = (
    (
        "total_wealth",
        _W,
        "Total wealth",
        (
            "Accessible savings, pension after tax, and home equity, minus any unpaid balance, at "
            "each month's end."
        ),
    ),
    (
        "accessible_savings",
        _W,
        "Accessible savings",
        "Cash and savings you can draw on at each month's end.",
    ),
    ("emergency_cash", _W, "Emergency cash", "The cash balance at the end of each month."),
    (
        "pension",
        _W,
        "Pension after tax",
        "Everyone's pensions at the end of each month, after tax for later withdrawals.",
    ),
    (
        "home_equity",
        _W,
        "Home equity",
        "The home's value minus the mortgage still owed, in today's money.",
    ),
    (
        "unpaid",
        _W,
        "Unpaid balance",
        (
            "Spending that savings could not cover and that is still unpaid at each month's end. "
            "It is taken off total wealth."
        ),
    ),
    ("child_savings", _W, "Child savings", "Children's savings accounts at each month's end."),
    ("take_home_income", _F, "Take-home income", "Income received during each month."),
    ("spending", _F, "Spending", _SPENDING),
    ("left_over", _F, "Left over", "Take-home income minus spending during each month."),
    (
        "pension_contributions",
        _F,
        "Pension contributions",
        "Contributions into all pensions during each month, before later tax.",
    ),
    ("mortgage_balance", _H, "Mortgage balance", "The outstanding loan at each month's end."),
    (
        "mortgage_payment",
        _H,
        "Monthly mortgage payment",
        "The mortgage payment charged during each month.",
    ),
    ("home_value", _H, "Home value", "The simulated value of the home at each month's end."),
    ("loan_to_value", _H, "Loan-to-value", "The mortgage balance as a share of the home's value."),
    ("low_cash_share", _R, "Chance cash has run low", _LOW_CASH),
)
_FLOWS = frozenset({key for key, group, *_ in _ROWS if group == _F} | {"mortgage_payment"})
_COSTS = frozenset({"unpaid", "spending", "mortgage_balance", "mortgage_payment", "loan_to_value"})
_NEUTRAL = frozenset({"spending", "home_value"})
_SUBJECTS = {"left_over": "Typical amount left over"}
_KNOWN = tuple(
    Metric(
        key,
        group,
        label,
        about,
        flow=key in _FLOWS,
        cost=key in _COSTS,
        neutral=key in _NEUTRAL,
        subject=_SUBJECTS.get(key, ""),
    )
    for key, group, label, about in _ROWS
)
METRICS: Mapping[str, Metric] = MappingProxyType({metric.key: metric for metric in _KNOWN})
"""The known monthly metrics by engine name, in picker order."""


def _plain(name: str) -> str:
    return name.replace("_", " ").strip().capitalize()


def _member_id(key: str) -> str | None:
    """Return the member id of a monthly pension metric, or `None` for any other key."""
    if not key.startswith(MEMBER_PENSION_PREFIX):
        return None
    member = key.removeprefix(MEMBER_PENSION_PREFIX)
    return member or None


def _member_names(state: AppState) -> dict[str, str]:
    """Return each member's display name from the config that produced the results."""
    config = state.ran_with or state.config
    if config is None:
        return {}
    return {member.id: member.name for member in config.household.household.members}


def _member_order(results: Sequence[ScenarioResult], names: Mapping[str, str]) -> list[str]:
    """Return member ids in household order, then any further ids the results hold."""
    order = list(names)
    for run in results:
        for member in run.result.members:
            if member.member not in order:
                order.append(member.member)
        for key in run.result.monthly or {}:
            member = _member_id(key)
            if member is not None and member not in order:
                order.append(member)
    return order


def describe(key: str, values: MonthlyMetric, names: Mapping[str, str] | None = None) -> Metric:
    """Return the labels of a returned metric with the basis the engine gave it."""
    known = METRICS.get(key)
    member = _member_id(key)
    if known is None and member is not None:
        shown = (names or {}).get(member, member)
        label = f"{shown}: pension after tax"
        known = Metric(
            key,
            _W,
            label,
            f"{shown}'s pension at the end of each month, after tax for later withdrawals.",
            subject=f"Typical {label}",
        )
    elif known is None:
        label = _plain(key)
        known = Metric(key, _plain(values.group), label, f"{label} in each month.")
    single = isinstance(values, MonthlyShare)
    basis = OutputBasis.SHARE_OF_FUTURES if single else OutputBasis(values.basis)
    return replace(known, basis=basis, single=single)


def metrics_of(
    results: Sequence[ScenarioResult], names: Mapping[str, str] | None = None
) -> list[Metric]:
    """Return every monthly metric the results hold, in group and picker order."""
    shown = names or {}
    found: dict[str, MonthlyMetric] = {}
    for run in results:
        for key, values in (run.result.monthly or {}).items():
            if key in METRICS or _member_id(key) is not None:
                found.setdefault(key, values)
    order = list(METRICS)
    members = _member_order(results, shown)
    pension_at = order.index("pension")

    def rank(metric: Metric) -> tuple[int, int, int]:
        group = GROUPS.index(metric.group) if metric.group in GROUPS else len(GROUPS)
        if metric.key in METRICS:
            return group, order.index(metric.key), 0
        member = _member_id(metric.key)
        if member is not None:
            place = members.index(member) if member in members else len(members)
            return group, pension_at, place + 1
        return group, len(order), 0

    return sorted((describe(key, values, shown) for key, values in found.items()), key=rank)


@dataclass(frozen=True)
class Line:
    """One scenario's values of the chosen metric."""

    name: str
    color: str
    values: MonthlyMetric

    @property
    def typical(self) -> tuple[float, ...]:
        """The median, or the single share, of each month."""
        return self.values.values if isinstance(self.values, MonthlyShare) else self.values.p50


@dataclass(frozen=True)
class View:
    """What the Month by month section shows.

    Attributes:
        metric: The chosen metric.
        lines: Each scenario's values of that metric.
        reference: Name of the reference scenario.
        period: The months the results were run with.
        shaded: Names of the scenarios whose range is shaded.
        samples: Sampled futures of the reference scenario's total wealth.
        complete: Whether every scenario has values of the metric.
    """

    metric: Metric
    lines: tuple[Line, ...]
    reference: str
    period: SimulationPeriod
    shaded: tuple[str, ...]
    samples: tuple[tuple[float, ...], ...] = ()
    complete: bool = True

    def month(self, offset: int) -> str:
        """Return the calendar month at an offset of the run, such as `Jan 2030`."""
        return month_label(Calendar(self.period.start).month_at(offset))


def range_options(names: Sequence[str], samples: bool = False) -> dict[str, str]:
    """Return the choices of which ranges to shade, and whether to add sampled futures."""
    if len(names) == 1:
        extra = {WITH_SAMPLES: f"{names[0]}, with sample futures"} if samples else {}
        return {REFERENCE_RANGE: names[0], **extra, NO_RANGE: "No range"}
    options = {REFERENCE_RANGE: "The reference"}
    if samples:
        options[WITH_SAMPLES] = "The reference, with sample futures"
    options[EVERY_RANGE] = "Every scenario"
    options |= {f"{_ONLY}{name}": f"{name} only" for name in names}
    return options | {NO_RANGE: "No range"}


def _shaded(choice: str, names: Sequence[str], reference: str) -> tuple[str, ...]:
    if choice == NO_RANGE:
        return ()
    if choice == EVERY_RANGE:
        return tuple(names)
    if choice.startswith(_ONLY) and choice.removeprefix(_ONLY) in names:
        return (choice.removeprefix(_ONLY),)
    return (reference,)


def build_view(
    state: AppState, metric: Metric, reference: str, shading: str = REFERENCE_RANGE
) -> View:
    """Gather each scenario's values of a metric.

    Raises:
        ValueError: If a metric does not cover every month of its run.
    """
    lines = []
    for run in state.results:
        values = (run.result.monthly or {}).get(metric.key)
        if values is None:
            continue
        line = Line(run.name, state.color(run.name), values)
        if len(line.typical) != run.period.months:
            raise ValueError(f"'{metric.key}' of '{run.name}' does not cover every month.")
        lines.append(line)
    names = [line.name for line in lines]
    base = reference if reference in names else names[0]
    shaded = () if metric.single else _shaded(shading, names, base)
    samples: tuple[tuple[float, ...], ...] = ()
    if shading == WITH_SAMPLES and metric.key == DEFAULT_METRIC:
        samples = next(run.wealth_paths for run in state.results if run.name == base)
    complete = len(lines) == len(state.results)
    return View(metric, tuple(lines), base, state.results[0].period, shaded, samples, complete)


def identical(view: View) -> bool:
    """Whether every scenario has the same values of the metric in every month."""
    return (
        view.complete
        and len(view.lines) > 1
        and all(line.values == view.lines[0].values for line in view.lines)
    )


def short_value(metric: Metric, value: float) -> str:
    """Format a value compactly for titles and axis ticks."""
    if metric.is_rate:
        return charts.percent(value)
    size = abs(value)
    if 1_000 <= size < 10_000:
        sign = "-" if value < 0 else ""
        return f"{sign}£{size / 1e3:.1f}".removesuffix(".0") + "k"
    return charts.short_money(value)


def _tick_label(metric: Metric, step: float, value: float) -> str:
    """Format an axis tick with enough precision to tell neighboring ticks apart."""
    if metric.is_rate:
        return charts.percent(value)
    sign, size = ("-" if value < 0 else ""), abs(value)
    for scale, suffix, digits in ((1e6, "m", 2), (1e3, "k", 1)):
        if size >= scale:
            while digits < 3 and round(step / scale, digits) != round(step / scale, 6):
                digits += 1
            body = f"{size / scale:.{digits}f}".rstrip("0").rstrip(".")
            return f"{sign}£{body}{suffix}"
    return f"{sign}£{size:,.0f}"


def _rounded(metric: Metric, value: float) -> float:
    return round(value, 2) if metric.is_rate else float(round(value))


def title(view: View) -> str:
    """Compare the reference with the other scenario highest in the last month."""
    metric = view.metric
    when = view.month(view.period.months - 1)
    subject = metric.subject or f"Typical {metric.label.lower()}"
    if metric.single:
        what = f"{metric.label} by {when}"
    else:
        what = f"{subject} in {when}"
    verb = "are" if metric.label.endswith(("savings", "contributions")) else "is"
    last = {line.name: _rounded(metric, line.typical[-1]) for line in view.lines}
    base, mine = view.reference, last[view.reference]
    others = [name for name in last if name != base]
    if not others:
        return f"{what} {verb} {short_value(metric, mine)} for {base}"
    other = max(others, key=lambda name: last[name])
    theirs = last[other]
    gap = _rounded(metric, mine - theirs)
    if gap == 0:
        if all(last[name] == mine for name in others):
            return f"{what} {verb} the same for every scenario"
        tied = [name for name in others if last[name] == mine]
        names = ", ".join([base, *tied[:-1]]) + f" and {tied[-1]}"
        return f"{what} {verb} the same for {names}, and lower for the rest"
    if metric.is_rate:
        return (
            f"{what} {verb} {charts.percent(mine)} for {base}, "
            f"against {charts.percent(theirs)} for {other}"
        )
    side = "higher" if gap > 0 else "lower"
    return f"{what} {verb} {short_value(metric, abs(gap))} {side} for {base} than for {other}"


def topic(metric: Metric) -> str:
    """Return the topic line naming the metric and its basis."""
    return f"{metric.label} month by month · {metric.basis_label}"


def axis_label(metric: Metric) -> str:
    """Return the value axis label with its unit, on two lines."""
    if metric.basis is OutputBasis.SHARE_OF_FUTURES:
        return "Share of simulated futures\n(%)"
    if metric.is_rate:
        return f"{metric.label}\n(%)"
    unit = "£ per month" if metric.flow else "£"
    return f"{metric.label}\n({unit}, {metric.basis_label})"


def _value_limits(view: View) -> tuple[float, float]:
    """Return the span of the value axis, widened when every value is the same."""
    metric = view.metric
    shown: list[float] = []
    for line in view.lines:
        values = line.values
        if isinstance(values, MonthlyRange) and line.name in view.shaded:
            shown += [min(values.p10), max(values.p90)]
        else:
            shown += [min(line.typical), max(line.typical)]
    for sample in view.samples:
        shown += [min(sample), max(sample)]
    low, high = min(shown), max(shown)
    if metric.is_rate:
        low = min(low, 0.0)
    if metric.single:
        high = max(high, 1.0)
    if low == high:
        if high == 0:
            high = 1.0 if metric.is_rate else 100.0
        else:
            pad = abs(high) * 0.1
            low, high = low - pad, high + pad
    pad = (high - low) * 0.06
    bottom = 0.0 if low == 0 else low - pad
    return bottom, high + pad


def _month_ticks(count: int, width: float) -> list[int]:
    """Return the first and last months and evenly stepped months between them."""
    wanted = min(count, 3 if width < 5 else 4 if width < 8 else 6)
    if wanted == 1:
        return [0]
    span = count - 1
    steps = (1, 2, 3, 6, 12, 24, 36, 60, 120, 180, 240)
    step = next((s for s in steps if span / s <= wanted - 1), steps[-1])
    middle = [m for m in range(step, span, step) if span - m >= step * 0.6]
    return [0, *middle, span]


def _draw_points(axes: Axes, view: View) -> None:
    """Draw a one-month run as one point per scenario, side by side."""
    count = len(view.lines)
    for index, line in enumerate(view.lines):
        x = index - (count - 1) / 2
        values = line.values
        if isinstance(values, MonthlyRange) and line.name in view.shaded:
            low, high = values.p10[0], values.p90[0]
            axes.bar(x, high - low, bottom=low, width=0.6, color=line.color, alpha=0.35)
        axes.plot(
            [x],
            [line.typical[0]],
            "o",
            color=line.color,
            markersize=8,
            markeredgecolor=charts.INK,
            markeredgewidth=0.6,
        )
    half = max(count, 4) / 2 + 0.5
    axes.set_xlim(-half, half)
    axes.set_xticks([0], [view.month(0)])


def _draw_lines(axes: Axes, view: View, width: float) -> None:
    """Draw each scenario's typical line over its shaded range."""
    months = range(view.period.months)
    alpha = 0.16 if len(view.shaded) > 1 else 0.3
    for line in view.lines:
        values = line.values
        if isinstance(values, MonthlyRange) and line.name in view.shaded:
            axes.fill_between(
                months, values.p10, values.p90, color=line.color, alpha=alpha, linewidth=0
            )
    base = next(line for line in view.lines if line.name == view.reference)
    for sample in view.samples:
        axes.plot(list(months), sample, color=base.color, linewidth=0.8, alpha=0.35)
    for line in sorted(view.lines, key=lambda line: line.name == view.reference):
        sns.lineplot(
            x=list(months),
            y=list(line.typical),
            color=line.color,
            linewidth=2.6 if line.name == view.reference else 1.9,
            estimator=None,
            legend=False,
            ax=axes,
        )
    axes.set_xlim(0, view.period.months - 1)
    ticks = _month_ticks(view.period.months, width)
    charts._label_months(axes, {m: view.month(m) for m in ticks})


def monthly_chart(view: View, width: float) -> Figure:
    """Draw one metric for every scenario from the first to the last month of the run."""
    narrow = width < 5
    figure, axes = charts._figure(width, 3.0 if narrow else 3.6)
    axes.grid(axis="y", color=charts.LINE, linewidth=0.6)
    axes.set_axisbelow(True)
    axes.set_ylim(*_value_limits(view))
    axes.yaxis.set_major_locator(MaxNLocator(4 if narrow else 5, integer=not view.metric.is_rate))
    ticks = axes.get_yticks()
    step = float(ticks[1] - ticks[0])
    axes.yaxis.set_major_formatter(
        FuncFormatter(lambda value, _: _tick_label(view.metric, step, value))
    )
    axes.set_ylabel(axis_label(view.metric))
    axes.set_xlabel("Calendar month")
    if view.period.months == 1:
        _draw_points(axes, view)
    else:
        _draw_lines(axes, view, width)
    return figure


@dataclass
class _Choice:
    metric: str = DEFAULT_METRIC
    shading: str = REFERENCE_RANGE


_CHOICES: WeakKeyDictionary[Shell, _Choice] = WeakKeyDictionary()


def _select(
    label: str, groups: Mapping[str, Mapping[str, str]], value: str, choose: Callable[[str], None]
) -> ui.element:
    """Create a labeled picker whose options may be grouped."""

    def changed(event: GenericEventArguments) -> None:
        picker.props["value"] = str(event.args)
        choose(str(event.args))

    field = box("hp-monthly-field", "label")
    with field:
        text(label, tag="span")
        picker = box("hp-monthly-select", "select")
        with picker:
            for group, options in groups.items():
                parent = box(tag="optgroup") if group else picker
                if group:
                    parent.props["label"] = group
                with parent:
                    for key, shown in options.items():
                        text(shown, tag="option").props["value"] = key
    picker.props["value"] = value
    picker.on("change", changed, js_handler="(e) => emit(e.target.value)")
    return picker


def _about(state: AppState, metric: Metric) -> str:
    levels = {
        o.threshold or 0.0 for run in state.results for o in run.outputs if o.key == "low_cash_pct"
    }
    cash = f"£{levels.pop():,.0f}" if len(levels) == 1 else "its warning level"
    return metric.about.replace("{cash}", cash)


def _legend(view: View) -> None:
    with box("hp-legend"):
        for line in view.lines:
            with box(tag="span"):
                dot(line.color)
                text(line.name, tag="span")
    metric = view.metric
    items = [("Share of simulated futures" if metric.single else "Typical (median)", "hp-line")]
    if view.shaded:
        low, high = metric.ends
        band = f"{low} to {high}"
        if len(view.lines) > 1 and len(view.shaded) == 1:
            band += f" for {view.shaded[0]}"
        items.append((band, "hp-band"))
    if view.samples:
        items.append((f"{len(view.samples)} simulated futures for {view.reference}", "hp-sample"))
    charts._legend(items)
    if view.period.months > 1:
        with box("hp-legend hp-mark-key"), box(tag="span"):
            box("hp-swatch hp-mark", "i")
            text("Chosen month", tag="span")


_FRAMES: dict[tuple[View, float], tuple[float, float, float, float]] = {}
_SIZES = (("wide", 9.0), ("medium", 5.0), ("narrow", 3.4))


def _chart(shell: Shell, view: View, heading: str) -> Callable[[int], None]:
    """Show the chart with a marker on the chosen month, and return how to move the marker."""
    drawn: dict[float, Figure] = {}

    def draw(width: float) -> Figure:
        drawn[width] = monthly_chart(view, width)
        return drawn[width]

    if any((view, width) not in _FRAMES for _, width in _SIZES):
        for key in [key for key in charts._CACHE if key[1:3] == ("monthly", view)]:
            del charts._CACHE[key]
    holder = box("hp-monthly-chart")
    with holder:
        charts._image(draw, heading, charts.series_of(shell.state), "monthly", view, full=True)
    for width, figure in drawn.items():
        if len(_FRAMES) >= charts._CACHE_SIZE:
            _FRAMES.pop(next(iter(_FRAMES)))
        _FRAMES[(view, width)] = figure.axes[0].get_position().bounds
    if view.period.months == 1:
        return lambda month: None
    chart_box = holder.default_slot.children[0]
    marks: list[ui.element] = []
    with chart_box:
        for kind, width in _SIZES:
            left, bottom, span, height = _FRAMES[(view, width)]
            with box(f"hp-plot-frame hp-plot-{kind}").props("aria-hidden=true"):
                plot = box("hp-plot").style(
                    f"left: {left:.4%}; bottom: {bottom:.4%}; width: {span:.4%}; "
                    f"height: {height:.4%}"
                )
            with plot:
                mark = box("hp-chosen-mark").mark(f"chosen-mark:{kind}")
                with mark:
                    for line in view.lines:
                        box(tag="i").style(f"background: {line.color}")
                marks.append(mark)
    low, high = _value_limits(view)

    def move(month: int) -> None:
        left = month / (view.period.months - 1)
        for mark in marks:
            mark.style(f"left: {left:.4%}")
            for point, line in zip(mark.default_slot.children, view.lines, strict=True):
                top = (high - line.typical[month]) / (high - low)
                point.style(f"top: {top:.4%}")

    return move


def _body(shell: Shell, view: View) -> None:
    """Draw the chosen metric's chart and whatever follows it."""
    state = shell.state
    heading = title(view)
    text(topic(view.metric), "hp-topic")
    text(heading, tag="h3").style("overflow-wrap: anywhere")
    about = _about(state, view.metric)
    if identical(view):
        about += " Every scenario has the same values in every month."
    if view.samples:
        about += f" {MEDIAN_NOTE}"
    text(about, "hp-muted").mark("monthly-about")
    from app.results import monthly_table

    holder = box("hp-monthly")

    def mark(shown: bool) -> None:
        if shown:
            holder.classes(remove="hp-unmarked")
        else:
            holder.classes("hp-unmarked")

    with holder:
        move = _chart(shell, view, heading)
        move(monthly_table.chosen_month(shell))
        _legend(view)
        values = fold.fold(state, "monthly-values", "Exact values for each month", on_toggle=mark)
        mark(values.is_open)
        with values.body:
            if not view.metric.single and not view.samples:
                text(MEDIAN_NOTE, "hp-muted")
            monthly_table.render(shell, view, move)


def render(shell: Shell) -> None:
    """Draw the Month by month section."""
    state = shell.state
    ui.html(CSS, sanitize=False, tag="style")
    metrics = {metric.key: metric for metric in metrics_of(state.results, _member_names(state))}
    with box("hp-card").mark("chart:monthly"):
        text("Over time", tag="h2")
        if not metrics:
            text(
                "These results have no monthly values. Run the simulation again to see them.",
                "hp-muted",
            )
            return
        choice = _CHOICES.setdefault(shell, _Choice())
        if choice.metric not in metrics:
            choice.metric = DEFAULT_METRIC if DEFAULT_METRIC in metrics else next(iter(metrics))
        reference = compare.reference(state).name
        names = [run.name for run in state.results]
        sampled = bool(compare.reference(state).wealth_paths)

        def options() -> dict[str, str]:
            return range_options(names, sampled and choice.metric == DEFAULT_METRIC)

        def draw() -> None:
            choices = options()
            if choice.shading not in choices:
                choice.shading = REFERENCE_RANGE
            view = build_view(state, metrics[choice.metric], reference, choice.shading)
            shading_box.clear()
            shading_box.set_visibility(not view.metric.single)
            with shading_box:
                _select("Shade the range for", {"": choices}, choice.shading, shade).mark(
                    "monthly-range"
                )
            body.clear()
            with body:
                _body(shell, view)

        def pick(key: str) -> None:
            choice.metric = key
            draw()

        def shade(key: str) -> None:
            choice.shading = key
            draw()

        groups: dict[str, dict[str, str]] = {}
        for metric in metrics.values():
            same = identical(build_view(state, metric, reference))
            label = f"{metric.label} (same in all scenarios)" if same else metric.label
            groups.setdefault(metric.group, {})[metric.key] = label
        with box("hp-monthly-controls"):
            _select("Show", groups, choice.metric, pick).mark("monthly-metric")
            shading_box = box("hp-monthly-shade")
        body = box("hp-monthly")
        draw()
