"""Tests for the exact monthly values and the table of every month."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace

import pytest

pytest.importorskip("nicegui")

from nicegui import ui
from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app import results
from app.adapter import ScenarioResult, load_inputs, run_scenarios
from app.layout import Shell
from app.results import compare, monthly_table
from app.results.monthly_table import Difference, difference, metric_info, range_ends
from app.state import AppState
from household_planner.calendar import CalendarMonth, SimulationPeriod
from household_planner.config import ConfigSet
from household_planner.monthly import LOW_CASH, WEALTH_METRICS
from household_planner.result import MonthlyMetric, MonthlyRange, MonthlyShare, OutputBasis

MONEY = OutputBasis.TODAYS_MONEY
START = CalendarMonth(2030, 1)


@pytest.fixture(scope="module")
def config() -> ConfigSet:
    """Return the synthetic example inputs."""
    return load_inputs()


@pytest.fixture(scope="module")
def runs(config: ConfigSet) -> tuple[ScenarioResult, ...]:
    """Return a small run of two synthetic examples."""
    return tuple(run_scenarios(config, n_paths=5, months=12))[:2]


def _range(months: int, start: float, basis: OutputBasis = MONEY) -> MonthlyRange:
    """Return a metric that rises by one each month."""
    mid = tuple(start + m for m in range(months))
    return MonthlyRange(
        "wealth", basis, tuple(v - 10 for v in mid), mid, tuple(v + 20 for v in mid)
    )


def _with(run: ScenarioResult, months: int, **metrics: MonthlyMetric) -> ScenarioResult:
    """Return a result carrying the given monthly metrics."""
    return replace(
        run, result=replace(run.result, monthly=metrics), period=SimulationPeriod(START, months)
    )


def _state(config: ConfigSet, runs: tuple[ScenarioResult, ...], months: int = 7) -> AppState:
    """Return a state whose second scenario is £500 above the first."""
    shown = tuple(
        _with(
            run,
            months,
            total_wealth=_range(months, 1_000 + 500 * i),
            spending=_range(months, 300 + 50 * i),
            low_cash_share=MonthlyShare("risks", OutputBasis.SHARE_OF_FUTURES, (2.0 * i,) * months),
        )
        for i, run in enumerate(runs)
    )
    return AppState(config, "Baseline example", results=shown, n_paths=5)


def _visit(
    monkeypatch: pytest.MonkeyPatch,
    state: AppState,
    check: Callable[[User, Shell], Awaitable[None]],
    key: str = "total_wealth",
    on_month: Callable[[int], None] | None = None,
) -> None:
    """Open the shell with the component as its only result section."""
    monkeypatch.setattr(
        results, "SECTIONS", [lambda shell: monthly_table.render(shell, key, on_month=on_month)]
    )
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check(user, shells[-1])

    asyncio.run(visit())


def _one(user: User, marker: str) -> ui.element:
    """Return the element with a marker."""
    return next(iter(user.find(marker=marker).elements))


def _card(user: User, name: str) -> list[str]:
    """Return the text of one scenario's values."""
    return [e.text for e in _one(user, f"month-value:{name}").descendants() if hasattr(e, "text")]


@pytest.mark.parametrize(
    ("key", "tone", "ends"),
    [
        ("total_wealth", "hp-better", "Pessimistic"),
        ("spending", "", "Lower"),
        ("home_value", "", "Pessimistic"),
        ("mortgage_balance", "hp-worse", "Lower"),
        ("mortgage_payment", "hp-worse", "Lower"),
        ("loan_to_value", "hp-worse", "Lower"),
        ("low_cash_share", "hp-worse", "Lower"),
    ],
)
def test_each_metric_is_judged_by_its_kind(key: str, tone: str, ends: str) -> None:
    """Check the color of an increase and the labels of the range ends."""
    info = metric_info(key)

    assert difference(key, info, MONEY, 200, 100).tone == tone
    assert range_ends(info)[0] == f"{ends} (10th percentile)"


def test_differences_follow_the_existing_rounding() -> None:
    """Check rounded pounds, percentage points, and no change."""
    info = metric_info("total_wealth")

    assert difference("k", info, MONEY, 100.6, 100.4) == Difference("+£1", "hp-better")
    assert difference("k", info, MONEY, 100.2, 99.8) == Difference("no change")
    assert difference("k", info, OutputBasis.PERCENTAGE, 12.0, 10.0).text == "+2.00 pp"
    assert difference("k", info, OutputBasis.SHARE_OF_FUTURES, 7.25, 10.0).text == "−2.75 pp"


def test_metrics_have_labels() -> None:
    """Check built-in, given, and fallback labels."""
    assert metric_info("loan_to_value").label == "Loan-to-value"
    assert metric_info("spending", "Outgoings").neutral
    assert metric_info("new_metric").label == "New metric"
    assert len(monthly_table.METRICS) == 14
    assert {*WEALTH_METRICS, LOW_CASH} <= set(monthly_table.METRICS)


