"""Tests for inspecting one scenario and exporting the person and savings rows."""

import asyncio
import csv
import io
import re
from collections.abc import Awaitable, Callable

import pytest

pytest.importorskip("nicegui")

from nicegui import ui
from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import ScenarioResult, load_inputs, run_scenarios
from app.layout import Shell
from app.outputs import (
    PENSION_PERSON_NOTE,
    SAVINGS_ACCOUNT_NOTE,
    SAVINGS_CASH,
    SAVINGS_ISA,
    SAVINGS_OTHER,
    WEALTH_PERSON_NOTE,
    Group,
    member_output_key,
)
from app.results import compare, inspect
from app.results.table import format_value, share_note
from app.state import AppState
from app.storage import results_csv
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
    """Return a state that already holds results."""
    return AppState(config, "Baseline example", results=runs, n_paths=10)


def _visit(state: AppState, check: Callable[[User, Shell], Awaitable[None]]) -> None:
    """Open the shell in a simulated browser and run a check."""
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check(user, shells[-1])

    asyncio.run(visit())


def _texts(element: ui.element) -> list[str]:
    """Return the text of every element inside a container."""
    return [child.text for child in element.descendants() if hasattr(child, "text")]


def _shown_keys(run: ScenarioResult) -> tuple[str, ...]:
    """Return the output keys a results view shows for this run."""
    return tuple(
        output.key
        for output in run.outputs
        if (
            not output.key.startswith(("home_budget_", "home_price_"))
            or output.value is not None
            or output.after_end
        )
    )


def test_csv_includes_person_and_account_rows(runs: tuple[ScenarioResult, ...]) -> None:
    """Check that the export holds every shown row, including the savings-share note."""
    rows = list(csv.DictReader(io.StringIO(results_csv(runs))))
    by_run = {(row["scenario"], row["output"]): row for row in rows}

    for run in runs:
        exported = [row["output"] for row in rows if row["scenario"] == run.name]
        assert exported == list(_shown_keys(run))
        for output in run.outputs:
            if output.key not in exported:
                continue
            row = by_run[run.name, output.key]
            assert row["label"] == output.label
            if output.value is None:
                assert row["value"] == ""
            else:
                assert float(row["value"]) == output.value
            if output.share_of_wealth is None:
                assert row["share_of_wealth_pct"] == ""
            else:
                assert row["share_of_wealth_pct"] == f"{output.share_of_wealth:.2f}"

    first = runs[0]
    assert by_run[first.name, member_output_key("primary", "pension")]["label"] == (
        "Primary earner: pension after tax"
    )
    assert by_run[first.name, SAVINGS_CASH]["label"] == "Emergency cash"
    assert by_run[first.name, SAVINGS_ISA]["label"] == "ISA"
    assert by_run[first.name, SAVINGS_OTHER]["label"] == "Other savings"
    share = next(
        output
        for output in first.outputs
        if output.key == member_output_key("primary", "savings_share")
    )
    assert share.share_of_wealth is not None
    assert by_run[first.name, share.key]["share_of_wealth_pct"] == f"{share.share_of_wealth:.2f}"


