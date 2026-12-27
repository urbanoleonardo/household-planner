"""Tests for the comparison charts."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace

import pytest

pytest.importorskip("nicegui")

import itertools

from matplotlib.colors import to_hex
from matplotlib.figure import Figure
from nicegui import ui
from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import ScenarioResult, load_inputs, run_scenarios
from app.layout import Shell
from app.outputs import Basis
from app.results import charts
from app.results.charts import Series
from app.state import AppState
from household_planner.config import ConfigSet


@pytest.fixture(scope="module")
def config() -> ConfigSet:
    """Return the synthetic example inputs."""
    return load_inputs()


@pytest.fixture(scope="module")
def runs(config: ConfigSet) -> tuple[ScenarioResult, ...]:
    """Return a small run of the synthetic examples."""
    return tuple(run_scenarios(config, n_paths=10))


def _state(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> AppState:
    return AppState(config, "Baseline example", results=runs, n_paths=10)


def _without_housing(run: ScenarioResult) -> ScenarioResult:
    housing = {"p_under_85", "pmt_p50", "age6_house", "age7_house", "age9_house"}
    outputs = tuple(
        replace(o, value=None, check_month=None, check_date=None) if o.key in housing else o
        for o in run.outputs
    )
    return replace(run, outputs=outputs)


def _with(row: Series, **values: float) -> Series:
    outputs = dict(row.outputs)
    for key, value in values.items():
        outputs[key] = replace(outputs[key], value=value)
    return replace(row, outputs=outputs)


def _visit(state: AppState, check: Callable[[User, Shell], Awaitable[None]]) -> None:
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check(user, shells[-1])

    asyncio.run(visit())


def _texts(figure: Figure) -> list[str]:
    return [t.get_text() for t in figure.axes[0].texts]


def test_house_budgets_use_calendar_months(runs: tuple[ScenarioResult, ...]) -> None:
    """Check that a check 72 months after January 2030 falls in January 2036."""
    budget = next(o for o in runs[0].outputs if o.basis is Basis.MIXED)

    assert budget.check_month == 72
    assert budget.check_date == "Jan 2036"
    assert budget.label == "House budget in Jan 2036"


def test_formatting() -> None:
    """Check compact money and two-decimal rates."""
    assert charts.short_money(950) == "£950"
    assert charts.short_money(892_400) == "£892k"
    assert charts.short_money(1_380_000) == "£1.38m"
    assert charts.short_money(2_000_000) == "£2m"
    assert charts.short_money(-5_000) == "-£5k"
    assert charts.percent(3.5) == "3.50%"


def test_wealth_title_gives_the_lead_over_the_next_best(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check the lead, a tie, and a single scenario."""
    a, b, c = charts.series_of(_state(config, runs))[:3]
    a, b, c = _with(a, y10_p50=500_000), _with(b, y10_p50=800_000), _with(c, y10_p50=700_000)

    assert charts.wealth_title([a, b, c]) == f"{b.name} leads {c.name} by £100k at the median"
    assert "tie at the median" in charts.wealth_title([b, _with(c, y10_p50=800_000)])
    assert charts.wealth_title([a]) == f"{a.name} reaches £500k at the median"


