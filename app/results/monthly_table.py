"""Exact values of one monthly metric for a chosen month and for every month."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from html import escape
from types import MappingProxyType
from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

from nicegui import ui
from nicegui.events import GenericEventArguments

from app.adapter import ScenarioResult
from app.outputs import Basis, Output, month_label
from app.results import compare
from app.results.table import format_value
from app.style import box, button, dot, text
from household_planner.calendar import Calendar, CalendarMonth
from household_planner.config import ConfigError, parse_start_month
from household_planner.result import MonthlyMetric, MonthlyRange, OutputBasis

if TYPE_CHECKING:
    from app.layout import Shell


@dataclass(frozen=True)
class MetricInfo:
    """How a monthly metric is named and judged.

    Attributes:
        label: Plain name of the metric.
        cost: Whether a higher value is worse, so the range ends read Lower and Higher.
        neutral: Whether differences are shown without a better or worse color.
    """

    label: str
    cost: bool = False
    neutral: bool = False


METRICS: Mapping[str, MetricInfo] = MappingProxyType(
    {
        "total_wealth": MetricInfo("Total wealth"),
        "accessible_savings": MetricInfo("Accessible savings"),
        "emergency_cash": MetricInfo("Emergency cash"),
        "pension": MetricInfo("Pension"),
        "child_savings": MetricInfo("Child savings"),
        "take_home_income": MetricInfo("Take-home income"),
        "spending": MetricInfo("Spending", cost=True, neutral=True),
        "left_over": MetricInfo("Left over"),
        "pension_contributions": MetricInfo("Pension contributions"),
        "mortgage_balance": MetricInfo("Mortgage balance", cost=True),
        "mortgage_payment": MetricInfo("Monthly mortgage payment", cost=True),
        "home_value": MetricInfo("Home value", neutral=True),
        "loan_to_value": MetricInfo("Loan-to-value", cost=True),
        "low_cash_share": MetricInfo("Chance cash has run low", cost=True),
    }
)
"""The monthly metrics by their engine names."""

_BASES: Mapping[OutputBasis, tuple[Basis, str]] = MappingProxyType(
    {
        OutputBasis.TODAYS_MONEY: (Basis.TODAYS_MONEY, "today's money"),
        OutputBasis.NOMINAL: (Basis.NOMINAL, "in future pounds"),
        OutputBasis.PERCENTAGE: (Basis.PERCENTAGE, "percentage"),
        OutputBasis.SHARE_OF_FUTURES: (Basis.PERCENTAGE, "share of simulated futures"),
    }
)

RATE_NOTE = "Differences are in percentage points (pp): a rise from 10.00% to 12.00% is +2.00 pp."


def metric_info(key: str, label: str | None = None) -> MetricInfo:
    """Return how to show a metric, optionally under another label."""
    info = METRICS.get(key) or MetricInfo(key.replace("_", " ").capitalize())
    return info if label is None else replace(info, label=label)


def range_ends(info: MetricInfo) -> tuple[str, str]:
    """Return the labels of the 10th and 90th percentiles."""
    if info.cost:
        return "Lower (10th percentile)", "Higher (90th percentile)"
    return "Pessimistic (10th percentile)", "Optimistic (90th percentile)"


def typical(metric: MonthlyMetric) -> tuple[float, ...]:
    """Return the value shown for each month: the median or the single share."""
    return metric.p50 if isinstance(metric, MonthlyRange) else metric.values


@dataclass(frozen=True)
class Difference:
    """A formatted difference from the reference and its tone class."""

    text: str
    tone: str = ""


def difference(
    key: str, info: MetricInfo, basis: OutputBasis, value: float, base: float
) -> Difference:
    """Compare one month's value with the reference's value."""
    output = Output(key, info.label, _BASES[basis][0], value)
    gap = compare.difference(output, replace(output, value=base))
    tone = ""
    if gap and not info.neutral:
        tone = "hp-better" if (gap < 0) == info.cost else "hp-worse"
    return Difference(compare.format_difference(output, gap), tone)


def shown(basis: OutputBasis, value: float) -> str:
    """Format one month's value as pounds or a percentage."""
    return format_value(Output("", "", _BASES[basis][0], value))


