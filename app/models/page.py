"""The reusable driver page and the pieces it shares with the Overview."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from functools import partial

from nicegui import ui

from app.models import charts
from app.models.driver import PERCENTILES, Driver, Fitted, InputLink, Range, number, points, rate
from app.outputs import month_label
from app.style import box, text
from household_planner.calendar import SimulationPeriod
from household_planner.fits import EVIDENCE_STRENGTHS

STATUS = {
    "pass": "Checks passed",
    "warn": "Passed with warnings",
    "fail": "Checks failed",
    "": "Not checked yet",
}
CHECK = {"pass": "Passed", "warn": "Warning", "fail": "Failed"}
NOT_YET = "Available once this model is fitted."


def status(fitted: Fitted | None) -> None:
    """Show whether a driver is fitted and how its checks went."""
    if fitted is None:
        text("Uses fixed values", "hp-mbadge hp-fixed-badge", "span")
    else:
        text(STATUS[fitted.status], f"hp-mbadge hp-{fitted.status or 'none'}", "span")


def evidence(strength: str) -> None:
    """Show the strength of a fit's evidence."""
    level = len(EVIDENCE_STRENGTHS) - EVIDENCE_STRENGTHS.index(strength)
    with box("hp-mevidence", "span"):
        with box("hp-mbars", "span").props("aria-hidden=true"):
            for i in range(len(EVIDENCE_STRENGTHS)):
                box("on" if i < level else "", "i")
        text(f"{strength.capitalize()} evidence", tag="span")


def range_text(values: Range) -> str:
    """Describe the range of values."""
    if values.low is None or values.high is None:
        return "no range"
    return f"{rate(values.low)} to {rate(values.high)}"


def fixed_text(values: Range | None) -> str:
    """Describe the configured assumption of a driver without a fit."""
    if values is None:
        return "The simulation has no separate assumption for this driver yet."
    limits = "" if values.low is None else f", from {range_text(values)}"
    return f"The simulation uses a fixed assumption of {rate(values.typical)}{limits}."


def _section(title: str) -> ui.element:
    card = box("hp-card", "section").mark(f"section:{title}")
    with card:
        text(title, "hp-topic", "h3")
    return card


def _legend(items: Sequence[tuple[str, str]]) -> None:
    with box("hp-mlegend"):
        for label, kind in items:
            with box(tag="span"):
                box(kind, "i")
                text(label, tag="span")


def _data(driver: Driver, fitted: Fitted | None) -> None:
    with _section("Data"):
        if fitted is None:
            with box("hp-mfacts", "dl"):
                for name, value in (
                    ("Planned source", driver.source),
                    ("Period", "—"),
                    ("Release date", "—"),
                    ("Observations", "—"),
                ):
                    _fact(name, value)
            return
        rows = [
            (
                source.source,
                f"{month_label(source.start)} to {month_label(source.end)}",
                f"{source.release_date.day} {source.release_date:%b %Y}",
                f"{source.observations} {fitted.observations}",
            )
            for source in fitted.data
        ]
        names = ("Source", "Period", "Release date", "Observations")
        shared = len({row[1:] for row in rows}) == 1
        if shared and len(rows) > 1:
            _, period, released, count = rows[0]
            rows = [("; ".join(row[0] for row in rows), period, released, f"{count} each")]
        for row in rows:
            with box("hp-mfacts", "dl"):
                for name, value in zip(names, row, strict=True):
                    _fact(name, value)


def _fact(name: str, value: str) -> None:
    with box():
        text(name, tag="dt")
        text(value, tag="dd")


def _history(driver: Driver, fitted: Fitted | None) -> None:
    with _section("History and fit"):
        if fitted is None:
            text(NOT_YET, "hp-muted")
            return
        history = fitted.history
        if history is None:
            text("The data this fit used is not stored with the app.", "hp-muted")
            return
        average = rate(float(history.observed.mean()))
        title = f"{driver.subject} averaged {average} a year since {history.years[0]}"
        text(title, tag="h3")
        caption = f"Observed values over the model's fitted range, whose average is {rate(history.average)}."
        if len(history.years) > 1 and (history.fitted == history.fitted[:, :1]).all():
            caption += " The range is the model's long-run spread, the same for every year."
        text(caption, "hp-muted")
        charts.show_history(driver, history, title)
        _legend(
            (
                ("Observed", ""),
                ("Fitted average", "hp-mean"),
                ("Fitted range (10th to 90th percentile)", "hp-outer"),
                ("Middle half (25th to 75th percentile)", "hp-inner"),
            )
        )


