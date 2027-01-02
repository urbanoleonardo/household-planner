"""Forecast snapshots and their comparison with actual balances, on synthetic values."""

from __future__ import annotations

import shutil
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml

from household_planner.calendar import CalendarMonth
from household_planner.config import DEFAULT_CONFIG_FOLDER, ConfigError, load_market_priors
from household_planner.engine import run_simulation
from household_planner.evaluation import __main__ as command
from household_planner.evaluation.__main__ import main
from household_planner.evaluation.tracking import (
    ABOVE,
    BELOW,
    INSIDE,
    NOT_COVERED,
    TRACKED,
    Actual,
    Range,
    ScenarioForecast,
    Snapshot,
    compare,
    load_actuals,
    nominal_balances,
    read_snapshot,
    write_snapshot,
)
from household_planner.evaluation.whole_engine import example_scenarios, load_fits
from household_planner.trace import MonthTrace

START = CalendarMonth(2030, 1)
SAVED = date(2030, 1, 15)


def _forecast(name: str = "Plan A") -> ScenarioForecast:
    ranges = (Range(100.0, 200.0, 300.0), Range(400.0, 500.0, 600.0))
    return ScenarioForecast(name, START, {"total_wealth": ranges})


def _snapshot(folder: Path) -> Path:
    path = folder / "forecast-snapshot-2030-01-15.json"
    write_snapshot(Snapshot(SAVED, "test", 10, 1, (_forecast(), _forecast("Plan B"))), path)
    return path


def _actuals(folder: Path, entries: Any) -> Path:
    path = folder / "actuals.yaml"
    path.write_text(yaml.safe_dump({"actuals": entries}), encoding="utf-8")
    return path


def _household(folder: Path) -> Path:
    text = (DEFAULT_CONFIG_FOLDER / "example_household.yaml").read_text(encoding="utf-8")
    (folder / "household.yaml").write_text(
        text.replace("simulation_months: 60", "simulation_months: 3"), encoding="utf-8"
    )
    shutil.copy(DEFAULT_CONFIG_FOLDER / "example_market.yaml", folder / "market.yaml")
    return folder


def test_nominal_balances_match_the_engine_before_deflation() -> None:
    """Deflated balances keep full pensions and equal the engine's medians without pension tax."""
    scenario = example_scenarios()[0]
    priors = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
    traces: list[MonthTrace] = []
    fits = load_fits()
    assert scenario.household.pension_tax_rate > 0
    run_simulation(scenario, priors, n_paths=20, fits=fits, trace=traces.append)
    untaxed = replace(scenario, household=replace(scenario.household, pension_tax_rate=0.0))
    result = run_simulation(untaxed, priors, n_paths=20, fits=fits, monthly=True)
    assert result.monthly is not None
    for trace in traces[::10]:
        for name, values in nominal_balances(trace).items():
            nominal = name in ("home_value", "mortgage_balance")
            expected = values if nominal else values / trace.cpi_cum
            median = result.monthly[name].p50[trace.month]
            assert median == pytest.approx(float(np.median(expected)), abs=0.51), name


def test_save_and_compare_commands(tmp_path: Path) -> None:
    """The commands save a dated snapshot and write a comparison beside it."""
    folder = _household(tmp_path)
    (folder / "fits").mkdir()
    name = example_scenarios()[0].name
    arguments = ["--save-snapshot", str(folder), "--date", "2030-01-15"]
    arguments += ["--scenario", name, "--paths", "10", "--seed", "7"]
    main(arguments)
    path = folder / "forecast-snapshot-2030-01-15.json"
    snapshot = read_snapshot(path)
    assert (snapshot.saved_on, snapshot.paths, snapshot.seed) == (SAVED, 10, 7)
    (forecast,) = snapshot.scenarios
    assert (forecast.name, forecast.start, forecast.months) == (name, START, 3)
    assert set(TRACKED) <= set(forecast.balances)

    with pytest.raises(ConfigError, match="already exists"):
        main(arguments)

    median = forecast.balances["total_wealth"][1].p50
    actuals = _actuals(folder, [{"month": "2030-02", "total_wealth": median}])
    main(["--compare-snapshot", str(path), "--actuals", str(actuals)])
    text = (folder / "forecast-snapshot-2030-01-15-comparison.md").read_text(encoding="utf-8")
    assert "1 of 1 compared balances fell inside the range." in text
    assert "| inside |" in text


def test_snapshot_round_trip(tmp_path: Path) -> None:
    snapshot = read_snapshot(_snapshot(tmp_path))
    assert snapshot == Snapshot(SAVED, "test", 10, 1, (_forecast(), _forecast("Plan B")))


@pytest.mark.parametrize(
    ("month", "value", "position"),
    [
        (CalendarMonth(2030, 1), 99.0, BELOW),
        (CalendarMonth(2030, 1), 100.0, INSIDE),
        (CalendarMonth(2030, 1), 300.0, INSIDE),
        (CalendarMonth(2030, 1), 301.0, ABOVE),
        (CalendarMonth(2030, 2), 200.0, BELOW),
        (CalendarMonth(2029, 12), 200.0, NOT_COVERED),
        (CalendarMonth(2030, 3), 200.0, NOT_COVERED),
    ],
)
def test_position_against_the_range(month: CalendarMonth, value: float, position: str) -> None:
    (row,) = compare([_forecast()], [Actual(month, "total_wealth", value)])
    assert row.position == position


