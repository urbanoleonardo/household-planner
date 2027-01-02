"""Tests for results of any simulation period."""

import asyncio
import csv
import io
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

import pytest

pytest.importorskip("nicegui")

from nicegui import ui
from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import ScenarioResult, load_inputs, run_scenarios
from app.layout import Shell
from app.outputs import AFTER_END, describe_outputs
from app.results import charts
from app.state import AppState
from app.storage import results_csv
from household_planner.calendar import CalendarMonth, SimulationPeriod
from household_planner.config import ConfigSet, Override
from household_planner.events.scenario import ResolvedScenario, resolve_scenarios


@pytest.fixture(scope="module")
def config() -> ConfigSet:
    """Return the synthetic example inputs."""
    return load_inputs()


@pytest.fixture(scope="module")
def runs(config: ConfigSet) -> tuple[ScenarioResult, ...]:
    """Return a small run of two synthetic scenarios."""
    names = [s.name for s in config.household.scenarios[:2]]
    return tuple(run_scenarios(config, names, n_paths=5))


@pytest.fixture(scope="module")
def long_config(config: ConfigSet) -> ConfigSet:
    """Return the example on a 10-year horizon, so the New home falls inside the run."""
    return replace(config, household=replace(config.household, simulation_months=120))


@pytest.fixture(scope="module")
def long_runs(long_config: ConfigSet) -> tuple[ScenarioResult, ...]:
    """Return a 10-year run of two synthetic scenarios."""
    names = [s.name for s in long_config.household.scenarios[:2]]
    return tuple(run_scenarios(long_config, names, n_paths=5))


def _shortened(
    config: ConfigSet, run: ScenarioResult, months: int, monkeypatch: pytest.MonkeyPatch
) -> ScenarioResult:
    """Return a run as if it had stopped after `months`, emptying later housing outputs."""
    scenario = next(s for s in resolve_scenarios(config.household) if s.name == run.name)
    view = ResolvedScenario.view
    housing = next(e for e in view(scenario, 120).events if e.type == "new_home")
    remortgage = scenario.household.mortgage.remortgage
    when = {}
    if remortgage is not None:
        when = {
            "ltv_within_threshold_pct": remortgage.fixed_until,
            "remortgage_payment_p50": remortgage.fixed_until,
        }
    checks = tuple(sorted((*housing.config.earlier_checks, housing.timing.start)))
    when |= dict(zip(("home_budget_1", "home_budget_2", "home_budget_3"), checks, strict=False))
    result = replace(
        run.result,
        monthly=None,
        **{key: None for key, month in when.items() if month >= months},
    )
    with monkeypatch.context() as patch:
        patch.setattr(ResolvedScenario, "view", lambda self, horizon: view(self, 120))
        outputs = describe_outputs(result, scenario, config.market, months)
    return ScenarioResult(result, outputs, SimulationPeriod(scenario.calendar.start, months))


def _visit(state: AppState, check: Callable[[User, Shell], Awaitable[None]]) -> None:
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check(user, shells[-1])

    asyncio.run(visit())


