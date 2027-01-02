"""Tests for the plainer wording of results and inputs."""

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
from app.inputs.fields import FIELDS, SURPRISES, VARIATION_NOTE
from app.inputs.form import Form
from app.layout import Shell
from app.outputs import BUDGET_NOTE, GROUP_NOTES, Group, group_heading
from app.results import charts, compare
from app.results.charts import Series
from app.results.table import row_label
from app.run import SIZES
from app.state import AppState
from app.storage import results_csv
from household_planner.calendar import Calendar, CalendarMonth
from household_planner.config import ConfigSet, Override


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


def _form(value: Any, check: Callable[[User, Form], None]) -> None:
    forms: list[Form] = []

    async def visit() -> None:
        def page() -> None:
            forms.append(Form(value, Calendar(CalendarMonth(2030, 1))))

        async with user_simulation(page) as user:
            await user.open("/")
            with user:
                check(user, forms[-1])

    asyncio.run(visit())


def _texts(element: ui.element) -> list[str]:
    return [child.text for child in element.descendants() if isinstance(child, ui.label)]


def test_outputs_are_grouped_by_question(runs: tuple[ScenarioResult, ...]) -> None:
    """Check the order, labels, and group headings of the outputs."""
    outputs = runs[0].outputs
    assert [o.label for o in outputs[:6]] == [
        "Total wealth",
        "Accessible savings",
        "Pension after tax",
        "Home equity",
        "Unpaid balance (taken off total wealth)",
        "Child savings (not in total wealth)",
    ]
    swing = [o.label for o in outputs if o.group is Group.SWING]
    assert swing == ["Pessimistic (10th percentile)", "Optimistic (90th percentile)"]
    assert [o.group for o in outputs] == sorted((o.group for o in outputs), key=list(Group).index)
    headings = {o.group: group_heading(o) for o in outputs}
    assert headings[Group.TYPICAL] == ("Typical outcome in Dec 2034", "median, today's money")
    assert headings[Group.PENSION_PERSON][0] == "Typical pension after tax by person"
    assert headings[Group.SAVINGS_ACCOUNT][0] == "Typical savings, by account"
    assert headings[Group.WEALTH_PERSON][0] == "Typical wealth by person"
    assert headings[Group.SWING][0] == "How far total wealth could swing"
    assert headings[Group.HOUSING][0] == "Typical housing costs and budget"
    assert headings[Group.RISKS] == ("Risks and chances", "share of simulated futures")
    payment = next(o for o in outputs if o.key == "remortgage_payment_p50")
    assert payment.group is Group.HOUSING and payment.label.endswith("(in future pounds)")


def test_labels_come_from_the_config_of_the_run(config: ConfigSet) -> None:
    """Check that dates and thresholds follow the config that was simulated."""
    household = config.household
    override = Override("emergency_fund.cash_stress_threshold_gbp", 4500.0)
    first, second = household.scenarios[:2]
    changed = replace(
        config,
        household=replace(
            household,
            start_month="2031-03",
            scenarios=(replace(first, overrides=(override,)), second),
        ),
        market=replace(config.market, ltv_report_threshold=0.8),
    )
    one, two = run_scenarios(changed, n_paths=5)
    a = {o.key: o for o in one.outputs}
    b = {o.key: o for o in two.outputs}

    assert a["end_wealth_p50"].period == ("Mar 2031", "Feb 2036")
    assert a["low_cash_pct"].label == "Chance cash runs below £4,500 at some point"
    assert b["low_cash_pct"].label == "Chance cash runs below £3,000 at some point"
    assert "80.00%" in a["ltv_within_threshold_pct"].label
    assert "warning level" in row_label([a["low_cash_pct"], b["low_cash_pct"]], 0)