def notes(info: MetricInfo, basis: OutputBasis, reference: str, compared: bool) -> str:
    """Explain the differences from the reference."""
    if not compared:
        return "Only one scenario has results, so there are no differences to show."
    note = (
        f"Differences are against {reference}." if info.neutral else compare.color_note(reference)
    )
    if basis is OutputBasis.SHARE_OF_FUTURES:
        return f"{note} {compare.RATE_NOTE}"
    if basis is OutputBasis.PERCENTAGE:
        return f"{note} {RATE_NOTE}"
    return note


CSS = """
.hp-monthly { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.hp-monthly > .hp-muted { overflow-wrap: anywhere; }
.hp-month-pick { display: flex; flex-wrap: wrap; align-items: end; gap: 8px; min-width: 0; }
.hp button.hp-month-step { min-width: 40px; padding: 4px 12px; font-size: 20px; line-height: 1; }
.hp-month-field {
  display: flex; flex-direction: column; gap: 4px; font-size: 13px; font-weight: 600;
  flex: 0 1 190px; min-width: 0;
}
.hp-month-field input {
  font: inherit; font-size: 15px; font-weight: 400; min-height: 40px; width: 100%; min-width: 0;
  padding: 6px 10px; border: 1px solid #c4c9d0; border-radius: 8px; background: var(--surface);
  color: var(--ink);
}
.hp-month-slider { flex: 1 1 200px; min-width: 0; min-height: 40px; accent-color: var(--accent); }
.hp-month-pick input:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.hp-month-problem { color: var(--err); font-size: 13px; }
.hp-month-problem:empty { display: none; }
.hp-month-values {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 200px), 1fr)); gap: 10px;
}
.hp-month-values.hp-single { grid-template-columns: minmax(0, 360px); }
.hp-month-value {
  border: 1px solid var(--line); border-radius: 9px; padding: 10px 12px; min-width: 0;
  font-variant-numeric: tabular-nums;
}
.hp-month-value.hp-ref { background: #f7f9fc; }
.hp-month-name { display: flex; align-items: center; gap: 8px; font-weight: 650; font-size: 14px; }
.hp-month-name > span:not(.hp-dot):not(.hp-badge) { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.hp-month-big { font-size: 20px; font-weight: 650; margin-top: 4px; }
.hp-month-value dl { margin: 6px 0 0; font-size: 13px; }
.hp-month-end { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 0 8px; }
.hp-month-value dt { color: var(--muted); flex: 1 1 90px; }
.hp-month-value dd { margin: 0 0 0 auto; white-space: nowrap; }
.hp-monthly .hp-delta { display: block; font-size: 12px; font-weight: 400; color: var(--muted); }
.hp-monthly .hp-delta.hp-better { color: #1d6b4f; }
.hp-monthly .hp-delta.hp-worse { color: var(--err); }
.hp-months { border-top: 1px solid var(--line); padding-top: 6px; min-width: 0; }
.hp-months > summary {
  display: list-item; list-style: disclosure-closed inside; min-height: 40px; padding: 9px 0;
  font-weight: 650; cursor: pointer;
}
.hp-months[open] > summary { list-style-type: disclosure-open; }
.hp-months > .hp-muted { margin-bottom: 8px; }
.hp-months-wrap {
  position: relative; max-height: 480px; overflow: auto; border: 1px solid var(--line);
  border-radius: 8px;
}
.hp-months-wrap.hp-single { max-width: 360px; }
.hp-months-wrap table {
  border-collapse: collapse; width: 100%; font-size: 13.5px; font-variant-numeric: tabular-nums;
}
.hp-months-wrap th, .hp-months-wrap td {
  padding: 6px 10px; border-bottom: 1px solid var(--line); text-align: right;
  white-space: nowrap; vertical-align: top;
}
.hp-months-wrap thead th {
  position: sticky; top: 0; z-index: 1; background: var(--surface); white-space: normal;
  min-width: 110px; vertical-align: bottom;
}
.hp-months-wrap th:first-child {
  text-align: left; position: sticky; left: 0; background: var(--surface); font-weight: 500;
}
.hp-months-wrap thead th:first-child { z-index: 2; font-weight: 650; min-width: 0; }
.hp-months-wrap .hp-ref { background: #f7f9fc; }
.hp-months-wrap thead .hp-dot { margin-right: 6px; }
.hp-months-wrap tr.hp-chosen > * { background: var(--accent-soft); }
.hp-months-wrap button {
  border: 0; background: none; padding: 0; font: inherit; color: var(--accent);
  cursor: pointer; text-decoration: underline;
}
.hp-cell-name { display: none; }
@media (max-width: 860px) {
  .hp-month-field { flex: 1 1 0; }
  .hp-month-field input { font-size: 16px; }
  .hp-month-slider { flex-basis: 100%; }
  .hp-month-values, .hp-month-values.hp-single { grid-template-columns: minmax(0, 1fr); }
  .hp-months-wrap.hp-single { max-width: none; }
  .hp-months-wrap thead { display: none; }
  .hp-months-wrap table, .hp-months-wrap tbody { display: block; font-size: 13px; }
  .hp-months-wrap tbody tr { display: block; padding: 4px 10px 8px; border-bottom: 1px solid var(--line); }
  .hp-months-wrap th:first-child, .hp-months-wrap td {
    display: block; position: static; padding: 2px 0; border: 0; background: none;
  }
  .hp-months-wrap td { display: flex; justify-content: space-between; gap: 8px; }
  .hp-months-wrap button { min-height: 40px; font-weight: 650; }
  .hp-cell-name {
    display: flex; align-items: center; gap: 6px; min-width: 0;
    text-align: left; white-space: normal; overflow-wrap: anywhere;
  }
}
"""

