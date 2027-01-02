"""Tests for the saved-fit format."""

import dataclasses
import json
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from household_planner.calendar import CalendarMonth
from household_planner.config import DEFAULT_CONFIG_FOLDER, load_market_priors
from household_planner.config_io import REPOSITORY_ROOT
from household_planner.engine import run_simulation
from household_planner.events.scenario import load_scenarios
from household_planner.fits import FitError, SavedFit, read_fit, write_fit
from household_planner.house_prices import HousePriceProcess
from household_planner.macro import YEARLY_AR1
from household_planner.market_paths import HOUSE_PRICES_REAL
from household_planner.result import MarketPath
from tests.example_fixture import EARLIER_EXAMPLE
from tests.synthetic_fits import filled

EXAMPLE_PATH = DEFAULT_CONFIG_FOLDER / "example_fit.json"
FIT = read_fit(EXAMPLE_PATH)


def _raw() -> dict[str, Any]:
    """Return the example fit as a plain mapping."""
    return json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))


def _write(path: Path, content: Any) -> Path:
    """Write content to a JSON file and return its path."""
    path.write_text(json.dumps(content), encoding="utf-8")
    return path


def test_example_fit_records_every_part() -> None:
    """Check that the synthetic example holds each part of a saved fit."""
    (source,) = FIT.data

    assert (FIT.driver, FIT.model, FIT.seed) == (HousePriceProcess.drivers[0], YEARLY_AR1, 2026)
    assert source.source.startswith("Synthetic")
    assert (source.start, source.end) == (CalendarMonth(2025, 12), CalendarMonth(2029, 12))
    assert source.release_date == date(2030, 1, 15)
    assert source.version == "synthetic-1"
    assert FIT.diagnostics.divergences == 0
    assert FIT.draw_count == 5
    assert FIT.draws["mean"][0] == 0.022
    assert FIT.evidence_strength == "moderate"
    assert [check.status for check in FIT.validation] == ["pass", "warn"]
    assert FIT.initial_state["real_growth"] == 0.03


def test_engine_runs_with_the_example_fit() -> None:
    """Check that the engine runs the example scenario with the example house fit."""
    scenario = load_scenarios(EARLIER_EXAMPLE)[0]
    market = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")

    result = run_simulation(
        scenario,
        market,
        n_paths=8,
        months=13,
        fits=filled({FIT.driver: FIT}),
        market_paths="paths",
    )

    assert result.market_paths is not None
    growth = result.market_paths[HOUSE_PRICES_REAL]
    assert isinstance(growth, MarketPath)
    assert growth.values.shape == (13, 8)
    assert np.all(np.isfinite(growth.values))
    assert np.all(growth.values[0] == growth.values[11])
    assert np.any(growth.values[12] != growth.values[11])


def test_written_fit_reloads_unchanged(tmp_path: Path) -> None:
    """Check that a fit written outside the repository reloads unchanged."""
    path = write_fit(FIT, tmp_path / "fits" / "house_prices.json")

    assert read_fit(str(path)) == FIT
    assert json.loads(path.read_text(encoding="utf-8")) == _raw()


def test_fit_without_sampler_diagnostics_round_trips(tmp_path: Path) -> None:
    """Check that a closed-form fit can be saved and reloaded without diagnostics."""
    fit = dataclasses.replace(FIT, diagnostics=None)

    path = write_fit(fit, tmp_path / "fit.json")

    assert json.loads(path.read_text(encoding="utf-8"))["diagnostics"] is None
    assert read_fit(path) == fit


def test_multidimensional_draws_round_trip(tmp_path: Path) -> None:
    """Check that parameters with several values per draw survive saving."""
    draws = {"mean": np.linspace(0.0, 0.1, 4), "weights": np.arange(12.0).reshape(4, 3)}
    fit = dataclasses.replace(FIT, draws=draws, validation=(), initial_state={})

    reloaded = read_fit(write_fit(fit, tmp_path / "fit.json"))

    assert reloaded == fit
    assert reloaded != FIT
    np.testing.assert_array_equal(reloaded.draws["weights"], draws["weights"])


def test_fit_is_read_only() -> None:
    """Check that a fit's draws cannot be changed."""
    with pytest.raises(ValueError):
        FIT.draws["mean"][0] = 1.0
    with pytest.raises(TypeError):
        FIT.draws["other"] = np.zeros(5)


