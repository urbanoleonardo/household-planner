"""Household checks on the synthetic example and its fixture records."""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
import yaml

from household_planner.config import DEFAULT_CONFIG_FOLDER, ConfigError
from household_planner.evaluation import __main__ as command
from household_planner.evaluation.__main__ import main
from household_planner.evaluation.household_check import (
    RECORDS_NAME,
    SCORECARD_NAME,
    check_household,
    format_household_scorecard,
    output_path,
)
from household_planner.evaluation.whole_engine import Scorecard
from household_planner.events.scenario import ResolvedScenario, load_scenarios
from tests.example_fixture import EARLIER_EXAMPLE

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "household_check.yaml"


def example_scenarios() -> tuple[ResolvedScenario, ...]:
    """Return the scenarios of the household these tests copy."""
    return load_scenarios(EARLIER_EXAMPLE)


def _folder(tmp_path: Path, records: dict | None = None) -> Path:
    """Copy the synthetic household and fixture records into `tmp_path`."""
    shutil.copy(EARLIER_EXAMPLE, tmp_path / "household.yaml")
    shutil.copy(DEFAULT_CONFIG_FOLDER / "example_market.yaml", tmp_path / "market.yaml")
    payload = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    if records is not None:
        payload = records
    (tmp_path / "household-check.yaml").write_text(yaml.safe_dump(payload), encoding="utf-8")
    return tmp_path


def test_synthetic_fixture_meets_every_band(tmp_path: Path) -> None:
    """The synthetic example matches its fixture inside every household-check band."""
    scorecard = check_household(_folder(tmp_path))
    by_name = {check.name: check for check in scorecard.checks}
    assert [check.name for check in scorecard.checks] == [
        "Starting balances",
        "Net pay",
        "Spending",
        "Mortgage",
        "Holdings",
        "Home",
        "Tax, NI, pension, and stamp duty",
        "Childcare",
    ]
    for name in (
        "Starting balances",
        "Net pay",
        "Spending",
        "Mortgage",
        "Holdings",
        "Tax, NI, pension, and stamp duty",
        "Childcare",
    ):
        assert by_name[name].status == "pass", by_name[name].value
    assert by_name["Home"].status == "reported"
    assert "valuation gap" in by_name["Home"].value
    text = format_household_scorecard(scorecard)
    assert "Household-check scorecard" in text
    assert "synthetic-example-2026" in text


def test_balance_mismatch_is_reported_as_a_miss(tmp_path: Path) -> None:
    """A cash statement that differs from the config is a named miss."""
    records = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    records["statements"]["cash_gbp"] = 1.0
    scorecard = check_household(_folder(tmp_path, records))
    balances = scorecard.checks[0]
    assert balances.status == "miss"
    assert "cash" in balances.value


def test_private_scorecard_cannot_be_written_inside_the_repository(tmp_path: Path) -> None:
    """A household folder outside the repository cannot write its scorecard into it."""
    folder = _folder(tmp_path)
    inside = DEFAULT_CONFIG_FOLDER / "household-check-scorecard.md"
    with pytest.raises(ConfigError, match="inside the repository"):
        output_path(folder, inside)
    assert output_path(folder, None) == folder.resolve() / "household-check-scorecard.md"


def test_command_reads_a_folder_outside_the_repository(tmp_path: Path) -> None:
    """The evaluation command writes the household scorecard in the private folder."""
    folder = _folder(tmp_path)
    main(["--household-check", str(folder)])
    written = folder / "household-check-scorecard.md"
    text = written.read_text(encoding="utf-8")
    assert "Starting balances" in text
    assert "exact match" in text
    assert not (DEFAULT_CONFIG_FOLDER / "household-check-scorecard.md").exists()


def _statuses(folder: Path) -> dict[str, str]:
    return {check.name: check.status for check in check_household(folder).checks}


def test_payslips_only_file_produces_a_scorecard(tmp_path: Path) -> None:
    """A file with only payslips checks net pay and skips the other record groups."""
    folder = _folder(tmp_path)
    shutil.copy(FIXTURE.with_name("household_check_payslips.yaml"), folder / RECORDS_NAME)
    statuses = _statuses(folder)
    assert statuses.pop("Net pay") == "pass"
    assert statuses.pop("Tax, NI, pension, and stamp duty") == "pass"
    assert set(statuses.values()) == {"skip"}
    main(["--household-check", str(folder)])
    text = (folder / SCORECARD_NAME).read_text(encoding="utf-8")
    assert "| Starting balances | statements not given | Exact to the penny | skip |" in text
    assert "unspecified" in text


@pytest.mark.parametrize(
    ("key", "name"),
    [
        ("statements", "Starting balances"),
        ("payslips", "Net pay"),
        ("spending_12m_gbp", "Spending"),
        ("mortgage_balance_after_12m_gbp", "Mortgage"),
        ("holdings", "Holdings"),
        ("home", "Home"),
        ("childcare", "Childcare"),
    ],
)
def test_each_missing_group_skips_only_its_check(tmp_path: Path, key: str, name: str) -> None:
    """Leaving out one record group skips that group's check and no other."""
    records = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    del records[key]
    statuses = _statuses(_folder(tmp_path, records))
    assert [check for check, status in statuses.items() if status == "skip"] == [name]


