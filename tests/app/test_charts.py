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
from app.outputs import BUDGET_NOTE
from app.results import charts
from app.results.charts import Series
from app.state import AppState
from household_planner.config import ConfigSet


@pytest.fixture(scope="module")
def config() -> ConfigSet:
    """Return the synthetic example on a 10-year horizon."""
    loaded = load_inputs()
    return replace(loaded, household=replace(loaded.household, simulation_months=120))


@pytest.fixture(scope="module")
def runs(config: ConfigSet) -> tuple[ScenarioResult, ...]:
    """Return a small run of the synthetic examples."""
    return tuple(run_scenarios(config, n_paths=10))


def _state(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> AppState:
    return AppState(config, "Baseline example", results=runs, n_paths=10)


def _cleared(run: ScenarioResult, keys: set[str]) -> ScenarioResult:
    outputs = tuple(
        replace(o, value=None, check_month=None, check_date=None, after_end=False)
        if o.key in keys
        else o
        for o in run.outputs
    )
    return replace(run, outputs=outputs)


def _without_new_home(run: ScenarioResult) -> ScenarioResult:
    return _cleared(run, {"home_budget_1", "home_budget_2", "home_budget_3"})


def _without_housing(run: ScenarioResult) -> ScenarioResult:
    return _cleared(
        run,
        {
            "ltv_within_threshold_pct",
            "remortgage_payment_p50",
            "home_budget_1",
            "home_budget_2",
            "home_budget_3",
        },
    )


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
    budget = next(o for o in runs[0].outputs if o.key == "home_budget_1")

    assert budget.check_month == 72
    assert budget.check_date == "Jan 2036"
    assert budget.label == "Next-home budget in Jan 2036"


def test_formatting() -> None:
    """Check compact money and two-decimal rates."""
    assert charts.short_money(950) == "£950"
    assert charts.short_money(892_400) == "£892k"
    assert charts.short_money(1_380_000) == "£1.38m"
    assert charts.short_money(2_000_000) == "£2m"
    assert charts.short_money(-5_000) == "-£5k"
    assert charts.percent(3.5) == "3.50%"


def test_wealth_chart_spans_p10_to_p90(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check each range bar, median marker, and color."""
    rows = charts.series_of(_state(config, runs))
    axes = charts.wealth_chart(rows, 10.0).axes[0]

    for row, bar, marker in zip(rows, axes.patches, axes.lines, strict=True):
        assert bar.get_x() == row.value("end_wealth_p10")
        assert bar.get_x() + bar.get_width() == row.value("end_wealth_p90")
        assert to_hex(bar.get_facecolor()) == row.color
        assert list(marker.get_xdata()) == [row.value("end_wealth_p50")] * 2
    assert "£" in axes.get_xlabel()


def test_split_chart_stacks_and_hatches_pension(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check the stacked liquid savings and hatched pension bars."""
    rows = charts.series_of(_state(config, runs))
    patches = charts.split_chart(rows, 5.0).axes[0].patches

    for row, liquid, pension in zip(rows, patches[::2], patches[1::2], strict=True):
        assert liquid.get_width() == row.value("end_liquid") and liquid.get_hatch() is None
        assert pension.get_x() == row.value("end_liquid")
        assert pension.get_width() == row.value("end_pension") and pension.get_hatch()
        assert to_hex(pension.get_facecolor()) == row.color


def test_house_chart_shows_months_and_target(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check calendar-month ticks, the target band, and the mixed-basis axis."""
    rows = charts.series_of(_state(config, runs))
    axes = charts.house_chart(rows, (700_000, 800_000), 5.0).axes[0]

    assert [t.get_text() for t in axes.get_xticklabels()] == ["Jan 2036", "Jan 2037", "Jan 2039"]
    budget_lines = axes.lines[::2]
    price_lines = axes.lines[1::2]
    assert [to_hex(line.get_color()) for line in budget_lines] == [row.color for row in rows]
    assert [to_hex(line.get_color()) for line in price_lines] == [row.color for row in rows]
    assert all(line.get_linestyle() == "--" for line in price_lines)
    band = next(p for p in axes.patches if p.get_gid() == "target")
    assert band.get_y() == 700_000 and band.get_height() == 100_000
    assert "check month" in axes.get_ylabel()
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
    rows = [_with(row, low_cash_pct=4.5) for row in charts.series_of(_state(config, runs))]
    figure = charts.rate_chart(rows, "low_cash_pct", "Paths with cash stress (%)", 5.0)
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
        await user.should_see(BUDGET_NOTE)
        await user.should_see("Pension after tax (hatched)")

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
        await user.should_see(f"{runs[0].name} reaches your £0 target")
        assert state.display_settings[charts.TARGET_KEY] == [0.0, 100_000.0]

    _visit(state, check)


@pytest.mark.slow
def test_missing_housing_shows_empty_states(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check the empty states when some or all scenarios lack New home or remortgaging."""
    no_home = tuple(_without_new_home(run) for run in runs)
    bare = tuple(_without_housing(run) for run in runs)

    async def some(user: User, shell: Shell) -> None:
        await user.should_see(f"No New home event in {no_home[0].name}.")
        user.find(marker="target-apply")

    async def remortgage_without_home(user: User, shell: Shell) -> None:
        await user.should_see("No next-home budget to show")
        await user.should_see("Add a New home event to a scenario to see this.")
        remortgage = next(iter(user.find(marker="chart:remortgage").elements))
        images = [e for e in remortgage.descendants() if e.tag == "img"]
        assert images and images[0].props["src"].startswith("data:image/png")
        await user.should_not_see("No remortgage results to show")

    async def none(user: User, shell: Shell) -> None:
        await user.should_see("No next-home budget to show")
        await user.should_see("No remortgage results to show")
        await user.should_see("Add a New home event to a scenario to see this.")
        await user.should_see("Turn remortgaging on for the current home to see this.")

    _visit(_state(config, (no_home[0], *runs[1:])), some)
    _visit(_state(config, no_home), remortgage_without_home)
    _visit(_state(config, bare), none)


@pytest.mark.slow
def test_identical_charts_fold(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check that charts shared by every scenario fold and keep their takeaway."""
    twin = replace(runs[1], outputs=runs[0].outputs)

    def note(user: User, key: str) -> str:
        return next(iter(user.find(kind=ui.label, marker=f"fold-note:chart-{key}").elements)).text

    async def same(user: User, shell: Shell) -> None:
        assert "savings" in note(user, "split")
        assert "price, typically" in note(user, "house")
        assert "could not buy" in note(user, "house")
        assert "a month afterwards (in future pounds)" in note(user, "remortgage")
        assert note(user, "low-cash").endswith("at any point")
        with user.client:
            next(iter(user.find(kind=ui.number, marker="target-low").elements)).set_value(0)
        user.find(marker="target-apply").click()
        assert "Reaches your £0 target" in note(user, "house")

    async def unfolded(user: User, shell: Shell) -> None:
        await user.should_see(marker="chart:house")
        await user.should_not_see(marker="fold:chart-house")

    _visit(_state(config, (runs[0], twin)), same)
    _visit(_state(config, runs[:1]), unfolded)
    other = tuple(
        replace(o, value=50.5) if o.key == "could_not_buy_pct" else o for o in twin.outputs
    )
    _visit(_state(config, (runs[0], replace(twin, outputs=other))), unfolded)