@pytest.mark.parametrize(
    "path", [REPOSITORY_ROOT / "fit.json", DEFAULT_CONFIG_FOLDER / "fit.json", "fit.json"]
)
def test_writing_inside_repository_is_refused(
    path: Path | str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that a path inside the repository is refused."""
    monkeypatch.chdir(REPOSITORY_ROOT)

    with pytest.raises(FitError, match="cannot be written inside the repository"):
        write_fit(FIT, path)
    assert not Path(path).exists()


def test_symlink_into_repository_is_refused(tmp_path: Path) -> None:
    """Check that a link into the repository is refused."""
    link = tmp_path / "fit.json"
    link.symlink_to(EXAMPLE_PATH)

    with pytest.raises(FitError, match="inside the repository"):
        write_fit(FIT, link)


def test_reading_a_fit_does_not_import_pymc() -> None:
    """Check that reading a fit loads NumPy and no PyMC or ArviZ."""
    code = (
        "import sys\n"
        "from household_planner.fits import read_fit\n"
        f"read_fit({str(EXAMPLE_PATH)!r})\n"
        "assert 'numpy' in sys.modules\n"
        "assert not {'pymc', 'arviz', 'pytensor'} & set(sys.modules)\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


@pytest.mark.parametrize("key", [f.name for f in dataclasses.fields(SavedFit)])
def test_missing_key_raises(tmp_path: Path, key: str) -> None:
    """Check that an incomplete fit names the missing key."""
    raw = _raw()
    del raw[key]

    with pytest.raises(FitError, match=f"missing {key}"):
        read_fit(_write(tmp_path / "fit.json", raw))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda r: r.update(format_version=2), "format_version must be 1"),
        (lambda r: r.update(extra=1), "unknown extra"),
        (lambda r: r.update(driver=""), "driver must be a non-empty string"),
        (lambda r: r.update(seed=-1), "seed must be a whole number"),
        (lambda r: r.update(seed=True), "seed must be a whole number"),
        (lambda r: r.update(data=[]), "at least one data source"),
        (lambda r: r["data"][0].pop("version"), r"data\[0\]: missing version"),
        (lambda r: r["data"][0].update(start="2025"), r"data\[0\].start must be a month"),
        (lambda r: r["data"][0].update(end="2020-01"), "end must be on or after start"),
        (lambda r: r["data"][0].update(release_date="2030-02-30"), "release_date must be a date"),
        (lambda r: r["diagnostics"].update(max_r_hat="low"), "max_r_hat must be a finite number"),
        (lambda r: r.update(draws={}), "at least one parameter"),
        (lambda r: r["draws"].update(mean=[0.1]), "same number of draws"),
        (lambda r: r["draws"].update(mean=[]), "draws.mean must be a non-empty array"),
        (lambda r: r["draws"].update(mean=["a"] * 5), "draws.mean must be a non-empty array"),
        (lambda r: r["draws"].update(mean=[[1], [1, 2]]), "draws.mean must be a rectangular"),
        (lambda r: r["draws"].update(mean=[float("nan")] * 5), "only finite numbers"),
        (lambda r: r.update(evidence_strength="high"), "evidence_strength must be one of"),
        (lambda r: r["validation"][0].update(status="ok"), "status must be one of"),
        (lambda r: r.update(initial_state=[]), "initial_state must be a mapping"),
    ],
)
def test_invalid_fit_raises(tmp_path: Path, change: Any, message: str) -> None:
    """Check that an invalid fit raises a clear error."""
    raw = _raw()
    change(raw)

    with pytest.raises(FitError, match=message):
        read_fit(_write(tmp_path / "fit.json", raw))


def test_unreadable_files_raise(tmp_path: Path) -> None:
    """Check that a missing or malformed file raises a clear error."""
    path = tmp_path / "fit.json"
    with pytest.raises(FitError, match="saved fit not found"):
        read_fit(path)

    path.write_text("{", encoding="utf-8")
    with pytest.raises(FitError, match="not a valid JSON file"):
        read_fit(path)

    with pytest.raises(FitError, match="expected a mapping"):
        read_fit(_write(path, []))