def test_compare_chosen_scenario_to_chosen_path(tmp_path: Path) -> None:
    path = _snapshot(tmp_path)
    actuals = _actuals(tmp_path, [{"month": "2030-01", "total_wealth": 50}])
    out = tmp_path / "report.md"
    arguments = ["--compare-snapshot", str(path), "--actuals", str(actuals), "--out", str(out)]
    main([*arguments, "--scenario", "Plan B"])
    text = out.read_text(encoding="utf-8")
    assert "## Plan B" in text
    assert "## Plan A" not in text
    assert "| 2030-01 | total_wealth | £50 | £100 | £200 | £300 | -£150 | below |" in text
    with pytest.raises(SystemExit, match="Unknown scenario"):
        main([*arguments, "--scenario", "Plan C"])


def test_files_stay_outside_the_repository(tmp_path: Path) -> None:
    path = _snapshot(tmp_path)
    actuals = _actuals(tmp_path, [{"month": "2030-01", "total_wealth": 50}])
    inside = DEFAULT_CONFIG_FOLDER / "tracking-output"
    link = tmp_path / "link"
    link.symlink_to(DEFAULT_CONFIG_FOLDER)
    for arguments in (
        ["--save-snapshot", str(DEFAULT_CONFIG_FOLDER)],
        ["--save-snapshot", str(tmp_path), "--out", str(inside)],
        ["--save-snapshot", str(tmp_path), "--out", str(link / "tracking-output")],
        ["--compare-snapshot", str(path), "--actuals", str(actuals), "--out", str(inside)],
        ["--compare-snapshot", str(inside), "--actuals", str(actuals), "--out", str(tmp_path)],
        ["--compare-snapshot", str(path), "--actuals", str(inside)],
    ):
        with pytest.raises(ConfigError, match="inside the repository"):
            main(arguments)
    with pytest.raises(ConfigError, match="inside the repository"):
        write_snapshot(read_snapshot(path), inside)
    assert not inside.exists()


def test_comparison_cannot_overwrite_inputs(tmp_path: Path) -> None:
    path = _snapshot(tmp_path)
    actuals = _actuals(tmp_path, [{"month": "2030-01", "total_wealth": 50}])
    for target in (path, actuals):
        with pytest.raises(ConfigError, match="overwrite"):
            main(["--compare-snapshot", str(path), "--actuals", str(actuals), "--out", str(target)])


@pytest.mark.parametrize(
    ("entries", "message"),
    [
        ([], "non-empty"),
        ([{"month": "2030-01"}], "at least one balance"),
        ([{"month": "January", "total_wealth": 1}], "YYYY-MM"),
        ([{"month": "2030-13", "total_wealth": 1}], "month"),
        ([{"month": "2030-01", "wealth": 1}], "unknown balance"),
        ([{"month": "2030-01", "total_wealth": "lots"}], "expected a number"),
        ([{"month": "2030-01", "total_wealth": 1}] * 2, "twice"),
    ],
)
def test_invalid_actuals_are_refused(tmp_path: Path, entries: Any, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        load_actuals(_actuals(tmp_path, entries))


def test_invalid_snapshot_and_unknown_member_are_refused(tmp_path: Path) -> None:
    path = tmp_path / "broken.json"
    path.write_text("{}", encoding="utf-8")
    with pytest.raises(ConfigError, match="cannot read forecast snapshot"):
        read_snapshot(path)
    with pytest.raises(ConfigError, match="no forecast"):
        compare([_forecast()], [Actual(START, "pension:nobody", 1.0)])


@pytest.mark.parametrize(
    "arguments",
    [
        ["--actuals", "a.yaml"],
        ["--compare-snapshot", "s.json"],
        ["--date", "2030-01-01", "--sources", "x"],
        ["--save-snapshot", "x", "--household-check", "x"],
        ["--save-snapshot", "x", "--compare-snapshot", "s.json", "--actuals", "a.yaml"],
    ],
)
def test_mixed_or_incomplete_commands_are_refused(arguments: list[str]) -> None:
    with pytest.raises(SystemExit):
        main(arguments)


def test_empty_fits_folder_uses_the_uk_fits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    used: list[tuple[Path, ...]] = []
    monkeypatch.setattr(command, "load_fits", lambda *args: used.append(args) or {})
    folder = _household(tmp_path)
    own = folder / "fits"
    own.mkdir()
    monkeypatch.setattr(command, "load_public_history", lambda _sources: (None, None))

    def stop(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("stop")

    monkeypatch.setattr(command, "evaluate", stop)
    with pytest.raises(RuntimeError, match="stop"):
        main(["--household-check", str(folder), "--sources", str(tmp_path)])
    (own / ".hidden").write_text("", encoding="utf-8")
    command._household_fits(folder, None)
    (own / "cpi.json").write_text("{}", encoding="utf-8")
    command._household_fits(folder, None)
    assert used == [(), (), (own,)]
