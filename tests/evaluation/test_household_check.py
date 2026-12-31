"""Household checks on the synthetic example and its fixture records."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from household_planner.config import DEFAULT_CONFIG_FOLDER, ConfigError
from household_planner.evaluation.__main__ import main
from household_planner.evaluation.household_check import (
    check_household,
    format_household_scorecard,
    output_path,
)

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "household_check.yaml"


def _folder(tmp_path: Path, records: dict | None = None) -> Path:
    """Copy the synthetic household and fixture records into `tmp_path`."""
    shutil.copy(DEFAULT_CONFIG_FOLDER / "example_household.yaml", tmp_path / "household.yaml")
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
