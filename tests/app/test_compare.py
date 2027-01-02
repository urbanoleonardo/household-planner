"""Tests for comparing results against a reference scenario."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace

import numpy as np
import pytest

pytest.importorskip("nicegui")

from nicegui import ui
from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import ScenarioResult, load_inputs, run_scenarios
from app.layout import Shell
from app.outputs import Basis, Group, Output, group_heading, hidden_unpaid
from app.results import compare
from app.state import AppState
from household_planner.comparison import compare_results
from household_planner.config import ConfigSet
from household_planner.result import PerPathResults

MONEY = Output("end_wealth_p50", "Median wealth", Basis.TODAYS_MONEY, 100_000)
RATE = Output("low_cash_pct", "Chance of cash stress", Basis.PERCENTAGE, 10.0)


@pytest.fixture(scope="module")
def config() -> ConfigSet:
    """Return the synthetic example on a 10-year horizon."""
    loaded = load_inputs()
    return replace(loaded, household=replace(loaded.household, simulation_months=120))


@pytest.fixture(scope="module")
def runs(config: ConfigSet) -> tuple[ScenarioResult, ...]:
    """Return a small run of the synthetic examples."""
    return tuple(run_scenarios(config, n_paths=10))


def _gap(base: Output, value: float | None) -> str:
    """Return the formatted difference of a value from a base output."""
    output = replace(base, value=value)
    return compare.format_difference(output, compare.difference(output, base))


def test_money_differences_are_signed_pounds() -> None:
    """Check increases, decreases, and no change in money."""
    assert _gap(MONEY, 112_500) == "+£12,500"
    assert _gap(MONEY, 99_000) == "−£1,000"
    assert _gap(MONEY, 100_000) == "no change"


def test_rate_differences_are_percentage_points() -> None:
    """Check that rate differences use two decimals and are explained."""
    assert _gap(RATE, 12.0) == "+2.00 pp"
    assert _gap(RATE, 7.25) == "−2.75 pp"
    assert _gap(RATE, 10.001) == "no change"
    assert "percentage points (pp)" in compare.RATE_NOTE


def test_empty_outputs_have_no_comparison() -> None:
    """Check that an empty value on either side gives no comparison."""
    empty = replace(MONEY, value=None)

    assert _gap(MONEY, None) == "no comparison"
    assert compare.difference(MONEY, empty) is None
    assert compare.is_better(MONEY, None) is None


def test_different_measures_cannot_be_compared() -> None:
    """Check that mismatched outputs are refused."""
    with pytest.raises(ValueError, match="Cannot compare"):
        compare.difference(MONEY, RATE)


def test_direction_depends_on_the_measure() -> None:
    """Check that more wealth is better and more cash stress is worse."""
    assert compare.is_better(MONEY, 1.0) is True
    assert compare.is_better(MONEY, -1.0) is False
    assert compare.is_better(RATE, 1.0) is False
    assert compare.is_better(RATE, -1.0) is True
    assert compare.is_better(RATE, 0.0) is None
    chance = Output(
        "could_not_buy_pct", "Chance the household could not buy", Basis.PERCENTAGE, 4.0
    )
    assert compare.is_better(chance, 1.0) is False
    assert compare.is_better(chance, -1.0) is True


def _visit(state: AppState, check: Callable[[User, Shell], Awaitable[None]]) -> None:
    """Open the shell in a simulated browser and run a check."""
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check(user, shells[-1])

    asyncio.run(visit())


def _state(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> AppState:
    """Return a state that already holds results."""
    return AppState(config, "Baseline example", results=runs, n_paths=10)


def _texts(element: ui.element) -> list[str]:
    """Return the text of every element inside a container."""
    return [child.text for child in element.descendants() if hasattr(child, "text")]


def test_reference_defaults_to_the_first_result(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check the default reference, the stored choice, and the fallback."""
    state = _state(config, runs)
    assert compare.reference(state) is runs[0]

    compare.set_reference(state, runs[1].name)
    assert compare.reference(state) is runs[1]
    assert state.display_settings[compare.REFERENCE_KEY] == runs[1].name

    with pytest.raises(ValueError, match="No results"):
        compare.set_reference(state, "Missing")

    state.results = (runs[0], runs[2])
    assert compare.reference(state) is runs[0]