def test_unknown_record_key_is_refused(tmp_path: Path) -> None:
    """A misspelled record group fails instead of being skipped."""
    with pytest.raises(ConfigError, match="unknown records payslip\\."):
        check_household(_folder(tmp_path, {"payslip": []}))


def test_malformed_group_is_refused(tmp_path: Path) -> None:
    """A given group with the wrong shape still fails."""
    with pytest.raises(ConfigError, match="malformed"):
        check_household(_folder(tmp_path, {"spending_12m_gbp": "unknown"}))


def test_missing_records_without_sources_is_refused(tmp_path: Path) -> None:
    """The household checks alone still need the records file."""
    folder = _folder(tmp_path)
    (folder / RECORDS_NAME).unlink()
    with pytest.raises(ConfigError, match="records not found"):
        main(["--household-check", str(folder)])


@pytest.fixture
def evaluated(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace the whole-engine run and collect the names of the scenarios it receives."""
    names: list[str] = []

    def fake_evaluate(
        scenarios: Sequence[ResolvedScenario], *_args: Any, **_kwargs: Any
    ) -> Scorecard:
        names.extend(scenario.name for scenario in scenarios)
        return Scorecard(checks=(), notes=(), engine="test", paths=1, seed=1, months=12)

    monkeypatch.setattr(command, "evaluate", fake_evaluate)
    monkeypatch.setattr(command, "load_public_history", lambda _sources: (None, None))
    monkeypatch.setattr(command, "load_fits", lambda *_args: {})
    return names


def _without_records(tmp_path: Path) -> Path:
    folder = _folder(tmp_path)
    (folder / RECORDS_NAME).unlink()
    return folder


def test_whole_engine_runs_without_records(tmp_path: Path, evaluated: list[str]) -> None:
    """An external folder without records gets a whole-engine scorecard in that folder."""
    folder = _without_records(tmp_path)
    main(["--household-check", str(folder), "--sources", str(tmp_path)])
    text = (folder / SCORECARD_NAME).read_text(encoding="utf-8")
    assert "# Whole-engine scorecard" in text
    assert "# Household-check scorecard" not in text
    assert f"Household checks skipped: {RECORDS_NAME} not found." in text
    assert evaluated == [scenario.name for scenario in example_scenarios()]


def test_whole_engine_scorecard_stays_outside_the_repository(
    tmp_path: Path, evaluated: list[str]
) -> None:
    """An external folder's whole-engine scorecard is refused inside the repository."""
    folder = _without_records(tmp_path)
    inside = DEFAULT_CONFIG_FOLDER / "scorecard.md"
    arguments = ["--household-check", str(folder), "--sources", str(tmp_path)]
    with pytest.raises(ConfigError, match="inside the repository"):
        main([*arguments, "--out", str(inside)])
    (folder / SCORECARD_NAME).symlink_to(inside)
    with pytest.raises(ConfigError, match="inside the repository"):
        main(arguments)
    assert evaluated == []
    assert not inside.exists()


def test_chosen_scenarios_run_in_the_given_order(tmp_path: Path, evaluated: list[str]) -> None:
    """`--scenario` limits the whole-engine checks and keeps the order given."""
    folder = _folder(tmp_path)
    first, second = (scenario.name for scenario in example_scenarios()[:2])
    main(
        [
            "--household-check",
            str(folder),
            "--sources",
            str(tmp_path),
            "--scenario",
            second,
            "--scenario",
            first,
        ]
    )
    assert evaluated == [second, first]
    text = (folder / SCORECARD_NAME).read_text(encoding="utf-8")
    assert "# Household-check scorecard" in text
    assert f"Scenarios evaluated: {second}, {first}." in text


def test_one_example_scenario_can_be_chosen(
    tmp_path: Path, evaluated: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """`--scenario` also applies to the built-in example."""
    name = load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")[1].name
    main(["--sources", str(tmp_path), "--scenario", name])
    assert evaluated == [name]
    assert f"Scenarios evaluated: {name}." in capsys.readouterr().out


def test_unknown_scenario_fails_clearly(tmp_path: Path, evaluated: list[str]) -> None:
    """An unknown scenario name is reported with the available names."""
    folder = _without_records(tmp_path)
    with pytest.raises(SystemExit, match="Unknown scenario 'No such plan'") as error:
        main(
            [
                "--household-check",
                str(folder),
                "--sources",
                str(tmp_path),
                "--scenario",
                "No such plan",
            ]
        )
    assert repr(example_scenarios()[0].name) in str(error.value)
    assert evaluated == []


def test_scenario_choice_needs_sources(tmp_path: Path) -> None:
    """`--scenario` is refused when no whole-engine checks would run."""
    with pytest.raises(SystemExit):
        main(["--household-check", str(_folder(tmp_path)), "--scenario", "Any"])
