"""Tests for the named stress cases shown beside the wealth range."""

import asyncio
import threading
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path

import pytest

pytest.importorskip("nicegui")

from nicegui import ui
from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import (
    ScenarioResult,
    StressOutcome,
    load_inputs,
    missing_stress_cases,
    run_one_stress,
    run_scenarios,
    stress_data_help,
    stress_sources_folder,
)
from app.fits import LoadedFit
from app.layout import Shell
from app.outputs import (
    STRESS_BADGE,
    STRESS_CASES,
    STRESS_FAILED,
    STRESS_PENDING,
    STRESS_TITLE,
    STRESS_TOPIC,
    stress_about,
    stress_label,
    stress_money,
    stress_note,
)
from app.state import AppState
from household_planner.config import DEFAULT_CONFIG_FOLDER, ConfigSet
from household_planner.config_io import REPOSITORY_ROOT
from household_planner.stress_cases import (
    BANK,
    BANK_FILE,
    CASES,
    CRASH,
    DEVELOPED_FILE,
    EXCHANGE_FILE,
    INFLATION,
    JOB_LOSS,
    US_LARGE_CAP_FILE,
)
from tests.synthetic_fits import synthetic_fits


@pytest.fixture(autouse=True)
def no_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start each test without market data for the stress cases."""
    monkeypatch.delenv("HOUSEHOLD_PLANNER_STRESS_SOURCES", raising=False)


@pytest.fixture(scope="module")
def config() -> ConfigSet:
    """Return the synthetic example inputs."""
    return load_inputs()


@pytest.fixture(scope="module")
def runs(config: ConfigSet) -> tuple[ScenarioResult, ...]:
    """Return a small run of the synthetic examples."""
    return tuple(run_scenarios(config, n_paths=10))


def _state(config: ConfigSet, runs: tuple[ScenarioResult, ...] = ()) -> AppState:
    return AppState(config, "Baseline example", results=runs, ran_with=config, n_paths=10)


def _with_fits(runs: tuple[ScenarioResult, ...]) -> tuple[ScenarioResult, ...]:
    loaded = {driver: LoadedFit(f"{driver}.json", fit) for driver, fit in synthetic_fits().items()}
    return tuple(replace(run, fits=loaded) for run in runs)


def _outcomes(
    runs: tuple[ScenarioResult, ...], failed: str | None = None
) -> tuple[StressOutcome, ...]:
    found: list[StressOutcome] = []
    for case, _label, _about in STRESS_CASES:
        for run in runs:
            if failed == case:
                found.append(
                    StressOutcome(case, run.name, error=f"{case}: market series are missing.")
                )
            else:
                found.append(StressOutcome(case, run.name, 420_000))
    return tuple(found)


def _visit(state: AppState, check: Callable[[User, Shell], Awaitable[None]]) -> None:
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check(user, shells[-1])

    asyncio.run(visit())


def _card_text(user: User, marker: str) -> str:
    card = next(iter(user.find(marker=marker).elements))
    return " ".join(child.text for child in card.descendants() if isinstance(child, ui.label))


async def _until(done: Callable[[], bool]) -> None:
    for _ in range(200):
        if done():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("The condition did not hold in time.")


def test_stress_wording_stays_apart_from_the_percentile() -> None:
    """Check the labels that keep a stress case separate from Pessimistic."""
    assert STRESS_TOPIC == "Stress cases"
    assert "Monte Carlo" in STRESS_BADGE
    note = stress_note("Dec 2039")
    assert "today's money" in note
    assert "10th percentile" in note
    assert stress_label(JOB_LOSS) == "Job loss"
    assert "highest-paid job" in stress_about(JOB_LOSS)
    assert "6 months" in stress_about(JOB_LOSS)
    assert stress_money(420_000) == "£420,000"


def test_stress_cases_sit_beside_the_wealth_range(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check each named case, inspect, and the phone cards show ending typical wealth."""
    fitted = _with_fits(runs)
    state = _state(config, fitted)
    state.stress = _outcomes(fitted)

    async def check(user: User, shell: Shell) -> None:
        await user.should_see(STRESS_TOPIC)
        await user.should_see(STRESS_BADGE)
        await user.should_see(STRESS_TITLE)
        await user.should_see("Assumptions for this range")
        section = _card_text(user, "stress-cases")
        assert "Pessimistic" not in section
        for case, label, about in STRESS_CASES:
            card = _card_text(user, f"stress:{case}")
            assert label in card
            assert about in card
            assert "£420,000" in card
            assert fitted[0].name in card
        phone = _card_text(user, f"card-stress:{fitted[1].name}")
        assert "Job loss" in phone
        assert "£420,000" in phone
        user.find(marker=f"inspect:{fitted[1].name}").click()
        await user.should_see("Back to comparison")
        inspect = _card_text(user, "stress-cases")
        assert fitted[1].name in inspect
        assert fitted[0].name not in inspect
        assert "£420,000" in inspect

    _visit(state, check)


