"""Tests for the command that runs every fit command."""

from collections.abc import Callable
from pathlib import Path

import pytest

from household_planner import fit_all
from household_planner.config_io import REPOSITORY_ROOT

COMMANDS = (
    fit_all.investment_model,
    fit_all.inflation_model,
    fit_all.house_prices_model,
    fit_all.interest_rates_model,
    fit_all.correlations,
)


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, list[str]]]:
    """Record the arguments of each fit command in place of running it."""
    recorded: list[tuple[str, list[str]]] = []

    def recorder(name: str) -> Callable[[list[str]], None]:
        return lambda argv: recorded.append((name, argv))

    for module in COMMANDS:
        monkeypatch.setattr(module, "main", recorder(module.__name__.rpartition(".")[2]))
    return recorded


def test_runs_every_fit_command_for_a_config_folder(
    tmp_path: Path, calls: list[tuple[str, list[str]]]
) -> None:
    """Check that each command writes to `fits` and shares the downloaded data."""
    folder = tmp_path.resolve()
    fits, data = str(folder / "fits"), str(folder / "investment-data")

    fit_all.main([str(tmp_path)])

    assert calls == [
        ("investment_model", [fits, data, "--download"]),
        ("inflation_model", [fits]),
        ("house_prices_model", [fits]),
        ("interest_rates_model", [fits]),
        ("correlations", [fits, data]),
    ]


def test_covers_every_fit_command(tmp_path: Path, calls: list[tuple[str, list[str]]]) -> None:
    """Check that every module that saves fits from the command line is run."""
    source = REPOSITORY_ROOT / "src" / "household_planner"
    texts = {path.stem: path.read_text(encoding="utf-8") for path in source.glob("*.py")}
    savers = {
        name for name, text in texts.items() if "save_and_report(" in text and "def main(" in text
    }

    fit_all.fit_all(tmp_path)

    assert {name for name, _ in calls} == savers


def test_refuses_a_folder_inside_the_repository(calls: list[tuple[str, list[str]]]) -> None:
    """Check that fits and downloaded data cannot land in the repository."""
    with pytest.raises(ValueError, match="outside the repository"):
        fit_all.fit_all(REPOSITORY_ROOT / "configs")
    assert calls == []


def test_refuses_a_missing_folder(tmp_path: Path, calls: list[tuple[str, list[str]]]) -> None:
    """Check that a mistyped config folder is reported."""
    with pytest.raises(ValueError, match="config folder not found"):
        fit_all.fit_all(tmp_path / "missing")
    assert calls == []


def test_stops_when_a_fit_command_fails(
    tmp_path: Path, calls: list[tuple[str, list[str]]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that a failed download stops the later commands."""

    def fail(argv: list[str]) -> None:
        raise OSError("download failed")

    monkeypatch.setattr(fit_all.investment_model, "main", fail)
    with pytest.raises(OSError, match="download failed"):
        fit_all.fit_all(tmp_path)
    assert calls == []
