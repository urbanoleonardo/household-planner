"""Tests for the fitted inflation process on synthetic fits."""

import dataclasses
import subprocess
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from household_planner import inflation_model, macro
from household_planner.calendar import Calendar, CalendarMonth
from household_planner.config import DEFAULT_CONFIG_FOLDER, load_market_priors
from household_planner.draws import DrawSource
from household_planner.engine import run_simulation
from household_planner.events.scenario import load_scenarios
from household_planner.fits import DataSource, FitError, SavedFit, read_fit, write_fit
from household_planner.macro import (
    CPI,
    RPI_GAP_POST_REFORM,
    RPI_GAP_PRE_REFORM,
    YEARLY_AR1,
    YEARLY_AR1_FAT,
    YEARLY_INDEPENDENT,
    Inflation,
    Macro,
)
from tests.example_fixture import EARLIER_EXAMPLE
from tests.synthetic_fits import filled

PRIORS = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
SCENARIO = load_scenarios(EARLIER_EXAMPLE)[0]
SOURCE = DataSource(
    "Synthetic", CalendarMonth(2000, 1), CalendarMonth(2020, 1), date(2020, 2, 1), "s", 21
)
BEFORE_REFORM = Calendar(CalendarMonth(2020, 1))


def _fit(
    driver: str,
    mean: float | np.ndarray = 0.0,
    persistence: float = 0.0,
    scale: float = 0.0,
    start: float = 0.0,
    model: str = YEARLY_AR1,
    **extra: float,
) -> SavedFit:
    """Return a synthetic fit without sampler diagnostics."""
    means = np.atleast_1d(np.asarray(mean, dtype=float))
    values = {"persistence": persistence, "shock_scale": scale, **extra}
    draws = {"mean": means} | {k: np.full(means.shape, v) for k, v in values.items()}
    return SavedFit(driver, model, (SOURCE,), 1, None, draws, "limited", (), {driver: start})


def _fits(
    cpi: SavedFit | None = None, pre: SavedFit | None = None, post: SavedFit | None = None
) -> dict[str, SavedFit]:
    return filled(
        {
            CPI: cpi or _fit(CPI, 0.02),
            RPI_GAP_PRE_REFORM: pre or _fit(RPI_GAP_PRE_REFORM, 0.01, model=YEARLY_INDEPENDENT),
            RPI_GAP_POST_REFORM: post or _fit(RPI_GAP_POST_REFORM, 0.004),
        }
    )


def _run(
    fits: dict[str, SavedFit], months: int, n_paths: int = 4, calendar: Calendar = BEFORE_REFORM
) -> tuple[Macro, list[Inflation]]:
    draws = DrawSource(7, n_paths)
    model = Macro(PRIORS, draws, n_paths, fits, calendar)
    history = []
    for month in range(months):
        draws.set_month(month)
        history.append(model.inflation(month))
    return model, history


def test_worked_example() -> None:
    """Check the worked example from the inflation modeling note."""
    fits = _fits(_fit(CPI, 0.025, 0.45, start=0.04), _fit(RPI_GAP_PRE_REFORM, 0.009))
    _, history = _run(fits, 12)

    np.testing.assert_allclose(history[0].annual, 0.03175)
    np.testing.assert_allclose(history[-1].cumulative, 1.03175)
    np.testing.assert_allclose(history[-1].rpi.trailing, 0.04075)
    np.testing.assert_allclose(150.0 * (1.0 + history[-1].rpi.trailing), 156.1125)


def test_each_path_keeps_one_parameter_set_from_the_latest_value() -> None:
    """Check that a path's parameters stay joint and that it starts from the observed CPI."""
    means = np.array([0.01, 0.02, 0.03, 0.04])
    cpi = _fit(CPI, means, start=0.05)
    cpi = dataclasses.replace(cpi, draws=dict(cpi.draws) | {"persistence": means * 10})
    model, history = _run(_fits(cpi), 25, n_paths=200)

    parameters = model.processes["inflation"].cpi.parameters
    np.testing.assert_allclose(parameters["persistence"], parameters["mean"] * 10)
    assert set(parameters["mean"]) == set(means)
    mean, persistence = parameters["mean"], parameters["persistence"]
    first = mean + persistence * (0.05 - mean)
    second = mean + persistence * (first - mean)
    third = mean + persistence * (second - mean)
    np.testing.assert_allclose(history[0].annual, first)
    np.testing.assert_allclose(history[12].annual, second)
    np.testing.assert_allclose(history[24].annual, third)


