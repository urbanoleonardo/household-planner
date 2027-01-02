"""Tests for opening, editing, and running a rent household in the app."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml

pytest.importorskip("nicegui")

from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import load_inputs, run_scenarios
from app.inputs.validation import check
from app.layout import Shell
from app.results import monthly
from app.state import AppState
from household_planner.config import ConfigSet, RentConfig

RENT = 1_400.0
MORTGAGE_LABELS = (
    "Home value today",
    "Outstanding balance",
    "Interest rate",
    "Remaining term",
    "Monthly payment",
)
HOUSING_RESULTS = (
    "Mortgage balance",
    "Loan-to-value",
    "Monthly mortgage payment after the current home's first remortgage",
    "Chance loan-to-value",
    "First remortgage",
)


def _rent_config(config: ConfigSet | None = None) -> ConfigSet:
    """Return the synthetic example as a rent household."""
    loaded = load_inputs() if config is None else config
    household = replace(loaded.household.household, mortgage=None, rent=RentConfig(RENT))
    return replace(loaded, household=replace(loaded.household, household=household))


def _visit(state: AppState, check_page: Callable[[User, Shell], Awaitable[None]]) -> None:
    """Open the app in a simulated browser and run a check."""
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check_page(user, shells[-1])

    asyncio.run(visit())


def _find(user: User, marker: str) -> Any:
    """Return the element with a marker."""
    return next(iter(user.find(marker=marker).elements))


def _texts(element: Any) -> list[str]:
    """Return the visible text of an element and its descendants."""
    found = [element.text] if getattr(element, "text", None) else []
    for child in getattr(element, "descendants", lambda: ())():
        if getattr(child, "text", None):
            found.append(child.text)
    return found


@pytest.fixture(scope="module")
def mortgage() -> ConfigSet:
    """Return the synthetic mortgage example."""
    return load_inputs()


@pytest.fixture(scope="module")
def rent(mortgage: ConfigSet) -> ConfigSet:
    """Return the synthetic example as a rent household."""
    return _rent_config(mortgage)


def test_rent_folder_loads_without_mortgage_fields(tmp_path: Path, mortgage: ConfigSet) -> None:
    """Check that a rent household folder loads and is valid to run."""
    raw = yaml.safe_load(
        (Path(__file__).resolve().parents[2] / "configs" / "example_household.yaml").read_text(
            encoding="utf-8"
        )
    )
    del raw["mortgage"]
    raw["rent"] = {"monthly_gbp": RENT}
    (tmp_path / "household.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    (tmp_path / "market.yaml").write_text(
        (Path(__file__).resolve().parents[2] / "configs" / "example_market.yaml").read_text(
            encoding="utf-8"
        ),
        encoding="utf-8",
    )

    loaded = load_inputs(tmp_path)
    names = tuple(scenario.name for scenario in loaded.household.scenarios)

    assert loaded.household.household.mortgage is None
    assert loaded.household.household.rent == RentConfig(RENT)
    assert check(loaded, names) == []
    assert mortgage.household.household.mortgage is not None


def test_rent_setup_asks_for_rent_and_not_mortgage_fields(rent: ConfigSet) -> None:
    """Check that Starting setup shows rent and hides mortgage fields."""
    state = AppState(rent, "Rent example", n_paths=5)

    async def page(user: User, shell: Shell) -> None:
        user.find(marker="Shared setup").click()
        await user.should_see("Starting setup")
        await user.should_see("Rent")
        await user.should_see("Monthly rent")
        await user.should_see(marker="rent.monthly_gbp")
        await user.should_see("Rent stays at this amount. It does not rise with inflation.")
        await user.should_not_see("Current home and mortgage")
        for label in MORTGAGE_LABELS:
            await user.should_not_see(label)
        await user.should_not_see("Remortgage this home")
        await user.should_not_see("Upload")
        await user.should_not_see("Import")
        widget = _find(user, "rent.monthly_gbp")
        with user:
            widget.set_value("1500")
        assert state.config is not None
        assert state.config.household.household.rent == RentConfig(1500.0)
        assert state.config.household.household.mortgage is None
        assert shell.state.edited

    _visit(state, page)


def test_mortgage_setup_still_edits_the_loan(mortgage: ConfigSet) -> None:
    """Check that a mortgage household still shows and edits the current loan."""
    state = AppState(mortgage, "Example", n_paths=5)

    async def page(user: User, _shell: Shell) -> None:
        user.find(marker="Shared setup").click()
        await user.should_see("Current home and mortgage")
        for label in MORTGAGE_LABELS:
            await user.should_see(label)
        await user.should_see("Remortgage this home")
        await user.should_not_see("Monthly rent")
        widget = _find(user, "mortgage.current_balance_gbp")
        with user:
            widget.set_value("310000")
        assert state.config is not None
        home = state.config.household.household.mortgage
        assert home is not None
        assert home.current_balance_gbp == 310_000.0
        assert state.config.household.household.rent is None

    _visit(state, page)


def test_rent_run_shows_results_without_mortgage_housing(
    rent: ConfigSet, mortgage: ConfigSet
) -> None:
    """Check that a rent run shows results and leaves out loan and remortgage figures."""
    rent_runs = tuple(run_scenarios(rent, n_paths=5))
    mortgage_runs = tuple(run_scenarios(mortgage, n_paths=5))
    state = AppState(rent, "Rent example", results=rent_runs, n_paths=5, ran_with=rent)

    async def page(user: User, shell: Shell) -> None:
        await user.should_see("Side by side")
        await user.should_see("Total wealth")
        await user.should_see("Next-home budget")
        page_text = " ".join(_texts(shell.results))
        for label in (
            "Monthly mortgage payment after the current home's first remortgage",
            "Chance loan-to-value",
            "First remortgage",
        ):
            assert label not in page_text
        monthly_keys = {metric.key for metric in monthly.metrics_of(state.results)}
        if rent_runs[0].result.could_not_buy_pct == 100.0:
            assert monthly_keys.isdisjoint(
                {"mortgage_balance", "mortgage_payment", "home_value", "loan_to_value"}
            )
        outputs = {output.key: output.value for output in rent_runs[0].outputs}
        assert outputs["remortgage_payment_p50"] is None
        assert outputs["ltv_within_threshold_pct"] is None
        assert mortgage_runs[0].outputs

    _visit(state, page)

    mortgage_state = AppState(
        mortgage, "Example", results=mortgage_runs, n_paths=5, ran_with=mortgage
    )

    async def mortgage_page(user: User, shell: Shell) -> None:
        await user.should_see("Side by side")
        await user.should_see("First remortgage")
        await user.should_see("Monthly mortgage payment after the current home's first remortgage")
        page_text = " ".join(_texts(shell.results))
        assert "Loan-to-value" in page_text or "loan-to-value" in page_text

    _visit(mortgage_state, mortgage_page)


def test_rent_inspect_and_expanded_card_hide_remortgage_rows(
    rent: ConfigSet, mortgage: ConfigSet
) -> None:
    """Check inspect and an expanded card omit empty remortgage rows on a rent run."""
    rent_runs = tuple(run_scenarios(rent, n_paths=5))
    mortgage_runs = tuple(run_scenarios(mortgage, n_paths=5))
    rent_state = AppState(rent, "Rent example", results=rent_runs, n_paths=5, ran_with=rent)
    mortgage_state = AppState(
        mortgage, "Example", results=mortgage_runs, n_paths=5, ran_with=mortgage
    )
    hidden = (
        "Monthly mortgage payment after the current home's first remortgage",
        "Chance loan-to-value",
    )

    async def rent_page(user: User, shell: Shell) -> None:
        user.find(marker=f"inspect:{rent_runs[0].name}").click()
        await user.should_see(marker="inspect")
        inspect_text = " ".join(_texts(next(iter(user.find(marker="inspect").elements))))
        for label in hidden:
            assert label not in inspect_text
        user.find(marker="inspect-back").click()
        await user.should_see("Side by side")
        user.find(marker=f"more:{rent_runs[0].name}").click()
        card = next(iter(user.find(marker=f"card:{rent_runs[0].name}").elements))
        card_text = " ".join(_texts(card))
        assert "Show fewer results" in card_text
        for label in hidden:
            assert label not in card_text
        assert shell.state.results

    async def mortgage_page(user: User, _shell: Shell) -> None:
        user.find(marker=f"inspect:{mortgage_runs[0].name}").click()
        await user.should_see(marker="inspect")
        inspect_text = " ".join(_texts(next(iter(user.find(marker="inspect").elements))))
        for label in hidden:
            assert label in inspect_text
        user.find(marker="inspect-back").click()
        await user.should_see("Side by side")
        user.find(marker=f"more:{mortgage_runs[0].name}").click()
        card = next(iter(user.find(marker=f"card:{mortgage_runs[0].name}").elements))
        card_text = " ".join(_texts(card))
        for label in hidden:
            assert label in card_text

    _visit(rent_state, rent_page)
    _visit(mortgage_state, mortgage_page)


def test_rent_purchase_month_by_month_covers_every_month(rent: ConfigSet) -> None:
    """Check that Month by month can show home value after a rent start buys."""
    runs = tuple(run_scenarios(rent, n_paths=40, months=120))
    state = AppState(rent, "Rent example", results=runs, n_paths=40, ran_with=rent)
    metric = next(item for item in monthly.metrics_of(runs) if item.key == "home_value")

    view = monthly.build_view(state, metric, runs[0].name)

    assert runs[0].result.could_not_buy_pct is not None
    assert runs[0].result.could_not_buy_pct < 100.0
    assert all(len(line.typical) == runs[0].period.months for line in view.lines)


def test_rent_household_runs_from_the_app(rent: ConfigSet) -> None:
    """Check that Run simulates a rent household and shows results."""
    state = AppState(rent, "Rent example", n_paths=5)

    async def page(user: User, shell: Shell) -> None:
        user.find("Run simulation").click()
        await user.should_see("Side by side", retries=100)
        assert state.results
        assert state.error is None
        page_text = " ".join(_texts(shell.results))
        assert "First remortgage" not in page_text
        if state.results[0].result.could_not_buy_pct == 100.0:
            assert "Mortgage balance" not in page_text

    _visit(state, page)