def test_failed_stress_case_keeps_the_monte_carlo_range(
    config: ConfigSet, runs: tuple[ScenarioResult, ...]
) -> None:
    """Check a failed case shows a clear error and leaves the quoted range in place."""
    fitted = _with_fits(runs)
    state = _state(config, fitted)
    state.stress = _outcomes(fitted, failed=CASES[0])

    async def check(user: User, shell: Shell) -> None:
        await user.should_see("Wealth in")
        await user.should_see("Typical")
        await user.should_see("Assumptions for this range")
        crash = _card_text(user, f"stress:{CASES[0]}")
        assert "Did not finish" in crash
        assert "market series are missing" in crash
        assert STRESS_FAILED in crash
        job = _card_text(user, "stress:job loss")
        assert "£420,000" in job
        phone = _card_text(user, f"card-stress:{fitted[0].name}")
        assert "Did not finish" in phone
        assert state.results == fitted

    _visit(state, check)


def test_empty_and_out_of_date_states(config: ConfigSet, runs: tuple[ScenarioResult, ...]) -> None:
    """Check empty results hide the cases, and out-of-date results keep them."""
    empty = _state(config)

    async def no_results(user: User, shell: Shell) -> None:
        await user.should_see("No results yet")
        await user.should_not_see(STRESS_TOPIC)

    stale = _state(config, _with_fits(runs))
    stale.stress = _outcomes(stale.results)
    stale.config = replace(
        config, household=replace(config.household, start_month="2035-01", simulation_months=240)
    )
    assert stale.stale

    async def out_of_date(user: User, shell: Shell) -> None:
        await user.should_see("Results are out of date.")
        await user.should_see(STRESS_TOPIC)
        await user.should_see("£420,000")
        assert "hp-dim" in shell.results.classes

    _visit(empty, no_results)
    _visit(stale, out_of_date)


def test_missing_market_sources_fail_the_case_clearly(config: ConfigSet) -> None:
    """Check a market case without source files returns a clear error."""
    outcome = run_one_stress(config, config.household.scenarios[0].name, CASES[0], n_paths=4)
    assert outcome.end_wealth_p50 is None
    assert outcome.error is not None
    assert "outside the repository" in outcome.error


def test_job_loss_runs_without_market_sources(config: ConfigSet) -> None:
    """Check job loss quotes ending typical wealth with the same fitted mode as the range."""
    name = config.household.scenarios[0].name
    outcome = run_one_stress(config, name, JOB_LOSS, n_paths=4, months=12)
    assert outcome.error is None
    assert outcome.end_wealth_p50 is not None
    ordinary = next(run_scenarios(config, [name], n_paths=4, months=12))
    assert ordinary.result.end_wealth_p50 != outcome.end_wealth_p50


def test_stress_sources_stay_outside_the_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stress_data_folder: Path
) -> None:
    """Check the order of sources folders, and that a checkout folder is ignored."""
    monkeypatch.delenv("HOUSEHOLD_PLANNER_STRESS_SOURCES", raising=False)
    assert stress_sources_folder() == stress_data_folder
    assert stress_sources_folder(tmp_path) == stress_data_folder
    (tmp_path / BANK_FILE).touch()
    assert stress_sources_folder(tmp_path) == tmp_path
    nested = tmp_path / "stress-data"
    nested.mkdir()
    assert stress_sources_folder(tmp_path) == nested
    monkeypatch.setenv("HOUSEHOLD_PLANNER_STRESS_SOURCES", str(tmp_path))
    assert stress_sources_folder() == tmp_path
    monkeypatch.delenv("HOUSEHOLD_PLANNER_STRESS_SOURCES")
    assert stress_sources_folder(DEFAULT_CONFIG_FOLDER) == stress_data_folder
    assert DEFAULT_CONFIG_FOLDER.resolve().is_relative_to(REPOSITORY_ROOT)