def test_rate_is_drawn_yearly_and_applied_evenly() -> None:
    """Check that each simulation year has one rate spread evenly over its months."""
    _, history = _run(_fits(_fit(CPI, 0.02, 0.5, 0.015)), 30)

    for start in (0, 12, 24):
        year = history[start : start + 12]
        for month in year:
            np.testing.assert_array_equal(month.annual, year[0].annual)
            np.testing.assert_allclose(month.monthly, (1 + year[0].annual) ** (1 / 12) - 1)
    assert not np.array_equal(history[0].annual, history[12].annual)
    assert not np.array_equal(history[12].annual, history[24].annual)


def test_shocks_follow_the_saved_model() -> None:
    """Check that normal and fat-tailed fits draw their own shocks."""
    reference = DrawSource(7, 4)
    normal = macro.InflationProcess(
        {
            CPI: _fit(CPI, 0.02, scale=0.01),
            RPI_GAP_PRE_REFORM: _fit(RPI_GAP_PRE_REFORM, 0.01, model=YEARLY_INDEPENDENT),
            RPI_GAP_POST_REFORM: _fit(RPI_GAP_POST_REFORM, 0.004),
        },
        reference,
        BEFORE_REFORM,
    )
    annual, _ = normal.step(0)
    shock = DrawSource(7, 4)
    np.testing.assert_allclose(annual, 0.02 + 0.01 * shock.normal("macro.cpi.shock", 0.0, 1.0))

    fat_fits = {
        CPI: _fit(CPI, 0.02, scale=0.01, model=YEARLY_AR1_FAT, tail_df=5.0),
        RPI_GAP_PRE_REFORM: _fit(RPI_GAP_PRE_REFORM, 0.01, model=YEARLY_INDEPENDENT),
        RPI_GAP_POST_REFORM: _fit(RPI_GAP_POST_REFORM, 0.004),
    }
    tails = macro.InflationProcess(fat_fits, DrawSource(7, 4), BEFORE_REFORM)
    fat_annual, _ = tails.step(0)
    expected = DrawSource(7, 4).standard_t("macro.cpi.shock", np.full(4, 5.0))
    np.testing.assert_allclose(fat_annual, 0.02 + 0.01 * expected)


def test_model_ids_match_the_fitting_code() -> None:
    """Check that the engine accepts the models the inflation fit saves."""
    assert macro.YEARLY_MODELS == (
        inflation_model.AR1_NORMAL,
        inflation_model.AR1_FAT,
        inflation_model.INDEPENDENT,
    )


def test_saved_fit_without_diagnostics_is_accepted(tmp_path: Path) -> None:
    """Check that closed-form fits read back from disk run in the engine."""
    fits = {k: read_fit(write_fit(v, tmp_path / f"{k}.json")) for k, v in _fits().items()}

    assert all(fit.diagnostics is None for fit in fits.values())
    result = run_simulation(SCENARIO, PRIORS, n_paths=10, months=14, fits=fits)
    assert result.name == SCENARIO.name


def test_reform_phases_in_on_the_calendar() -> None:
    """Check that trailing RPI moves to the post-reform gap from February 2030 to 2031."""
    cpi = _fit(CPI, 0.02, start=0.02)
    pre = _fit(RPI_GAP_PRE_REFORM, 0.01, start=0.01)
    post = _fit(RPI_GAP_POST_REFORM, 0.004, start=0.004)
    calendar = Calendar(CalendarMonth(2029, 1))
    _, history = _run(_fits(cpi, pre, post), 30, calendar=calendar)

    def trailing(year: int, month: int) -> float:
        return float(history[calendar.offset_of(CalendarMonth(year, month))].rpi.trailing[0])

    assert trailing(2030, 2) == pytest.approx(0.03)
    halfway = (1.03**0.5) * (1.024**0.5) - 1
    assert trailing(2030, 8) == pytest.approx(halfway)
    assert trailing(2031, 1) > 0.024
    assert trailing(2031, 2) == pytest.approx(0.024)

    later = Calendar(CalendarMonth(2030, 8))
    _, started = _run(_fits(cpi, pre, post), 1, calendar=later)
    assert started[0].rpi.trailing[0] == pytest.approx(halfway)


def test_partial_years_match_the_start_of_a_longer_run() -> None:
    """Check that a run ending mid-year uses the same inflation as a longer run."""
    fits = _fits(_fit(CPI, 0.02, 0.5, 0.015))
    _, short = _run(fits, 17)
    _, long = _run(fits, 36)

    np.testing.assert_array_equal(short[-1].cumulative, long[16].cumulative)
    np.testing.assert_array_equal(short[-1].rpi.trailing, long[16].rpi.trailing)