def test_picker_changes_the_reference(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check that choosing a reference updates every difference."""
    state = _state(config, runs)

    hidden = hidden_unpaid(o for run in runs for o in run.outputs)

    def expected(base: ScenarioResult) -> list[str]:
        return [
            compare.format_difference(output, compare.difference(output, base_output))
            for base_output, row in zip(
                base.outputs, zip(*(run.outputs for run in runs), strict=True), strict=True
            )
            for run, output in zip(runs, row, strict=True)
            if run is not base and output.key not in hidden
        ]

    def shown(shell: Shell) -> list[str]:
        table = next(e for e in shell.results.descendants() if e.tag == "table")
        return [
            cell.text
            for cell in table.descendants()
            if "hp-delta" in cell.classes and cell.text != "Reference"
        ]

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("Compare against")
        await user.should_see(compare.RATE_NOTE)
        assert shown(shell) == expected(runs[0])

        picker = next(iter(user.find(ui.select, marker="reference").elements))
        with user.client:
            picker.set_value(runs[1].name)
        assert compare.reference(state) is runs[1]
        await user.should_see(compare.color_note(runs[1].name))
        assert shown(shell) == expected(runs[1])

        with user.client:
            shell.refresh_results()
        picker = next(iter(user.find(ui.select, marker="reference").elements))
        assert picker.value == runs[1].name

    _visit(state, check)


def test_mobile_card_expands_to_all_results(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that a card shows the main measures and expands to all of them."""
    state = _state(config, runs)
    run = runs[1]
    hidden = hidden_unpaid(o for r in runs for o in r.outputs)
    visible = [o for o in run.outputs if o.key not in hidden]

    async def check(user: User, shell: Shell) -> None:
        card = next(iter(user.find(marker=f"card:{run.name}").elements))
        main = [o.label for o in visible if o.key in compare.MAIN_MEASURES]
        assert [t for t in _texts(card) if t in {o.label for o in run.outputs}] == main
        headings = {o.group: group_heading(o)[0] for o in visible}
        assert headings[Group.TYPICAL] in _texts(card)

        user.find(marker=f"more:{run.name}").click()
        texts = _texts(card)
        assert all(o.label in texts for o in visible)
        assert all(heading in texts for heading in headings.values())
        assert "Show fewer results" in texts

        user.find(marker=f"more:{run.name}").click()
        assert "Show all results" in _texts(card)
        assert "Optimistic (90th percentile)" not in _texts(card)

    _visit(state, check)


def test_ahead_share_is_rounded_for_a_household() -> None:
    """Check that the paired share stays coarse enough for a household to use."""
    assert compare.format_ahead_share(0, 10_000) == "none of the futures"
    assert compare.format_ahead_share(40, 10_000) == "under 1% of futures"
    assert compare.format_ahead_share(8_237, 10_000) == "about 82% of futures"
    assert compare.format_ahead_share(9_960, 10_000) == "over 99% of futures"
    assert compare.format_ahead_share(10_000, 10_000) == "every future"
    assert "82.37" not in compare.format_ahead_share(8_237, 10_000)


def _invented(template: ScenarioResult, name: str, wealth: np.ndarray) -> ScenarioResult:
    """Return a scenario whose ending total wealth is the given invented values."""
    paths = template.result.per_path
    assert paths is not None
    zeros = np.zeros(len(wealth))
    invented = PerPathResults(
        seed=paths.seed,
        months=paths.months,
        total_wealth=wealth,
        accessible_savings=wealth,
        pension=zeros,
        home_equity=zeros,
        child_savings=zeros,
        low_cash=np.zeros(len(wealth), dtype=bool),
    )
    return replace(template, result=replace(template.result, name=name, per_path=invented))


def test_tiny_shares_are_not_none_or_every(runs: tuple[ScenarioResult, ...]) -> None:
    """Check that 1 win and 49,999 wins out of 50,000 stay distinct from none and every."""
    n_paths = 50_000
    reference = np.full(n_paths, 100.0)
    tiny = reference.copy()
    tiny[0] = 101.0
    almost = reference.copy()
    almost[1:] = 101.0
    base = _invented(runs[0], "Reference", reference)
    rare = _invented(runs[1], "Rare win", tiny)
    nearly = _invented(runs[1], "Nearly always", almost)

    assert compare_results(rare.result, base.result)["total_wealth"].ahead_pct == 0.0
    assert compare_results(nearly.result, base.result)["total_wealth"].ahead_pct == 100.0
    assert compare.ahead_wins(rare, base) == (1, n_paths)
    assert compare.ahead_wins(nearly, base) == (n_paths - 1, n_paths)
    assert compare.format_ahead_share(1, n_paths) == "under 1% of futures"
    assert compare.format_ahead_share(2, n_paths) == "under 1% of futures"
    assert compare.format_ahead_share(n_paths - 2, n_paths) == "over 99% of futures"
    assert compare.format_ahead_share(n_paths - 1, n_paths) == "over 99% of futures"

    rare_sentence = compare.ahead_sentence(rare, base)
    nearly_sentence = compare.ahead_sentence(nearly, base)
    assert "under 1% of futures" in rare_sentence
    assert "Never ahead" not in rare_sentence
    assert "over 99% of futures" in nearly_sentence
    assert "every future" not in nearly_sentence
    assert rare_sentence == "Ahead in under 1% of futures"


def test_synthetic_runs_can_be_paired(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check that the synthetic example scenarios share futures and quote a share."""
    base, other = runs[0], runs[2]
    assert compare.can_pair(other, base)
    counted = compare.ahead_wins(other, base)
    assert counted is not None
    wins, n_paths = counted
    sentence = compare.ahead_sentence(other, base)
    assert sentence == "Never ahead" or compare.format_ahead_share(wins, n_paths) in sentence
    assert "82.37" not in sentence


def test_unpaired_results_say_so(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check that results of different lengths are not given a paired share."""
    (shorter,) = run_scenarios(config, [runs[1].name], n_paths=10, months=12)
    assert not compare.can_pair(shorter, runs[0])
    assert compare.ahead_wins(shorter, runs[0]) is None
    assert compare.ahead_sentence(shorter, runs[0]) == compare.UNPAIRED_NOTE


def test_results_show_how_often_a_scenario_ends_ahead(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that the paired share appears once on the comparison, and on inspect."""
    state = _state(config, runs)
    sentence = compare.ahead_sentence(runs[1], runs[0])

    async def check(user: User, shell: Shell) -> None:
        await user.should_see(f"Compared with {runs[0].name}")
        await user.should_see(compare.LEAD_NOTE)
        await user.should_see(compare.AHEAD_NOTE)
        await user.should_see(sentence)
        assert len(user.find(marker=f"ahead:{runs[1].name}").elements) == 1

        user.find(marker=f"inspect:{runs[1].name}").click()
        await user.should_see(sentence)

    _visit(state, check)


def test_single_scenario_explains_how_to_compare(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check the state with only one result."""
    state = _state(config, runs[:1])

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("Run at least two scenarios to compare them.")
        picker = next(iter(user.find(ui.select, marker="reference").elements))
        assert not picker.enabled
        assert compare.LEAD_NOTE not in _texts(shell.results)

    _visit(state, check)


def test_card_names_a_differing_reference_check_month(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that a card shows the reference's check month when it differs."""
    outputs = tuple(
        replace(o, check_month=60, check_date="Jan 2035", label="Next-home budget in Jan 2035")
        if o.key == "home_budget_1"
        else o
        for o in runs[1].outputs
    )
    state = _state(config, (runs[0], replace(runs[1], outputs=outputs)))
    base_date = next(o.check_date for o in runs[0].outputs if o.key == "home_budget_1")

    async def check(user: User, shell: Shell) -> None:
        card = next(iter(user.find(marker=f"card:{runs[1].name}").elements))
        assert "Next-home budget in Jan 2035" in _texts(card)
        assert f"vs {base_date}" in _texts(card)

    _visit(state, check)


def test_gap_comes_from_the_engine(runs: tuple[ScenarioResult, ...]) -> None:
    """Check that the paired gap is the engine's and reads as signed pounds."""
    expected = compare_results(runs[1].result, runs[0].result)["total_wealth"]
    assert compare.paired_gap(runs[1], runs[0]) == expected
    assert compare.paired_gap(runs[0], runs[0]) is None
    gap = replace(expected, p10=-2_000, p50=0, p90=12_500)
    assert compare.gap_sentence(gap) == ("Typical gap £0\n8 in 10 gaps: −£2,000 to +£12,500")