def _state(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> AppState:
    return AppState(config, "Baseline example", results=runs, ran_with=config, n_paths=5)


def _texts(user: User, marker: str) -> list[str]:
    element = next(iter(user.find(marker=marker).elements))
    return [child.text for child in element.descendants() if isinstance(child, ui.label)]


def test_results_record_their_period(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check that a result records the start and last month of its run."""
    assert runs[0].period == SimulationPeriod(CalendarMonth(2030, 1), 60)
    (longer,) = run_scenarios(config, [runs[0].name], n_paths=2, months=150)
    assert longer.period.end == CalendarMonth(2042, 6)


def test_header_keeps_the_period_of_out_of_date_results(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that editing the period leaves the header on the run's period."""
    state = _state(config, runs)
    state.config = replace(
        config, household=replace(config.household, start_month="2035-01", simulation_months=240)
    )
    assert state.stale

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("Comparing 2 scenarios from Jan 2030 to Dec 2034")
        await user.should_see("Wealth in Dec 2034")

    _visit(state, check)


def test_csv_identifies_the_period(runs: tuple[ScenarioResult, ...]) -> None:
    """Check that every exported row names the run's period."""
    rows = list(csv.DictReader(io.StringIO(results_csv(runs))))
    assert {(row["start_month"], row["end_month"]) for row in rows} == {("2030-01", "2034-12")}


def test_outputs_after_the_end_are_marked(
    long_config: ConfigSet,
    long_runs: tuple[ScenarioResult, ...],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Check that only housing outputs after the end are marked."""
    short = _shortened(long_config, long_runs[0], 80, monkeypatch)
    late = {o.key for o in short.outputs if o.after_end}
    assert late == {"home_budget_2", "home_budget_3", "home_price_2", "home_price_3"}
    assert not any(o.after_end for o in long_runs[0].outputs)


def test_remortgage_without_budget_checks(
    config: ConfigSet, runs: tuple[ScenarioResult, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check a run whose remortgage happens and whose budget checks fall after the end."""
    short = tuple(_shortened(config, run, 60, monkeypatch) for run in runs)

    async def check(user: User, shell: Shell) -> None:
        await user.should_not_see(marker="chart:house")
        late = "Next-home budget checks after the simulation ends"
        await user.should_see(f"{late}: Jan 2036, Jan 2037, Jan 2039 for every scenario.")
        remortgage = _texts(user, "chart:remortgage")
        assert "No remortgage results to show" not in remortgage
        user.find(marker=f"more:{runs[0].name}").click()
        assert AFTER_END not in _texts(user, f"card:{runs[0].name}")
        await user.should_not_see("Next-home budget in Jan 2036")
        user.find(marker=f"inspect:{runs[0].name}").click()
        await user.should_see("Back to comparison")
        assert any(late in t for t in _texts(user, "inspect"))

    _visit(_state(config, short), check)


def test_budget_checks_without_remortgage(
    config: ConfigSet, runs: tuple[ScenarioResult, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check a run with budget checks and a remortgage after the end."""
    household = config.household
    events = tuple(
        replace(
            e,
            timing=replace(e.timing, start=36),
            config=replace(e.config, earlier_checks=(12, 24)),
        )
        if e.type == "new_home"
        else e
        for e in household.shared_events
    )
    remortgage = household.household.mortgage.remortgage
    mortgage = household.household.mortgage
    if remortgage is not None:
        mortgage = replace(mortgage, remortgage=replace(remortgage, fixed_until=110))
    moved = replace(
        config,
        household=replace(
            household,
            shared_events=events,
            household=replace(household.household, mortgage=mortgage),
        ),
    )
    short = tuple(_shortened(moved, run, 30, monkeypatch) for run in runs)

    async def check(user: User, shell: Shell) -> None:
        await user.should_not_see(marker="chart:remortgage")
        await user.should_see("first remortgage falls after the simulation ends")
        await user.should_see("Jan 2033 for every scenario")

    _visit(_state(moved, short), check)


@pytest.mark.parametrize(("months", "checks"), [(80, 1), (90, 2)])
def test_house_chart_with_fewer_checks(
    long_config: ConfigSet,
    long_runs: tuple[ScenarioResult, ...],
    monkeypatch: pytest.MonkeyPatch,
    months: int,
    checks: int,
) -> None:
    """Check that one or two budget checks render."""
    short = tuple(_shortened(long_config, run, months, monkeypatch) for run in long_runs)
    rows = charts.series_of(_state(long_config, short))
    figure = charts.house_chart(rows, (700_000, 800_000), 5.0)
    figure.draw_without_rendering()
    axes = figure.axes[0]

    assert len(axes.get_xticks()) == checks
    assert all(len(line.get_xdata()) == checks for line in axes.lines)


def test_missing_housing_keeps_its_message(
    config: ConfigSet, runs: tuple[ScenarioResult, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that a scenario without housing is told apart from one after the end."""
    household = config.household
    bare = replace(
        household.scenarios[1],
        remove_events=("home",),
        overrides=(*household.scenarios[1].overrides, Override("mortgage.remortgage", None)),
    )
    mixed = replace(config, household=replace(household, scenarios=(bare,)))
    (without,) = run_scenarios(mixed, n_paths=5)
    without = replace(without, result=replace(without.result, monthly=None))
    short = _shortened(config, runs[0], 12, monkeypatch)

    async def check(user: User, shell: Shell) -> None:
        await user.should_see(f"Jan 2036, Jan 2037, Jan 2039 for {short.name}")
        await user.should_see(f"after the simulation ends in {short.name}.")
        await user.should_not_see(marker="chart:house")
        await user.should_not_see(marker="chart:remortgage")

    _visit(_state(config, (short, without)), check)


def test_partly_late_housing_keeps_its_row(
    config: ConfigSet, runs: tuple[ScenarioResult, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that a row stays when only some scenarios have it after the end."""
    short = _shortened(config, runs[0], 12, monkeypatch)

    async def check(user: User, shell: Shell) -> None:
        await user.should_see(AFTER_END)
        assert any(short.name in t for t in _texts(user, "chart:remortgage"))
        user.find(marker=f"inspect:{runs[0].name}").click()
        await user.should_see("Back to comparison")
        assert any("first remortgage falls after" in t for t in _texts(user, "inspect"))

    full = replace(runs[1], result=replace(runs[1].result, monthly=None))
    _visit(_state(config, (short, full)), check)


def test_remortgage_without_a_new_home(config: ConfigSet) -> None:
    """Check that remortgage results still appear when a scenario has no New home."""
    household = config.household
    scenario = replace(household.scenarios[0], remove_events=("home",))
    moved = replace(config, household=replace(household, scenarios=(scenario,)))
    (run,) = run_scenarios(moved, n_paths=5)

    async def check(user: User, shell: Shell) -> None:
        remortgage = next(iter(user.find(marker="chart:remortgage").elements))
        images = [e for e in remortgage.descendants() if e.tag == "img"]
        assert images and images[0].props["src"].startswith("data:image/png")
        house = " ".join(_texts(user, "chart:house"))
        assert "No next-home budget to show" in house
        assert "Add a New home event to a scenario to see this." in house
        page = " ".join(_texts(user, "chart:house") + _texts(user, "chart:remortgage"))
        assert "housing event" not in page
        await user.should_see("current home's first remortgage")

    _visit(_state(moved, (run,)), check)
    exported = {row["output"]: row for row in csv.DictReader(io.StringIO(results_csv((run,))))}
    assert "home_budget_1" not in exported
    for output in run.outputs:
        if (
            output.key.startswith(("home_budget_", "home_price_"))
            and output.value is None
            and not output.after_end
        ):
            continue
        row = exported[output.key]
        assert row["label"] == output.label
        if output.value is None:
            assert row["value"] == ""
        else:
            assert float(row["value"]) == output.value


def test_budget_checks_are_dated(
    long_config: ConfigSet,
) -> None:
    """Check that one to three budget checks each appear with their dates."""
    config = long_config
    household = config.household
    events = tuple(
        replace(e, config=replace(e.config, earlier_checks=(72,))) if e.type == "new_home" else e
        for e in household.shared_events
    )
    moved = replace(config, household=replace(household, shared_events=events))
    names = [s.name for s in moved.household.scenarios[:2]]
    two = tuple(run_scenarios(moved, names, n_paths=5))
    budgets = [
        o for o in two[0].outputs if o.key.startswith("home_budget_") and o.value is not None
    ]
    assert [o.check_date for o in budgets] == ["Jan 2036", "Jan 2039"]

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("Next-home budget in Jan 2036")
        await user.should_see("Next-home budget in Jan 2039")
        await user.should_not_see("Next-home budget (check 3)")

    _visit(_state(moved, two), check)
    exported = list(csv.DictReader(io.StringIO(results_csv(two))))
    assert {row["output"] for row in exported if row["output"].startswith("home_budget")} == {
        "home_budget_1",
        "home_budget_2",
    }


def test_card_dates_budget_checks_without_a_new_home(long_config: ConfigSet) -> None:
    """Check that a card dates budget checks even when that scenario has no New home."""
    config = long_config
    household = config.household
    first, second = household.scenarios[:2]
    bare = replace(second, remove_events=("home",))
    mixed = replace(config, household=replace(household, scenarios=(first, bare)))
    runs = tuple(run_scenarios(mixed, (first.name, bare.name), n_paths=5))
    dated = [o.label for o in runs[0].outputs if o.key.startswith("home_budget_") and o.check_date]

    async def check(user: User, shell: Shell) -> None:
        user.find(marker=f"more:{bare.name}").click()
        card = next(iter(user.find(marker=f"card:{bare.name}").elements))
        texts = [child.text for child in card.descendants() if isinstance(child, ui.label)]
        for label in dated:
            assert label in texts
        assert not any(text.startswith("Next-home budget (check ") for text in texts)

    _visit(_state(mixed, runs), check)


def test_title_without_a_shared_check(
    long_config: ConfigSet,
    long_runs: tuple[ScenarioResult, ...],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Check that the budget title copes when scenarios share no check."""
    a, b = charts.series_of(_state(long_config, long_runs))

    def only(row: charts.Series, keep: str) -> charts.Series:
        outputs: dict[str, Any] = dict(row.outputs)
        for o in (*row.budgets, *row.prices):
            if o.key != keep:
                outputs[o.key] = replace(o, value=None, after_end=True)
        return replace(row, outputs=outputs)

    title = charts.house_title([only(a, "home_budget_1"), only(b, "home_budget_2")], a.name, None)
    assert title.startswith(f"{a.name} typically has")
