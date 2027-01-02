"""Tests for the Month by month view."""

import asyncio
import itertools
from collections.abc import Awaitable, Callable
from dataclasses import replace

import pytest

pytest.importorskip("nicegui")

from matplotlib.colors import to_hex
from nicegui import ui
from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app import adapter, layout, results
from app.adapter import ScenarioResult, load_inputs, run_scenarios
from app.layout import Shell
from app.results import charts, monthly, monthly_table, table
from app.results.monthly import Line, View
from app.state import AppState
from household_planner.calendar import CalendarMonth, SimulationPeriod
from household_planner.config import ConfigSet
from household_planner.result import (
    MonthlyMetric,
    MonthlyRange,
    MonthlyShare,
    OutputBasis,
    member_pension_metric,
)

START = CalendarMonth(2030, 1)


@pytest.fixture(scope="module")
def config() -> ConfigSet:
    """Return the synthetic example inputs."""
    return load_inputs()


@pytest.fixture(scope="module")
def runs(config: ConfigSet) -> tuple[ScenarioResult, ...]:
    """Return a small run of two synthetic scenarios."""
    names = [s.name for s in config.household.scenarios[:2]]
    return tuple(run_scenarios(config, names, n_paths=5, months=24))


def _state(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> AppState:
    return AppState(config, "Baseline example", results=runs, n_paths=5)


def _visit(state: AppState, check: Callable[[User, Shell], Awaitable[None]]) -> None:
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check(user, shells[-1])

    asyncio.run(visit())


def _range(
    value: float, months: int = 3, basis: OutputBasis = OutputBasis.TODAYS_MONEY
) -> MonthlyRange:
    mid = tuple(value * (m + 1) / months for m in range(months))
    return MonthlyRange(
        "wealth", basis, tuple(v * 0.8 for v in mid), mid, tuple(v * 1.2 for v in mid)
    )


def _view(key: str, values: dict[str, MonthlyMetric], reference: str = "A") -> View:
    first = next(iter(values.values()))
    metric = monthly.describe(key, first)
    colors = ("#5aa4cd", "#eab65c", "#5bc0a4")
    lines = tuple(Line(n, c, v) for (n, v), c in zip(values.items(), colors, strict=False))
    shaded = () if metric.single else (reference,)
    period = SimulationPeriod(START, len(lines[0].typical))
    return View(metric, lines, reference, period, shaded)


def _options(picker: ui.element) -> dict[str, list[str]]:
    return {
        group.props["label"]: [o.text for o in group.descendants()]
        for group in picker.descendants()
        if group.tag == "optgroup"
    }


def test_runs_return_monthly_metrics(runs: tuple[ScenarioResult, ...]) -> None:
    """Check that the adapter asks for monthly metrics over the run's period."""
    for run in runs:
        assert run.result.monthly is not None
        assert len(run.result.monthly["total_wealth"].p50) == run.period.months


def test_section_follows_the_wealth_chart() -> None:
    """Check that Month by month sits between the wealth chart and the table."""
    assert results.SECTIONS[1:6] == [
        charts.render_wealth,
        monthly.render,
        table.render,
        charts.render_others,
        charts.render_stress_cases,
    ]


def _names(config: ConfigSet) -> dict[str, str]:
    """Return each synthetic member's display name."""
    return {member.id: member.name for member in config.household.household.members}


def test_all_fourteen_metrics_are_labeled(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check the labels, groups, and order of every metric."""
    returned = runs[0].result.monthly or {}
    names = _names(config)
    assert set(monthly.METRICS) <= set(returned)
    assert {member_pension_metric(member) for member in names} <= set(returned)
    reversed_run = replace(
        runs[0], result=replace(runs[0].result, monthly=dict(reversed(returned.items())))
    )
    found = monthly.metrics_of([reversed_run], names)
    for metric in found:
        assert metric.group.lower().replace(" ", "_") == returned[metric.key].group

    assert [m.label for m in found] == [
        "Total wealth",
        "Accessible savings",
        "Emergency cash",
        "Pension after tax",
        "Primary earner: pension after tax",
        "Partner: pension after tax",
        "Home equity",
        "Unpaid balance",
        "Child savings",
        "Take-home income",
        "Spending",
        "Left over",
        "Pension contributions",
        "Mortgage balance",
        "Monthly mortgage payment",
        "Home value",
        "Loan-to-value",
        "Chance cash has run low",
    ]
    assert all(":wealth" not in m.key for m in found)
    by_key = {m.key: m for m in found}
    assert (
        by_key[member_pension_metric("primary")].subject
        == "Typical Primary earner: pension after tax"
    )
    assert by_key["pension"].label == "Pension after tax"
    assert list(dict.fromkeys(m.group for m in found)) == list(monthly.GROUPS)
    by_key = {m.key: m for m in found}
    assert by_key["mortgage_balance"].basis_label == "in future pounds"
    assert by_key["loan_to_value"].basis_label == "percentage"
    assert by_key["low_cash_share"].basis_label == "share of simulated futures"
    assert {m.key for m in found if m.cost} == {
        "unpaid",
        "spending",
        "mortgage_balance",
        "mortgage_payment",
        "loan_to_value",
    }
    assert {m.key for m in found if m.neutral} == {"spending", "home_value"}
    assert by_key["spending"].ends == ("Lower (10th percentile)", "Higher (90th percentile)")
    assert by_key["pension"].ends[0] == "Pessimistic (10th percentile)"


def test_unknown_metrics_and_share_bases_are_described() -> None:
    """Check a later metric's label and that a share always reads as a share."""
    later = monthly.describe("other_wealth", replace(_range(10), group="home"))
    share = monthly.describe("low_cash_share", MonthlyShare("risks", OutputBasis.PERCENTAGE, (0,)))

    assert (later.label, later.group) == ("Other wealth", "Home")
    assert share.basis_label == "share of simulated futures"


def test_one_adult_offers_that_persons_pension(runs: tuple[ScenarioResult, ...]) -> None:
    """Check that a one-adult run still offers the household Pension and that person's pension."""
    monthly_values = dict(runs[0].result.monthly or {})
    monthly_values.pop(member_pension_metric("partner"))
    one = replace(
        runs[0],
        result=replace(
            runs[0].result,
            monthly=monthly_values,
            members=runs[0].result.members[:1],
        ),
    )
    found = monthly.metrics_of([one], {"primary": "Primary earner"})
    labels = [metric.label for metric in found if metric.group == "Wealth"]

    assert "Pension after tax" in labels
    assert "Primary earner: pension after tax" in labels
    assert "Partner: pension after tax" not in labels
    assert "Primary earner: wealth" not in labels


def test_titles_compare_against_the_reference() -> None:
    """Check titles for one scenario, several, ties, rates, and left over."""
    values = {"A": _range(200_000), "B": _range(150_000), "C": _range(100_000)}
    assert monthly.title(_view("total_wealth", values)) == (
        "Typical total wealth in Mar 2030 is £50k higher for A than for B"
    )
    assert monthly.title(_view("total_wealth", values, "C")) == (
        "Typical total wealth in Mar 2030 is £100k lower for C than for A"
    )
    assert monthly.title(_view("pension", {"A": _range(1_500)})) == (
        "Typical pension after tax in Mar 2030 is £1.5k for A"
    )
    person = monthly.describe(
        member_pension_metric("primary"), _range(1_500), {"primary": "Primary earner"}
    )
    person_view = replace(_view("pension", {"A": _range(1_500)}), metric=person)
    assert monthly.title(person_view) == (
        "Typical Primary earner: pension after tax in Mar 2030 is £1.5k for A"
    )
    same = {"A": _range(10), "B": _range(10)}
    assert monthly.title(_view("child_savings", same)).endswith("are the same for every scenario")
    tie = monthly.title(_view("pension", same | {"C": _range(5)}))
    assert tie.endswith("is the same for A and B, and lower for the rest")
    assert monthly.title(_view("left_over", values)).startswith("Typical amount left over in")
    share = {
        name: MonthlyShare("risks", OutputBasis.SHARE_OF_FUTURES, (0.0, value))
        for name, value in (("A", 1.5), ("B", 4.0))
    }
    assert monthly.title(_view("low_cash_share", share)) == (
        "Chance cash has run low by Feb 2030 is 1.50% for A, against 4.00% for B"
    )


def test_chart_draws_lines_and_the_reference_range() -> None:
    """Check scenario colors, the shaded range, and the axis labels."""
    view = _view("spending", {"A": _range(2_000, 12), "B": _range(1_800, 12)})
    axes = monthly.monthly_chart(view, 9.0).axes[0]

    assert [to_hex(line.get_color()) for line in axes.lines] == ["#eab65c", "#5aa4cd"]
    (band,) = axes.collections
    assert to_hex(band.get_facecolor()[0]) == "#5aa4cd"
    assert axes.get_ylabel() == "Spending\n(£ per month, today's money)"
    assert axes.get_xlabel() == "Calendar month"


@pytest.mark.parametrize("width", [3.4, 5.0, 9.0])
@pytest.mark.parametrize("months", [1, 2, 7, 30, 120, 600])
def test_month_axis_is_readable(width: float, months: int) -> None:
    """Check that the axis labels the run's calendar months without overlap."""
    view = _view("total_wealth", {"A": _range(500_000, months), "B": _range(400_000, months)})
    figure = monthly.monthly_chart(view, width)
    figure.draw_without_rendering()
    labels = figure.axes[0].get_xticklabels()
    extents = [label.get_window_extent() for label in labels]

    assert labels[0].get_text() == "Jan 2030"
    assert labels[-1].get_text() == view.month(months - 1)
    assert all(left.x1 < right.x0 for left, right in itertools.pairwise(extents))
    assert extents[0].x0 >= 0 and extents[-1].x1 <= figure.bbox.x1


@pytest.mark.parametrize("value", [0.0, 1_800.0])
def test_flat_metrics_keep_a_usable_axis(value: float) -> None:
    """Check that a metric that never changes is drawn inside the axis."""
    flat = MonthlyRange("home", OutputBasis.NOMINAL, (value,) * 6, (value,) * 6, (value,) * 6)
    low, high = (
        monthly.monthly_chart(_view("mortgage_payment", {"A": flat}), 5.0).axes[0].get_ylim()
    )
    assert low <= value < high and high - low >= 100


@pytest.mark.parametrize("value", [1_800.0, 45_000.0, 1_200_000.0])
def test_close_values_have_distinct_ticks(value: float) -> None:
    """Check that neighboring money ticks never read the same."""
    mid = (value, value * 1.01)
    close = MonthlyRange("home", OutputBasis.NOMINAL, mid, mid, mid)
    figure = monthly.monthly_chart(_view("mortgage_payment", {"A": close}), 3.4)
    figure.draw_without_rendering()
    labels = [label.get_text() for label in figure.axes[0].get_yticklabels()]
    assert len(set(labels)) == len(labels)


def test_rate_axis_uses_two_decimals() -> None:
    """Check the percentage ticks of a share."""
    share = MonthlyShare("risks", OutputBasis.SHARE_OF_FUTURES, (0.0, 0.0))
    axes = monthly.monthly_chart(_view("low_cash_share", {"A": share}), 5.0).axes[0]
    assert axes.yaxis.get_major_formatter()(0.5) == "0.50%"
    assert axes.get_ylim()[1] >= 1.0


def test_shading_choices(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check which scenarios' ranges each choice shades."""
    state = _state(config, runs)
    metric = monthly.metrics_of(runs)[0]
    a, b = (run.name for run in runs)
    options = list(monthly.range_options([a, b]))

    assert monthly.build_view(state, metric, a).shaded == (a,)
    assert monthly.build_view(state, metric, a, monthly.EVERY_RANGE).shaded == (a, b)
    assert monthly.build_view(state, metric, a, options[3]).shaded == (b,)
    assert monthly.build_view(state, metric, a, monthly.NO_RANGE).shaded == ()


@pytest.mark.slow
def test_switching_metrics_does_not_rerun(
    config: ConfigSet, runs: tuple[ScenarioResult, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check the picker, the basis, and that the choice survives a new reference."""
    state = _state(config, runs)
    seen: list[View] = []
    monkeypatch.setattr(monthly_table, "render", lambda shell, view, move: seen.append(view))

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("The simulation ran again.")

    monkeypatch.setattr(adapter, "run_simulation", refuse)
    monkeypatch.setattr(layout, "run_scenarios", refuse)

    async def check(user: User, shell: Shell) -> None:
        picker = next(iter(user.find(marker="monthly-metric").elements))
        assert picker.props["value"] == "total_wealth"
        wealth = [o.removesuffix(" (same in all scenarios)") for o in _options(picker)["Wealth"]]
        assert wealth == [
            "Total wealth",
            "Accessible savings",
            "Emergency cash",
            "Pension after tax",
            "Primary earner: pension after tax",
            "Partner: pension after tax",
            "Home equity",
            "Unpaid balance",
            "Child savings",
        ]
        assert "Primary earner: wealth" not in wealth
        assert "Partner: wealth" not in wealth
        assert sum(len(labels) for labels in _options(picker).values()) == 18
        await user.should_see("Total wealth month by month · today's money")
        await user.should_see(monthly.MEDIAN_NOTE)

        user.find(marker="monthly-metric").trigger("change", member_pension_metric("primary"))
        await user.should_see("Primary earner: pension after tax month by month · today's money")
        await user.should_see("Primary earner's pension at the end of each month, after tax")

        user.find(marker="monthly-metric").trigger("change", "pension")
        await user.should_see("Pension after tax month by month · today's money")

        user.find(marker="monthly-metric").trigger("change", "spending")
        await user.should_see("Spending month by month · today's money")
        await user.should_see("Lower (10th percentile) to Higher (90th percentile)")

        user.find(marker="monthly-range").trigger("change", monthly.NO_RANGE)
        await user.should_not_see("Lower (10th percentile) to Higher (90th percentile)")

        reference = next(iter(user.find(kind=ui.select, marker="reference").elements))
        with user.client:
            reference.set_value(runs[1].name)
        assert (seen[-1].metric.key, seen[-1].reference) == ("spending", runs[1].name)

        user.find(marker="monthly-metric").trigger("change", "low_cash_share")
        await user.should_see("Chance cash has run low month by month · share of simulated futures")
        await user.should_see("below £3,000 by that month")
        assert state.results is runs

    _visit(state, check)


def test_results_without_monthly_values_say_so(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check the empty state of results that hold no monthly metrics."""
    bare = tuple(replace(run, result=replace(run.result, monthly=None)) for run in runs)

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("These results have no monthly values.")

    _visit(_state(config, bare), check)


def test_identical_needs_every_scenario(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that a metric missing from one scenario is not the same in all."""
    metric = monthly.metrics_of(runs)[0]
    twin = replace(runs[0], result=replace(runs[0].result, name="Twin"))
    bare = replace(runs[1], result=replace(runs[1].result, monthly={}))
    name = runs[0].name

    assert monthly.identical(monthly.build_view(_state(config, (runs[0], twin)), metric, name))
    assert not monthly.identical(monthly.build_view(_state(config, runs[:1]), metric, name))
    partial = _state(config, (runs[0], twin, bare))
    assert not monthly.identical(monthly.build_view(partial, metric, name))


def test_samples_and_marker_follow_the_controls(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that samples apply to total wealth only and the marker to open values."""

    def one(user: User, marker: str) -> ui.element:
        return next(iter(user.find(marker=marker).elements))

    def offered(user: User) -> list[str]:
        return [o.props["value"] for o in one(user, "monthly-range").descendants()]

    def marked(user: User) -> bool:
        card = one(user, "chart:monthly")
        return not any("hp-unmarked" in e.classes for e in card.descendants())

    async def check(user: User, shell: Shell) -> None:
        assert "open" not in one(user, "fold:monthly-values").props
        assert not marked(user)
        user.find(marker="fold:monthly-values").trigger("toggle", True)
        assert marked(user)

        user.find(marker="monthly-range").trigger("change", monthly.WITH_SAMPLES)
        await user.should_see(f"simulated futures for {runs[0].name}")
        assert monthly.MEDIAN_NOTE in one(user, "monthly-about").text
        assert marked(user)

        user.find(marker="monthly-metric").trigger("change", "spending")
        assert monthly.WITH_SAMPLES not in offered(user)
        assert one(user, "monthly-range").props["value"] == monthly.REFERENCE_RANGE
        assert "including the mortgage" in one(user, "monthly-about").text

    _visit(_state(config, runs), check)
    assert monthly.range_options(["A"], samples=True)[monthly.WITH_SAMPLES] == (
        "A, with sample futures"
    )