def _futures(
    driver: Driver, fitted: Fitted | None, fixed: Range | None, period: SimulationPeriod
) -> None:
    with _section("Simulated futures"):
        if fitted is None:
            text(fixed_text(fixed))
            return
        futures = fitted.futures
        if futures is None:
            text("No simulated futures are available for this driver yet.", "hp-muted")
            return
        last = futures.bands[:, -1]
        when = month_label(futures.months[-1])
        title = f"{driver.subject} is typically {rate(float(last[2]))} in the year from {when}"
        text(title, tag="h3")
        span = f"{month_label(period.start)} to {month_label(period.end)}"
        text(f"Each point is that year's rate, over the simulation period {span}.", "hp-muted")
        charts.show_futures(driver, futures, title, period)
        bad, good = charts.ends(driver)
        _legend(
            (
                (f"Pessimistic {rate(float(last[bad]))}", "hp-pess"),
                (f"Typical {rate(float(last[2]))}", "hp-typical"),
                (f"Optimistic {rate(float(last[good]))}", "hp-opt"),
                ("10th to 90th percentile", "hp-outer"),
                ("25th to 75th percentile", "hp-inner"),
            )
        )
        text(
            f"Values for the year from {when}. Pessimistic is the {PERCENTILES[bad]}th "
            f"percentile and optimistic the {PERCENTILES[good]}th. Based on "
            f"{futures.n_paths:,} simulated futures.",
            "hp-muted",
        )
        if futures.note:
            text(futures.note, "hp-mnote")


def _parameters(fitted: Fitted | None) -> None:
    with _section("Fitted parameters"):
        if fitted is None:
            text(NOT_YET, "hp-muted")
            return
        with box("hp-mtable", "table"):
            with box(tag="thead"), box(tag="tr"):
                for name in ("Parameter", "Estimate", "Uncertainty"):
                    text(name, tag="th")
            with box(tag="tbody"):
                for parameter in fitted.parameters:
                    values, unit = parameter.values, parameter.unit
                    low, high = unit(values.low or 0.0), unit(values.high or 0.0)
                    with box(tag="tr"):
                        text(parameter.label, tag="th").props("scope=row")
                        text(unit(values.typical), tag="td").props("data-label=Estimate")
                        text(f"{low} to {high}", tag="td").props("data-label=Uncertainty")
        note = (
            "The estimate is the median, and uncertainty is the range from the 10th to the "
            "90th percentile of each estimate."
        )
        if any("variation" in p.label.lower() for p in fitted.parameters):
            note += " A larger variation means a wider range of outcomes."
        if any(p.unit is points for p in fitted.parameters):
            note += " pp stands for percentage points."
        if any(p.unit is number for p in fitted.parameters) and fitted.note:
            note += " Values use the saved fit's own units."
        text(note, "hp-muted")


def _checks(fitted: Fitted | None) -> None:
    with _section("Checks"):
        if fitted is None or not fitted.checks:
            text("No checks have run for this driver.", "hp-muted")
            return
        with box("hp-mlist", "ul"):
            for check in fitted.checks:
                with box("hp-mcheck", "li"):
                    text(CHECK[check.status], f"hp-mbadge hp-{check.status}", "span")
                    with box():
                        text(check.name, tag="strong")
                        text(check.detail, "hp-muted")


def _used_by(
    driver: Driver, users: Sequence[InputLink], open_input: Callable[[InputLink], None]
) -> None:
    with _section("Used by"):
        if not users:
            text(f"No inputs follow {driver.phrase}.", "hp-muted")
            return
        with box("hp-mlist", "ul"):
            for user in users:
                with box("hp-mused", "li"):
                    where = "" if user.scope is None else f" ({user.scope})"
                    text(f"{user.label}{where} · follows {driver.phrase}", tag="span")
                    link = text("Edit in Inputs", "hp-model-link", "button")
                    link.props["aria-label"] = f"Edit {user.label} in Inputs"
                    link.on("click", partial(open_input, user))


def render(
    driver: Driver,
    fitted: Fitted | None,
    fixed: Range | None,
    period: SimulationPeriod,
    users: Sequence[InputLink],
    open_input: Callable[[InputLink], None],
) -> None:
    """Draw the seven sections of a driver page."""
    with box("hp-mhead"):
        text(driver.name, tag="h2")
        with box("hp-mbadges"):
            status(fitted)
            if fitted is not None:
                evidence(fitted.evidence)
    if fitted is None:
        text(
            "This driver still uses the fixed values. The description below is of its "
            "planned model.",
            "hp-mnote hp-warn",
        )
    elif fitted.note:
        text(fitted.note, "hp-mnote hp-warn")
    with _section("In plain words"):
        text(driver.plain)
    _data(driver, fitted)
    with box("hp-mgrid"):
        _history(driver, fitted)
        _futures(driver, fitted, fixed, period)
    with box("hp-mgrid"):
        _parameters(fitted)
        _checks(fitted)
    _used_by(driver, users, open_input)