def test_inspect_shows_person_rows_and_reference_differences(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that inspecting a scenario shows the new rows and existing differences."""
    state = _state(config, runs)
    other = runs[1]
    pension = next(
        output for output in other.outputs if output.key == member_output_key("primary", "pension")
    )
    base_pension = next(
        output
        for output in runs[0].outputs
        if output.key == member_output_key("primary", "pension")
    )
    gap = compare.format_difference(pension, compare.difference(pension, base_pension))

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("Select a scenario to inspect it.")
        user.find(marker=f"inspect:{other.name}").click()
        await user.should_see("Back to comparison")
        await user.should_see(other.name)
        await user.should_see(f"Differences are against {runs[0].name}.")
        await user.should_see("Typical pension after tax by person")
        await user.should_see("Typical savings, by account")
        await user.should_see("Typical wealth by person")
        await user.should_see("Primary earner: pension after tax")
        await user.should_see("Partner: pension added after tax")
        await user.should_see("Emergency cash")
        await user.should_see("ISA")
        await user.should_see("Other savings")
        await user.should_see("Primary earner: wealth")
        await user.should_see("Partner: share of savings")
        await user.should_see("Partner: wealth added")
        await user.should_see(PENSION_PERSON_NOTE)
        await user.should_see(SAVINGS_ACCOUNT_NOTE)
        await user.should_see(WEALTH_PERSON_NOTE)
        await user.should_see(format_value(pension))
        await user.should_see(gap)
        share = next(
            output
            for output in other.outputs
            if output.key == member_output_key("primary", "savings_share")
        )
        note = share_note(share)
        assert note is not None
        await user.should_see(note)
        view = next(iter(user.find(marker="inspect").elements))
        texts = _texts(view)
        assert "Typical outcome in Dec 2034" in texts
        assert "How far total wealth could swing" in texts
        assert "Side by side" not in texts
        page = " ".join(texts)
        assert page.index("Typical outcome in Dec 2034") < page.index(
            "Typical pension after tax by person"
        )
        assert page.index("Typical pension after tax by person") < page.index(
            "Typical savings, by account"
        )
        assert page.index("Typical savings, by account") < page.index("Typical wealth by person")
        headings = {output.group: True for output in other.outputs}
        assert Group.PENSION_PERSON in headings
        assert inspect.current(shell) is other

        user.find(marker="inspect-back").click()
        await user.should_see("Side by side")
        await user.should_not_see("Back to comparison")
        assert inspect.current(shell) is None

        user.find(marker=f"inspect-card:{other.name}").click()
        await user.should_see("Back to comparison")
        assert inspect.current(shell) is other

    _visit(state, check)


def test_inspecting_the_reference_has_no_differences(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that the reference scenario is inspected without differences."""
    state = _state(config, runs)

    async def check(user: User, shell: Shell) -> None:
        user.find(marker=f"inspect:{runs[0].name}").click()
        await user.should_see("This is the reference scenario.")
        view = next(iter(user.find(marker="inspect").elements))
        deltas = [text for text in _texts(view) if text.startswith(("+", "−"))]
        assert deltas == []
        await user.should_see("Primary earner: pension after tax")
        assert inspect.current(shell) is runs[0]

    _visit(state, check)


def test_changing_the_reference_updates_inspect_differences(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that inspect differences follow the chosen reference."""
    state = _state(config, runs)
    inspected = runs[0]
    pension = next(
        output
        for output in inspected.outputs
        if output.key == member_output_key("primary", "pension")
    )
    new_base = next(
        output
        for output in runs[1].outputs
        if output.key == member_output_key("primary", "pension")
    )
    gap = compare.format_difference(pension, compare.difference(pension, new_base))

    async def check(user: User, shell: Shell) -> None:
        user.find(marker=f"inspect:{inspected.name}").click()
        picker = next(iter(user.find(ui.select, marker="reference").elements))
        with user.client:
            picker.set_value(runs[1].name)
        await user.should_see(f"Differences are against {runs[1].name}.")
        await user.should_see(gap)
        assert inspect.current(shell) is inspected

    _visit(state, check)


def test_edit_inputs_opens_the_inspected_scenario(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that Edit inputs selects the inspected scenario."""
    state = _state(config, runs)

    async def check(user: User, shell: Shell) -> None:
        user.find(marker=f"inspect:{runs[1].name}").click()
        user.find(marker="inspect-edit").click()
        assert state.selected == runs[1].name
        await user.should_see("Back to comparison")

    _visit(state, check)


def test_opening_inspect_asks_to_show_the_heading(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check that opening a scenario asks the page to bring the inspect heading into view."""
    state = _state(config, runs)
    scripts: list[str] = []

    async def check(user: User, shell: Shell) -> None:
        user.javascript_rules[re.compile(r"[\s\S]*\.hp-inspect")] = lambda match: scripts.append(
            match.string
        )
        user.find(marker=f"inspect:{runs[1].name}").click()
        await user.should_see("Back to comparison")
        await asyncio.sleep(0.2)
        assert scripts
        assert "window.scrollTo" in scripts[-1]
        assert ".hp-top" in scripts[-1]
        scripts.clear()
        user.find(marker="inspect-back").click()
        await user.should_see("Side by side")
        user.find(marker=f"inspect-card:{runs[1].name}").click()
        await user.should_see("Back to comparison")
        await asyncio.sleep(0.2)
        assert scripts
        assert ".hp-inspect" in scripts[-1]

    _visit(state, check)


def test_one_scenario_can_be_inspected(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check that a single result still opens its person and savings rows."""
    state = _state(config, runs[:1])

    async def check(user: User, shell: Shell) -> None:
        user.find(marker=f"inspect:{runs[0].name}").click()
        await user.should_see("This is the reference scenario.")
        await user.should_see("Primary earner: pension after tax")
        await user.should_see("Emergency cash")
        await user.should_see("Primary earner: wealth")
        await user.should_see("Partner: share of savings")

    _visit(state, check)


def test_inspect_shows_the_paired_gap(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check that inspect repeats the typical paired gap and its range."""
    state = _state(config, runs)
    gap = compare.paired_gap(runs[2], runs[0])
    assert gap is not None

    async def check(user: User, shell: Shell) -> None:
        user.find(marker=f"inspect:{runs[2].name}").click()
        await user.should_see(compare.gap_sentence(gap))
        await user.should_see(marker=f"inspect-gap:{runs[2].name}")
        await user.should_see("Total wealth in today's money, compared future by future.")
        await user.should_see("The gap can differ from the difference below.")

    _visit(state, check)