_VALUE = "(e) => emit(e.target.value)"
_PICK = (
    "(e) => { const b = e.target.closest('button[data-month]'); if (b) emit(+b.dataset.month); }"
)
_IS_OPEN = "(e) => emit(e.currentTarget.open)"
_CHOOSE = """
setTimeout(() => {
  const wrap = document.getElementById('%(wrap)s');
  if (!wrap) return;
  wrap.querySelector('tr.hp-chosen')?.classList.remove('hp-chosen');
  const row = wrap.querySelector('tr[data-row="%(month)d"]');
  if (!row) return;
  row.classList.add('hp-chosen');
  if (%(scroll)s) {
    const show = () => {
      if (!wrap.clientHeight) return false;
      wrap.scrollTop = row.offsetTop - (wrap.clientHeight - row.offsetHeight) / 2;
      return true;
    };
    if (!show()) {
      const watch = new ResizeObserver(() => { if (show()) watch.disconnect(); });
      watch.observe(wrap);
    }
  }
  const head = document.getElementById('%(head)s');
  if (%(reveal)s && head && head.getBoundingClientRect().top < 0) {
    head.scrollIntoView({block: 'start'});
  }
}, 30)
"""


@dataclass
class _Choice:
    """The month chosen for one set of results and whether the table is open."""

    results: tuple[ScenarioResult, ...]
    month: int
    open: bool = True


_CHOICES: WeakKeyDictionary[Shell, _Choice] = WeakKeyDictionary()


def _choice(shell: Shell) -> _Choice:
    """Return the choice for the current results, starting a new run at its last month."""
    results = shell.state.results
    choice = _CHOICES.get(shell)
    if choice is None or choice.results is not results:
        choice = _Choice(results, results[0].period.months - 1, choice is None or choice.open)
        _CHOICES[shell] = choice
    return choice


def chosen_month(shell: Shell) -> int:
    """Return the chosen month of the current results, counted from 0."""
    return _choice(shell).month


def _metrics(results: tuple[ScenarioResult, ...], key: str) -> list[MonthlyMetric] | None:
    """Return each scenario's metric, or `None` if a scenario lacks it."""
    metrics = [(run.result.monthly or {}).get(key) for run in results]
    if not results or any(metric is None for metric in metrics):
        return None
    months = results[0].period.months
    for metric in metrics:
        if len(typical(metric)) != months:
            raise ValueError(f"'{key}' has {len(typical(metric))} months, not {months}.")
    return metrics