def test_other_titles(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check the takeaway titles of the remaining charts."""
    a, b = charts.series_of(_state(config, runs))[:2]
    a = _with(a, y10_liq=300, y10_pen=100, crunch_pct=0, p_under_85=90, age6_house=600_000)
    b = _with(b, y10_liq=100, y10_pen=300, crunch_pct=2.5, p_under_85=80, age6_house=400_000)

    assert charts.split_title([a, b]) == f"{b.name} has the largest share in pension (75.00%)"
    assert charts.house_title([a, b], (500_000, 700_000)).startswith("1 of 2 scenarios reach")
    assert charts.house_title([a], (500_000, 700_000)).startswith("1 of 1 scenario reaches")
    threshold = charts.percent(a.outputs["p_under_85"].threshold or 0)
    assert charts.remortgage_title([a, b]) == (
        f"LTV is at or below {threshold} at remortgage in at least 80.00% of paths"
    )
    assert charts.stress_title([a, b]) == f"Cash stress peaks at 2.50% of paths in {b.name}"
    assert charts.stress_title([a]) == "No scenario shows cash stress"


def test_wealth_chart_spans_p10_to_p90(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check each range bar, median marker, and color."""
    rows = charts.series_of(_state(config, runs))
    axes = charts.wealth_chart(rows, 10.0).axes[0]

    for row, bar, marker in zip(rows, axes.patches, axes.lines, strict=True):
        assert bar.get_x() == row.value("y10_p10")
        assert bar.get_x() + bar.get_width() == row.value("y10_p90")
        assert to_hex(bar.get_facecolor()) == row.color
        assert list(marker.get_xdata()) == [row.value("y10_p50")] * 2
    assert "£" in axes.get_xlabel()


def test_split_chart_stacks_and_hatches_pension(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check the stacked liquid savings and hatched pension bars."""
    rows = charts.series_of(_state(config, runs))
    patches = charts.split_chart(rows, 5.0).axes[0].patches

    for row, liquid, pension in zip(rows, patches[::2], patches[1::2], strict=True):
        assert liquid.get_width() == row.value("y10_liq") and liquid.get_hatch() is None
        assert pension.get_x() == row.value("y10_liq")
        assert pension.get_width() == row.value("y10_pen") and pension.get_hatch()
        assert to_hex(pension.get_facecolor()) == row.color


def test_house_chart_shows_months_and_target(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check calendar-month ticks, the target band, and the mixed-basis axis."""
    rows = charts.series_of(_state(config, runs))
    axes = charts.house_chart(rows, (700_000, 800_000), 5.0).axes[0]

    assert [t.get_text() for t in axes.get_xticklabels()] == ["Jan 2036", "Jan 2037", "Jan 2039"]
    assert [to_hex(line.get_color()) for line in axes.lines] == [row.color for row in rows]
    band = next(p for p in axes.patches if p.get_gid() == "target")
    assert band.get_y() == 700_000 and band.get_height() == 100_000
    assert "mixed basis" in axes.get_ylabel()
    assert axes.get_legend() is None


@pytest.mark.parametrize("width", [3.4, 5.0])
@pytest.mark.parametrize("months", [(36, 48, 108), (24, 36, 120), (72, 84, 108)])
def test_house_chart_dates_do_not_overlap(
    config: ConfigSet, runs: tuple[ScenarioResult, ...], width: float, months: tuple[int, ...]
) -> None:
    """Check that only check dates with room are labeled."""
    rows = []
    for shift, row in enumerate(charts.series_of(_state(config, runs))[:2]):
        outputs = dict(row.outputs)
        for output, month in zip(row.budgets, months, strict=True):
            moved = month + 3 * shift
            outputs[output.key] = replace(output, check_month=moved, check_date="Jan 2036")
        rows.append(replace(row, outputs=outputs))

    figure = charts.house_chart(rows, (700_000, 800_000), width)
    figure.draw_without_rendering()
    axes = figure.axes[0]
    ticks = list(axes.get_xticks())
    extents = [label.get_window_extent() for label in axes.get_xticklabels()]

    assert ticks[0] == months[0] and ticks[-1] == months[-1] + 3
    assert all(left.x1 < right.x0 for left, right in itertools.pairwise(extents))


def test_rate_chart_uses_two_decimals(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check rate labels and scenario colors."""
    rows = [_with(row, crunch_pct=4.5) for row in charts.series_of(_state(config, runs))]
    figure = charts.rate_chart(rows, "crunch_pct", "Paths with cash stress (%)", 5.0)
    axes = figure.axes[0]

    assert _texts(figure).count("4.50%") == len(rows)
    assert [to_hex(p.get_facecolor()) for p in axes.patches] == [row.color for row in rows]
    assert axes.xaxis.get_major_formatter()(2.0).endswith(".00%")
    assert axes.get_xlabel() == "Paths with cash stress (%)"


def test_target_range_validation(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check the default, stored, and invalid target ranges."""
    state = _state(config, runs)
    rows = charts.series_of(state)
    low, high = charts.target_range(state, rows)
    assert 0 <= low < high

    state.display_settings[charts.TARGET_KEY] = [100, 200]
    assert charts.target_range(state, rows) == (100.0, 200.0)
    state.display_settings[charts.TARGET_KEY] = [200, 100]
    assert charts.target_range(state, rows) == (low, high)

    assert charts.target_problem(None, 1)
    assert charts.target_problem(-1, 1)
    assert charts.target_problem(2, 1)
    assert charts.target_problem(1, 2) is None


def test_charts_render_and_target_is_editable(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that every chart appears and the target range is stored as a display setting."""
    state = _state(config, runs)

    async def check(user: User, shell: Shell) -> None:
        for name in ("wealth", "split", "house", "remortgage", "stress"):
            card = next(iter(user.find(marker=f"chart:{name}").elements))
            images = [e for e in card.descendants() if e.tag == "img"]
            assert images and images[0].props["src"].startswith("data:image/png")
        await user.should_see("mixed basis")
        await user.should_see("Pension (hatched)")

        low = next(iter(user.find(kind=ui.number, marker="target-low").elements))
        high = next(iter(user.find(kind=ui.number, marker="target-high").elements))
        with user.client:
            low.set_value(900_000)
            high.set_value(800_000)
        user.find(marker="target-apply").click()
        await user.should_see("must not exceed the upper end")
        assert charts.TARGET_KEY not in state.display_settings

        with user.client:
            low.set_value(0)
            high.set_value(100_000)
        user.find(marker="target-apply").click()
        await user.should_see("Target range £0 to £100,000")
        await user.should_see(f"{len(runs)} of {len(runs)} scenarios reach")
        assert state.display_settings[charts.TARGET_KEY] == [0.0, 100_000.0]

    _visit(state, check)


def test_missing_housing_shows_empty_states(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check the empty states when some or all scenarios lack housing."""
    bare = tuple(_without_housing(run) for run in runs)

    async def some(user: User, shell: Shell) -> None:
        await user.should_see(f"No housing event in {bare[0].name}.")
        user.find(marker="target-apply")

    async def none(user: User, shell: Shell) -> None:
        await user.should_see("No house budget to show")
        await user.should_see("No remortgage results to show")
        await user.should_see("Add a housing event to a scenario to see this.")

    _visit(_state(config, (bare[0], *runs[1:])), some)
    _visit(_state(config, bare), none)