def test_any_month_can_be_chosen(
    monkeypatch: pytest.MonkeyPatch, config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check every way of choosing a month and the values it shows."""
    state = _state(config, runs)
    first, second = (run.name for run in runs)
    chosen: list[int] = []

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("Values in Jul 2030")
        assert _card(user, second) == [
            second,
            "£1,506",
            "Typical",
            "+£500",
            "Pessimistic (10th percentile)",
            "£1,496",
            "Optimistic (90th percentile)",
            "£1,526",
        ]
        assert "Reference" in _card(user, first)
        assert "disabled" in _one(user, "month-next").props

        user.find(marker="month-prev").click()
        await user.should_see("Values in Jun 2030")
        user.find(marker="month-field").trigger("change", "2030-02")
        await user.should_see("Values in Feb 2030")
        user.find(marker="month-next").click()
        user.find(marker="month-slider").trigger("input", "0")
        await user.should_see("Values in Jan 2030")
        assert "disabled" in _one(user, "month-prev").props
        assert _one(user, "month-slider").props["aria-valuetext"] == "Jan 2030"
        user.find(marker="months").trigger("click", 3)
        await user.should_see("Values in Apr 2030")
        assert "£1,503" in _card(user, second)
        assert monthly_table.chosen_month(shell) == 3

    _visit(monkeypatch, state, check, on_month=chosen.append)
    assert chosen == [5, 1, 2, 0, 3]


def test_a_month_outside_the_run_is_flagged(
    monkeypatch: pytest.MonkeyPatch, config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that an invalid month keeps the chosen one and says what to enter."""
    state = _state(config, runs)

    async def check(user: User, shell: Shell) -> None:
        for entered in ("2031-01", ""):
            user.find(marker="month-field").trigger("change", entered)
            await user.should_see("Choose a month from Jan 2030 to Jul 2030.")
            assert monthly_table.chosen_month(shell) == 6
        user.find(marker="month-prev").click()
        assert _one(user, "month-problem").text == ""
        assert _one(user, "month-field").props["value"] == "2030-06"

    _visit(monkeypatch, state, check)


def test_changing_the_reference_updates_the_values(
    monkeypatch: pytest.MonkeyPatch, config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that a new reference flips the differences and keeps the chosen month."""
    state = _state(config, runs)
    first, second = (run.name for run in runs)

    async def check(user: User, shell: Shell) -> None:
        user.find(marker="months").trigger("click", 2)
        with user.client:
            _one(user, "reference").set_value(second)
        await user.should_see("Values in Mar 2030")
        await user.should_see(compare.color_note(second))
        assert "−£500" in _card(user, first)
        assert "Reference" in _card(user, second)
        assert "−£500" in _one(user, "months").content

    _visit(monkeypatch, state, check)


def test_spending_and_shares_use_their_own_wording(
    monkeypatch: pytest.MonkeyPatch, config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check the uncolored spending differences and the single share."""
    state = _state(config, runs)
    first, second = (run.name for run in runs)

    async def spending(user: User, shell: Shell) -> None:
        await user.should_see(f"Differences are against {first}.")
        assert "Lower (10th percentile)" in _card(user, second)
        table = _one(user, "months").content
        assert "+£50" in table
        assert "hp-better" not in table and "hp-worse" not in table

    async def share(user: User, shell: Shell) -> None:
        await user.should_see(compare.RATE_NOTE)
        assert _card(user, second) == [second, "2.00%", "Share of simulated futures", "+2.00 pp"]

    _visit(monkeypatch, state, spending, "spending")
    _visit(monkeypatch, state, share, "low_cash_share")


def test_the_table_lists_every_month_of_a_long_run(
    monkeypatch: pytest.MonkeyPatch, config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that 600 months are all listed and can each be chosen."""
    state = _state(config, runs, months=600)

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("Every month (600)")
        table = _one(user, "months").content
        assert table.count("<tr data-row=") == 600
        assert ">Jan 2030<" in table and ">Dec 2079<" in table
        user.find(marker="months").trigger("click", 599)
        await user.should_see("Values in Dec 2079")
        user.find(marker="every-month").trigger("toggle", False)
        with user.client:
            shell.refresh_results()
        assert "open" not in _one(user, "every-month").props

    _visit(monkeypatch, state, check)


def test_one_month_and_one_scenario(
    monkeypatch: pytest.MonkeyPatch, config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check a single scenario over one month."""
    state = _state(config, runs[:1], months=1)

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("Values in Jan 2030")
        await user.should_see("Only one scenario has results")
        await user.should_not_see(marker="month-field")
        assert "Reference" not in _card(user, runs[0].name)

    _visit(monkeypatch, state, check)


def test_missing_values_show_an_empty_state(
    monkeypatch: pytest.MonkeyPatch, config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check results without the metric and a new run starting at its last month."""
    state = _state(config, runs)

    async def check(user: User, shell: Shell) -> None:
        user.find(marker="months").trigger("click", 1)
        state.results = tuple(replace(run) for run in state.results)
        assert monthly_table.chosen_month(shell) == 6
        state.results = tuple(replace(r, result=replace(r.result, monthly=None)) for r in runs)
        with user.client:
            shell.refresh_results()
        await user.should_see(marker="monthly-empty")

    _visit(monkeypatch, state, check)


def test_a_metric_of_the_wrong_length_is_refused(runs: tuple[ScenarioResult, ...]) -> None:
    """Check that a metric must cover the run's period."""
    run = _with(runs[0], 3, total_wealth=_range(2, 100))

    with pytest.raises(ValueError, match="2 months, not 3"):
        monthly_table._metrics((run,), "total_wealth")