class MonthlyTable:
    """The values of one metric in a chosen month and a table of every month."""

    def __init__(
        self,
        shell: Shell,
        key: str,
        metrics: list[MonthlyMetric],
        info: MetricInfo,
        on_month: Callable[[int], None] | None,
    ) -> None:
        self.state = shell.state
        self.choice = _choice(shell)
        self.key, self.info, self.on_month = key, info, on_month
        self.runs = self.state.results
        self.metrics = metrics
        self.base = compare.reference(self.state)
        self.base_values = typical(metrics[self.runs.index(self.base)])
        self.basis = metrics[0].basis
        self.ranged = isinstance(metrics[0], MonthlyRange)
        self.months = self.runs[0].period.months
        self.calendar = Calendar(self.runs[0].period.start)
        self.compared = len(self.runs) > 1
        self._draw()

    def _label(self, month: int) -> str:
        return month_label(self.calendar.month_at(month))

    def _gap(self, index: int, month: int) -> Difference | None:
        if self.runs[index] is self.base:
            return None
        value = typical(self.metrics[index])[month]
        return difference(self.key, self.info, self.basis, value, self.base_values[month])

    def _draw(self) -> None:
        ui.html(CSS, sanitize=False, tag="style")
        with box("hp-monthly").mark("monthly-table"):
            self.title = text("", tag="h3").mark("month-title")
            if self.months > 1:
                self._controls()
            text(notes(self.info, self.basis, self.base.name, self.compared), "hp-muted")
            single = "" if self.compared else " hp-single"
            self.values = box(f"hp-month-values{single}")
            details = box("hp-months", "details").mark("every-month")
            if self.choice.open:
                details.props("open")
            details.on("toggle", self._toggle, js_handler=_IS_OPEN)
            with details:
                text(f"Every month ({self.months})", tag="summary")
                text(self._caption(), "hp-muted")
                self.wrap = ui.html(self._table(), sanitize=False).classes(
                    f"hp-months-wrap{single}"
                )
                self.wrap.props("tabindex=0").mark("months")
                self.wrap.on("click", self._pick, js_handler=_PICK)
        self._show(scroll=True)

    def _caption(self) -> str:
        what = f"{self.info.label} ({_BASES[self.basis][1]})"
        if self.ranged:
            what = f"Typical values for {self.info.label.lower()} ({_BASES[self.basis][1]})"
        if self.months == 1:
            return f"{what}."
        return f"{what}. Select a month to see its full values above."

    def _controls(self) -> None:
        with box("hp-month-pick"):
            self.prev = button("‹", lambda: self.choose(self.choice.month - 1), "hp-month-step")
            self.prev.props('aria-label="Previous month"').mark("month-prev")
            with box("hp-month-field", "label"):
                text("Month", tag="span")
                self.field = box(tag="input").props("type=month").mark("month-field")
                self.field.props["min"] = str(self.calendar.start)
                self.field.props["max"] = str(self.calendar.month_at(self.months - 1))
                self.field.on("change", self._enter, js_handler=_VALUE)
            self.next = button("›", lambda: self.choose(self.choice.month + 1), "hp-month-step")
            self.next.props('aria-label="Next month"').mark("month-next")
            self.slider = box("hp-month-slider", "input").mark("month-slider")
            self.slider.props(f'type=range min=0 max={self.months - 1} aria-label="Chosen month"')
            self.slider.on("input", self._slide, js_handler=_VALUE, throttle=0.08)
        self.problem = text("", "hp-month-problem").props("role=alert").mark("month-problem")

    def _table(self) -> str:
        """Return the HTML of every month."""
        heads, starts = [], []
        for run in self.runs:
            color = escape(self.state.color(run.name))
            mark = f'<span class="hp-dot" style="background:{color}"></span>'
            name = escape(run.name)
            ref = "hp-ref" if run is self.base else ""
            marked = bool(ref) and self.compared
            note = '<span class="hp-delta">Reference</span>' if marked else ""
            badge = ' <span class="hp-badge">Reference</span>' if marked else ""
            heads.append(f'<th scope="col" class="{ref}">{mark}{name}{note}</th>')
            cell = f'<span class="hp-cell-name">{mark}<span>{name}{badge}</span></span>'
            starts.append(f'<td class="{ref}">{cell}')
        series = [typical(metric) for metric in self.metrics]
        rows = []
        for month in range(self.months):
            chosen = ' class="hp-chosen"' if month == self.choice.month else ""
            pick = f'<button type="button" data-month="{month}">{self._label(month)}</button>'
            row = [f'<tr data-row="{month}"{chosen}><th scope="row">{pick}</th>']
            for i, values in enumerate(series):
                gap = self._gap(i, month)
                delta = ""
                if gap is not None:
                    delta = f'<span class="hp-delta {gap.tone}">{gap.text}</span>'
                row.append(
                    f"{starts[i]}<span>{shown(self.basis, values[month])}{delta}</span></td>"
                )
            rows.append("".join(row) + "</tr>")
        return (
            f'<table><thead><tr><th scope="col">Month</th>{"".join(heads)}</tr></thead>'
            f"<tbody>{''.join(rows)}</tbody></table>"
        )

    def _card(self, index: int, month: int) -> None:
        run, metric = self.runs[index], self.metrics[index]
        is_base = run is self.base
        with box(f"hp-month-value{' hp-ref' if is_base else ''}", "article").mark(
            f"month-value:{run.name}"
        ):
            with box("hp-month-name"):
                dot(self.state.color(run.name))
                text(run.name, tag="span")
                if is_base and self.compared:
                    text("Reference", "hp-badge", "span")
            text(shown(self.basis, typical(metric)[month]), "hp-month-big")
            text("Typical" if self.ranged else "Share of simulated futures", "hp-muted")
            gap = self._gap(index, month)
            if gap is not None:
                text(gap.text, f"hp-delta {gap.tone}")
            if isinstance(metric, MonthlyRange):
                low, high = range_ends(self.info)
                with box(tag="dl"):
                    for end, values in ((low, metric.p10), (high, metric.p90)):
                        with box("hp-month-end"):
                            text(end, tag="dt")
                            text(shown(self.basis, values[month]), tag="dd")

    def _show(self, scroll: bool, reveal: bool = False) -> None:
        month = self.choice.month
        self.title.set_text(f"Values in {self._label(month)}")
        self.values.clear()
        with self.values:
            for index in range(len(self.runs)):
                self._card(index, month)
        if self.months > 1:
            self.field.props["value"] = str(self.calendar.month_at(month))
            self.problem.set_text("")
            self.slider.props["value"] = str(month)
            self.slider.props["aria-valuetext"] = self._label(month)
            for step, off in ((self.prev, month == 0), (self.next, month == self.months - 1)):
                if off:
                    step.props("disabled")
                else:
                    step.props(remove="disabled")
        script = {
            "wrap": self.wrap.html_id,
            "head": self.title.html_id,
            "month": month,
            "scroll": "true" if scroll else "false",
            "reveal": "true" if reveal else "false",
        }
        self.wrap.client.run_javascript(_CHOOSE % script)

    def choose(self, month: int, *, scroll: bool = True, reveal: bool = False) -> None:
        """Show the values of one month of the run.

        Raises:
            ValueError: If the month is outside the run.
        """
        if not 0 <= month < self.months:
            raise ValueError(f"Month {month} is outside the run.")
        self.choice.month = month
        self._show(scroll, reveal)
        if self.on_month is not None:
            self.on_month(month)

    def _enter(self, event: GenericEventArguments) -> None:
        try:
            month = self.calendar.offset_of(CalendarMonth(*parse_start_month(event.args)))
        except ConfigError:
            month = -1
        if 0 <= month < self.months:
            self.choose(month)
            return
        self.field.props["value"] = event.args
        self.problem.set_text(
            f"Choose a month from {self._label(0)} to {self._label(self.months - 1)}."
        )

    def _slide(self, event: GenericEventArguments) -> None:
        self.choose(int(event.args))

    def _pick(self, event: GenericEventArguments) -> None:
        self.choose(int(event.args), scroll=False, reveal=True)

    def _toggle(self, event: GenericEventArguments) -> None:
        self.choice.open = bool(event.args)


def render(
    shell: Shell,
    key: str,
    label: str | None = None,
    on_month: Callable[[int], None] | None = None,
) -> MonthlyTable | None:
    """Draw the exact values of one monthly metric for every scenario with results.

    Args:
        shell: The app shell holding the results and the reference scenario.
        key: The engine's name of the monthly metric.
        label: The metric's plain name, or `None` for the built-in one.
        on_month: Called with each newly chosen month, counted from 0.

    Returns:
        The drawn component, or `None` when the results have no values for the metric.
    """
    metrics = _metrics(shell.state.results, key)
    if metrics is None:
        text(
            "These results have no monthly values for this metric. Run the simulation again.",
            "hp-muted",
        ).mark("monthly-empty")
        return None
    return MonthlyTable(shell, key, metrics, metric_info(key, label), on_month)