def test_missing_stress_data_is_found_per_case(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check which cases lack data files and where the help says to put them."""
    assert missing_stress_cases(None) == (CRASH, INFLATION, BANK)
    assert missing_stress_cases(tmp_path) == (CRASH, INFLATION, BANK)
    assert missing_stress_cases(DEFAULT_CONFIG_FOLDER) == (CRASH, INFLATION, BANK)
    command = "uv run python -m household_planner.stress_download"
    assert command in stress_data_help()
    assert "in the project folder" in stress_data_help(tmp_path)
    (tmp_path / "stress-data").mkdir()
    assert "stress-data folder" in stress_data_help(tmp_path)
    (tmp_path / "stress-data").rmdir()

    for name in ("UK-HPI-full-file-2027-01.csv", DEVELOPED_FILE, US_LARGE_CAP_FILE, EXCHANGE_FILE):
        (tmp_path / name).touch()
    assert missing_stress_cases(tmp_path) == (BANK,)
    assert "the path of your config folder" in stress_data_help(tmp_path)
    (tmp_path / BANK_FILE).touch()
    assert missing_stress_cases(tmp_path) == ()
    monkeypatch.setenv("HOUSEHOLD_PLANNER_STRESS_SOURCES", str(tmp_path))
    assert "the folder named by HOUSEHOLD_PLANNER_STRESS_SOURCES" in stress_data_help()


def test_missing_market_data_shows_one_message(
    config: ConfigSet, runs: tuple[ScenarioResult, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that cases without data collapse into one line and only job loss runs."""
    state = _state(config, _with_fits(runs))
    monkeypatch.setattr(
        "app.run.run_one_stress",
        lambda _config, name, case, **_kwargs: StressOutcome(case, name, 333_000),
    )

    async def check(user: User, shell: Shell) -> None:
        (message,) = user.find(marker="stress-missing").elements
        assert isinstance(message, ui.label)
        assert "household_planner.stress_download" in message.text
        assert "Available: Job loss." in _card_text(user, "stress-cases")
        await user.should_not_see(marker=f"card-stress:{runs[0].name}")
        (section,) = user.find(marker="stress-cases").elements
        (extend,) = user.find(marker="extend-run").elements

        user.find(marker="stress-run").click()
        await _until(lambda: bool(state.stress) and not state.running)
        assert not section.is_deleted and not extend.is_deleted
        assert "disabled" not in extend.props
        assert {item.case for item in state.stress} == {JOB_LOSS}
        assert len(user.find(marker="stress-missing").elements) == 1
        assert "£333,000" in _card_text(user, f"stress:{JOB_LOSS}")
        assert "£333,000" in _card_text(user, f"card-stress:{runs[0].name}")
        await user.should_not_see(marker=f"stress:{CRASH}")
        await user.should_not_see(marker="stress-retry")
        await user.should_not_see("Did not finish")

    _visit(state, check)


def test_progress_cancel_and_failed_run_keep_the_range(
    config: ConfigSet, runs: tuple[ScenarioResult, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check stress progress, Cancel across a reload, and a failed case beside the range."""
    state = _state(config, _with_fits(runs))
    quoted = state.results
    gate = threading.Event()

    def stress(_config: ConfigSet, name: str, case: str, **_kwargs: object) -> StressOutcome:
        assert gate.wait(10)
        if case == CASES[0]:
            raise RuntimeError("synthetic failure")
        return StressOutcome(case, name, 333_000)

    monkeypatch.setattr("app.run.run_one_stress", stress)
    monkeypatch.setattr("app.run.missing_stress_cases", lambda _sources: ())
    total = len(quoted) * len(CASES)

    async def check(user: User, shell: Shell) -> None:
        await user.should_not_see(marker="stress-missing")
        user.find(marker="stress-run").click()
        await user.should_see(f"Running {CASES[0]} · {quoted[0].name} (1 of {total})")
        await user.should_see(STRESS_PENDING)
        await user.should_see("Typical")
        (extend,) = user.find(marker="extend-run").elements
        assert "disabled" in extend.props

        await user.open("/")
        await user.should_see(STRESS_PENDING)
        user.find("Cancel").click()
        gate.set()
        await _until(lambda: not state.running)
        assert state.results == quoted and state.stress == ()
        await user.should_see("Wealth in")

        user.find(marker="stress-run").click()
        await _until(lambda: bool(state.stress) and not state.running)
        await user.should_see("Did not finish")
        await user.should_see("synthetic failure")
        await user.should_see("£333,000")
        assert len(user.find(marker="stress-retry").elements) == 1
        earlier = state.stress

        await user.open("/")
        await user.should_see("£333,000")
        gate.clear()
        user.find(marker="stress-retry").click()
        await user.should_see("Cancel")
        user.find("Cancel").click()
        gate.set()
        await _until(lambda: not state.running)
        assert state.results == quoted and state.stress == earlier

    _visit(state, check)