def test_spread_and_persistence_match_the_parameters() -> None:
    """Check that simulated yearly CPI has the configured spread and persistence."""
    n_paths, mean, persistence, scale = 20_000, 0.025, 0.5, 0.015
    _, history = _run(_fits(_fit(CPI, mean, persistence, scale, start=mean)), 12 * 12, n_paths)
    yearly = np.array([history[m].annual for m in range(0, 12 * 12, 12)])[4:]

    stationary = scale / np.sqrt(1 - persistence**2)
    assert yearly.mean() == pytest.approx(mean, abs=0.0005)
    assert yearly.std() == pytest.approx(stationary, rel=0.03)
    before, after = yearly[:-1] - mean, yearly[1:] - mean
    assert (before * after).sum() / (before * before).sum() == pytest.approx(persistence, abs=0.02)


def test_engine_uses_the_fits_and_the_scenario_calendar(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that the engine runs the fitted process on the scenario's calendar."""
    seen: list[Inflation] = []
    original = Macro.inflation

    def recording(self: Macro, month: int) -> Inflation:
        seen.append(original(self, month))
        return seen[-1]

    monkeypatch.setattr(Macro, "inflation", recording)
    scenario = dataclasses.replace(SCENARIO, calendar=Calendar(CalendarMonth(2031, 6)))
    fits = _fits(
        _fit(CPI, 0.05, start=0.05),
        _fit(RPI_GAP_PRE_REFORM, 0.01, start=0.01),
        _fit(RPI_GAP_POST_REFORM, 0.004, start=0.004),
    )
    fitted = run_simulation(scenario, PRIORS, n_paths=20, months=24, fits=fits)

    np.testing.assert_allclose(seen[0].annual, 0.05)
    np.testing.assert_allclose(seen[0].rpi.trailing, 0.054)
    other = run_simulation(scenario, PRIORS, n_paths=20, months=24, fits=_fits())
    assert fitted != other


def test_later_processes_plug_into_the_same_hook(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that another fitted process can join without changing the engine."""

    class Other:
        name = "other"
        drivers = ("other_driver",)

        def __init__(self, fits: dict[str, SavedFit], draws: DrawSource, calendar: Calendar):
            self.parameters = macro.sample_parameters(fits["other_driver"], draws)

    monkeypatch.setattr(macro, "FITTED_PROCESSES", (*macro.FITTED_PROCESSES, Other))
    model, history = _run(filled({"other_driver": _fit("other_driver", 0.1)}), 1)

    np.testing.assert_allclose(model.processes["other"].parameters["mean"], 0.1)
    assert history[0].rpi is not None


@pytest.mark.parametrize(
    ("fits", "message"),
    [
        ({CPI: _fit(CPI)}, "also needs"),
        (filled({"unknown": _fit("unknown")}), "No process uses"),
        (filled({CPI: _fit("other")}), "describes driver"),
        (_fits(_fit(CPI, model="other")), "model must be"),
        (_fits(_fit(CPI, persistence=1.0)), "persistence"),
        (_fits(_fit(CPI, scale=-0.1)), "shock_scale"),
        (_fits(_fit(CPI, model=YEARLY_AR1_FAT)), "tail_df"),
        (_fits(dataclasses.replace(_fit(CPI), initial_state={})), "initial_state"),
    ],
)
def test_invalid_fits_are_rejected(fits: dict[str, SavedFit], message: str) -> None:
    """Check that unusable fits raise a clear error."""
    with pytest.raises(FitError, match=message):
        Macro(PRIORS, DrawSource(7, 2), 2, fits, BEFORE_REFORM)


def test_fits_need_a_calendar_and_ordered_months() -> None:
    """Check that the fitted process needs a calendar and consecutive months."""
    with pytest.raises(FitError, match="calendar"):
        Macro(PRIORS, DrawSource(7, 2), 2, _fits())
    model = Macro(PRIORS, DrawSource(7, 2), 2, _fits(), BEFORE_REFORM)
    with pytest.raises(ValueError, match="expects month 0"):
        model.inflation(1)


def test_engine_does_not_import_pymc() -> None:
    """Check that importing the engine loads no PyMC or ArviZ."""
    code = (
        "import sys\n"
        "import household_planner.engine\n"
        "assert not {'pymc', 'arviz', 'pytensor'} & set(sys.modules)\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