def test_results_page_wording(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check the header, the notes, the mobile summary, and the chart topics."""
    state = _state(config, runs)

    async def check(user: User, shell: Shell) -> None:
        await user.should_see(f"Comparing {len(runs)} scenarios from Jan 2030 to Dec 2034")
        note = next(iter(user.find("Based on 10 simulated futures per scenario").elements))
        assert note.props["title"] == f"Seed {state.seed}"
        await user.should_see(compare.color_note(runs[0].name))
        for explanation in (*GROUP_NOTES.values(), compare.RATE_NOTE):
            if explanation not in (BUDGET_NOTE, GROUP_NOTES[Group.UNPAID]):
                await user.should_see(explanation)
        await user.should_see("Next-home budget checks after the simulation ends")
        card = next(iter(user.find(marker=f"card:{runs[1].name}").elements))
        texts = _texts(card)
        assert "Pessimistic (10th percentile)" in texts
        assert "Show all results" in texts
        assert compare.RATE_NOTE in texts
        for topic in (
            "Wealth in Dec 2034",
            "Where the wealth sits",
            "First remortgage",
            "Running low on cash",
        ):
            await user.should_see(topic)
        page = " ".join(_texts(shell.results))
        for word in ("paths", "nominal", "Nominal", "LTV"):
            assert word not in page

    _visit(state, check)


def test_chart_titles_follow_the_reference(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that choosing another reference retitles the charts."""
    state = _state(config, runs)
    rows = charts.series_of(state)

    async def check(user: User, shell: Shell) -> None:
        await user.should_see(charts.wealth_title(rows, runs[0].name))
        picker = next(iter(user.find(kind=ui.select, marker="reference").elements))
        with user.client:
            picker.set_value(runs[1].name)
        await user.should_see(charts.wealth_title(rows, runs[1].name))
        await user.should_see(charts.split_title(rows, runs[1].name))
        await user.should_see(charts.remortgage_title(rows, runs[1].name))

    _visit(state, check)


def test_wealth_titles(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check the wealth comparison, the pessimistic caveat, and a single scenario."""
    a, b = charts.series_of(_state(config, runs))[:2]
    a = _with(a, end_wealth_p50=800_000, end_wealth_p10=500_000)
    b = _with(b, end_wealth_p50=700_000, end_wealth_p10=400_000)

    assert charts.wealth_title([a, b], a.name) == f"{a.name} typically ends £100k ahead of {b.name}"
    assert charts.wealth_title([a, b], b.name) == f"{b.name} typically ends £100k behind {a.name}"
    safer = _with(b, end_wealth_p10=600_000)
    assert charts.wealth_title([a, safer], a.name).endswith(
        f", but {b.name} holds up better in a pessimistic future"
    )
    assert charts.wealth_title([a], a.name) == f"{a.name} typically ends with £800k"


def test_other_chart_titles(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check the savings, next-home, remortgage, and low-cash titles."""
    longer = tuple(run_scenarios(config, n_paths=10, months=120))
    a, b = charts.series_of(_state(config, longer))[:2]
    a = _with(
        a,
        end_liquid=300_000,
        low_cash_pct=1.0,
        ltv_within_threshold_pct=80,
        home_budget_1=600_000,
        home_budget_2=800_000,
        home_budget_3=900_000,
    )
    b = _with(
        b,
        end_liquid=200_000,
        low_cash_pct=4.2,
        ltv_within_threshold_pct=90,
        home_budget_1=500_000,
        home_budget_2=600_000,
        home_budget_3=850_000,
    )
    pair = [a, b]

    assert charts.split_title(pair, a.name) == (
        f"{a.name} typically holds £100k more accessible savings than {b.name}"
    )
    unset = charts.house_title(pair, a.name, None)
    price = a.outputs["home_price_3"]
    asked = charts.short_money(float(price.value or 0))
    assert asked in unset
    assert "Jan 2039" in unset
    assert f"{a.name} has a next-home budget £100k higher than {b.name} in Jan 2036" in unset
    assert charts.house_title(pair, a.name, (750_000, 850_000)) == (
        f"{a.name} reaches your £750k target by Jan 2037, before {b.name}"
    )
    assert charts.house_title(pair, b.name, (750_000, 850_000)).endswith(f"after {a.name}")
    threshold = charts.percent(a.outputs["ltv_within_threshold_pct"].threshold or 0)
    assert charts.remortgage_title(pair, a.name) == (
        f"{a.name} has an 80.00% chance of a loan-to-value at or below {threshold}, "
        f"against 90.00% for {b.name}"
    )
    assert charts.stress_title(pair, a.name) == (
        f"{b.name} is more likely to run low on cash than {a.name} (4.20% against 1.00%)"
    )
    calm = [_with(a, low_cash_pct=0), _with(b, low_cash_pct=0)]
    assert charts.stress_title(calm, a.name) == "No scenario runs low on cash"

    for title in (
        charts.split_title([a], a.name),
        charts.house_title([a], a.name, None),
        charts.house_title([a], a.name, (750_000, 850_000)),
        charts.remortgage_title([a], a.name),
        charts.stress_title([a], a.name),
    ):
        assert title.startswith(a.name) and "against" not in title


def test_axis_labels(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check that axis labels use the same words."""
    rows = charts.series_of(_state(config, runs))
    wealth = charts.wealth_chart(rows, 9.0).axes[0]
    split = charts.split_chart(rows, 9.0).axes[0]

    assert wealth.get_xlabel() == "Total wealth in Dec 2034 (£, today's money)"
    assert split.get_xlabel() == "Typical balance in Dec 2034 (£, today's money)"
    assert any(" savings · " in t.get_text() for t in split.texts)
    assert all("simulated futures" in label for label in SIZES.values())


def test_input_labels_and_groups() -> None:
    """Check the renamed input labels and groups."""
    definitions = [d for entries in FIELDS.values() for d in entries.values()]
    labels = {d.label for d in definitions}
    groups = {d.group for d in definitions}
    choices = {label for d in definitions for _, label in d.choices}

    assert {"Emergency cash", "Person", "Paydown limit", "Loan-to-value level to report"} <= labels
    assert {"Share awards (RSUs)"} <= groups
    assert "Salary growth, bonus, and RSUs" in choices
    for entries in FIELDS.values():
        for name, definition in entries.items():
            assert "spread" not in definition.label.lower()
            assert "LTV" not in definition.label + definition.unit
            if "_std" in name:
                assert definition.variation and "variation" in definition.label


def test_form_hides_empty_units_and_nests_surprises(config: ConfigSet) -> None:
    """Check hidden units, the variation note, and the collapsed spending subgroup."""

    def check(user: User, form: Form) -> None:
        texts = _texts(user.client.layout)
        assert " (text)" not in texts and " (calendar month)" not in texts
        assert VARIATION_NOTE in texts
        parent, controls = form._group_elements["Monthly spending"]
        child, nested = form._group_elements[SURPRISES]
        assert child in parent.descendants()
        assert "open" not in child.props
        assert len(nested) == 4 and all(c in controls for c in nested)

    _form(config.household.household, check)


def test_home_value_growth_is_a_percentage(
    config: ConfigSet, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that growth shows as a percentage and is stored as a factor."""

    def check(user: User, form: Form) -> None:
        widget = next(iter(user.find(kind=ui.input, marker="home_value_growth_mean").elements))
        assert widget.value == "1.50"
        assert form.value == config.market
        widget.set_value("2.25")
        assert form.value.home_value_growth_mean == 1.0225
        widget.set_value("-1")
        assert form.value.home_value_growth_mean == 0.99

    monkeypatch.setattr("app.inputs.fields.UNUSED_MARKET_FIELDS", frozenset())
    _form(config.market, check)


def test_csv_keeps_the_group_context(runs: tuple[ScenarioResult, ...]) -> None:
    """Check that each exported result names its group."""
    rows = {row["output"]: row for row in csv.DictReader(io.StringIO(results_csv(runs[:1])))}

    assert rows["end_wealth_p50"]["group"] == "Typical outcome in Dec 2034 (median, today's money)"
    assert rows["end_wealth_p10"]["group"] == "How far total wealth could swing (today's money)"
    assert rows["remortgage_payment_p50"]["group"] == "Typical housing costs and budget (median)"
    assert rows["low_cash_pct"]["group"] == "Risks and chances (share of simulated futures)"
