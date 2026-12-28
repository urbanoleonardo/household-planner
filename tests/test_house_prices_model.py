"""Tests for the yearly house price model on synthetic data."""

import hashlib
from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np
import pytest
import yaml

from household_planner.config import DEFAULT_CONFIG_FOLDER, load_market_priors
from household_planner.fits import ValidationResult, read_fit, write_fit
from household_planner.house_prices_model import (
    AR1_NORMAL,
    DATA_FOLDER,
    HOUSE_PRICE_PRIOR,
    INDEPENDENT,
    PROPERTY_TYPES,
    UNITED_KINGDOM,
    HouseSeries,
    backtest,
    backtest_checks,
    blend_prior,
    evidence_strength,
    fit_house_prices,
    fixed_assumption_paths,
    load_house_prices,
    load_local_area,
    load_long_record,
    local_weight,
    main,
    nominal_growth,
    predictive_checks,
    prior_check,
    range_checks,
    real_growth,
    recovery_check,
    simulate_growth,
    splice,
)
from household_planner.inflation_model import Series, expected_next, load_series
from household_planner.model_helpers import fit_ar1

PRIORS = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
ROOT = f"{UNITED_KINGDOM}.all"


def _fixed(mean: float, persistence: float, scale: float, n: int = 1) -> dict[str, np.ndarray]:
    return {
        "mean": np.full(n, mean),
        "persistence": np.full(n, persistence),
        "shock_scale": np.full(n, scale),
    }


def _synthetic(years: int, seed: int = 0, mean=0.02, persistence=0.5, scale=0.06) -> np.ndarray:
    return simulate_growth(_fixed(mean, persistence, scale), mean, years, seed)[:, 0]


def _series(rates: np.ndarray, area: str = UNITED_KINGDOM, group: str | None = None) -> HouseSeries:
    months = tuple(f"{1996 + i}-10" for i in range(rates.size + 1))
    prices = 100.0 * np.concatenate([[1.0], np.cumprod(1.02 * (1.0 + rates))])
    return HouseSeries(area, "all", months, prices, "Synthetic", date(2100, 1, 1), "s-1", group)


def _cpi(years: int) -> Series:
    months = tuple(f"{1996 + i}-10" for i in range(years + 1))
    return Series(months, 100.0 * 1.02 ** np.arange(years + 1), "CPI", date(2100, 1, 1), "c-1")


def test_worked_example() -> None:
    """Check the worked example from the modeling note."""
    real = expected_next(0.02, 0.5, 0.06)
    nominal = nominal_growth(real, 0.02)

    assert real == pytest.approx(0.04)
    assert nominal == pytest.approx(0.0608)
    assert 300_000.0 * (1.0 + nominal) == pytest.approx(318_240.0)


def test_blend_worked_example() -> None:
    """Check the blend weight example from the modeling note."""
    assert local_weight(15) == pytest.approx(0.5)
    assert local_weight(30) == pytest.approx(2 / 3)


def test_real_growth_removes_inflation() -> None:
    """Check that real growth is house price growth after CPI."""
    months, growth = real_growth(_series(np.array([0.01, -0.03, 0.05])), _cpi(3))

    assert months == ("1997-10", "1998-10", "1999-10")
    np.testing.assert_allclose(growth, [0.01, -0.03, 0.05])
    with pytest.raises(ValueError, match="no value"):
        real_growth(_series(np.zeros(4)), _cpi(3))


def test_splice_joins_series_at_the_overlap() -> None:
    """Check that the older series is scaled onto the newer one."""
    assert splice({1968: 50.0, 1969: 100.0}, {1969: 200.0, 1970: 220.0}) == {
        1968: 100.0,
        1969: 200.0,
        1970: 220.0,
    }
    with pytest.raises(ValueError):
        splice({1960: 1.0}, {1969: 2.0})


def test_parameter_recovery_and_prior_check() -> None:
    """Check that known parameters are recovered and the prior is plausible."""
    assert recovery_check(2026).status == "pass"
    assert prior_check(HOUSE_PRICE_PRIOR, 1).status == "pass"
    assert prior_check(replace(HOUSE_PRICE_PRIOR, shock_sd=0.5), 1).status == "fail"


def test_blend_pulls_a_short_series_toward_its_group() -> None:
    """Check that a local fit lies between its group and its own data."""
    prior = blend_prior(_fixed(0.02, 0.5, 0.06))
    local = _synthetic(16, seed=3, mean=0.10)
    draws = fit_ar1(local, prior, 2_000, seed=4)

    assert 0.02 < draws["mean"].mean() < local.mean()
    assert prior.mean == pytest.approx(0.02)


def test_simulation_matches_its_parameters() -> None:
    """Check that simulated growth has the configured mean and spread."""
    paths = simulate_growth(_fixed(0.03, 0.5, 0.05, 20_000), 0.03, 20, seed=5)

    assert paths[-1].mean() == pytest.approx(0.03, abs=0.002)
    assert paths[-1].std() == pytest.approx(0.05 / np.sqrt(0.75), rel=0.03)


def test_predictive_checks_flag_a_wrong_model() -> None:
    """Check that a model with far too little spread fails the spread check."""
    rates = _synthetic(30, seed=7)
    draws = fit_ar1(rates, HOUSE_PRICE_PRIOR, 1_000, seed=8)
    narrow = draws | {"shock_scale": draws["shock_scale"] / 10}

    assert predictive_checks(rates, draws, seed=9)[0].status == "pass"
    assert predictive_checks(rates, narrow, seed=9)[0].status == "fail"


def test_backtest_scores_every_benchmark() -> None:
    """Check that the backtest scores the model and each benchmark."""
    fixed = fixed_assumption_paths(PRIORS, 5, 300, seed=10)
    result, errors = backtest(
        _synthetic(25, seed=11),
        lambda p, s: fit_ar1(p, HOUSE_PRICE_PRIOR, 300, s),
        fixed,
        12,
        300,
    )
    names = [check.name for check in backtest_checks(result, errors)]

    assert fixed.shape == (5, 300)
    assert result.forecasts == 15
    assert result.long_coverage[1] == 6
    assert set(errors) == set(result.scores)
    assert "Spread across the forecast distribution" in names
    assert "10-year coverage" in names
    centered = replace(result, coverage={0.5: 15, 0.8: 0}, positions=(0.5,) * 15)
    statuses = {c.name: c.status for c in backtest_checks(centered, errors)}
    assert statuses["50% interval coverage"] == "warn"
    assert statuses["Spread across the forecast distribution"] == "warn"
    assert statuses["80% interval coverage"] == "fail"
    with pytest.raises(ValueError):
        backtest(np.zeros(12), lambda p, s: {}, fixed, 1)


def test_range_checks_cover_each_horizon() -> None:
    """Check that range checks report medians and widths at 1, 5, and 10 years."""
    checks = range_checks(_fixed(0.02, 0.5, 0.06, 2_000), _synthetic(30), _synthetic(70, 1), 2)

    assert [c.name for c in checks] == [
        f"{y}-year {kind}" for y in (1, 5, 10) for kind in ("median", "width")
    ]


def test_evidence_strength() -> None:
    """Check the evidence labels."""
    assert evidence_strength(30, None, []) == "strong"
    accepted = ValidationResult("50% interval coverage", "warn", "Accepted.", 16, None)
    assert evidence_strength(30, None, [accepted]) == "moderate"
    assert evidence_strength(30, 0.6, []) == "moderate"
    assert evidence_strength(20, None, []) == "moderate"
    assert evidence_strength(10, None, []) == "limited"
    assert evidence_strength(30, 0.4, []) == "limited"


def test_fit_saves_a_blended_series(tmp_path: Path) -> None:
    """Check that a blended fit can be saved and read back."""
    rates = _synthetic(30, seed=13)
    local = _series(rates + 0.01, "E12000007", ROOT)
    series = {ROOT: _series(rates), local.key: local}
    fit, backtests = fit_house_prices(
        series, _cpi(30), _synthetic(70, 14), PRIORS, local.key, 300, 15, 300
    )

    assert fit.driver == "house_prices.E12000007.all"
    assert fit.model in (AR1_NORMAL, INDEPENDENT) and fit.model in backtests
    assert fit.diagnostics is None
    assert len(fit.data) == 3
    assert fit.initial_state["real_growth"] == pytest.approx(rates[-1] + 0.01)
    assert read_fit(write_fit(fit, tmp_path / "fit.json")) == fit


def test_short_series_is_fitted_without_a_backtest() -> None:
    """Check that a short local series still gets a fit."""
    rates = _synthetic(30, seed=16)
    full = _series(rates, "E09000001", ROOT)
    short = replace(full, months=full.months[-9:], prices=full.prices[-9:])
    series = {ROOT: _series(rates), short.key: short}
    fit, backtests = fit_house_prices(
        series, _cpi(30), _synthetic(70, 17), PRIORS, short.key, 200, 18, 200
    )

    assert not backtests
    assert fit.evidence_strength == "limited"


def test_local_area_is_read_from_a_full_file(tmp_path: Path) -> None:
    """Check that another area can be read from a downloaded UK HPI file."""
    months = load_house_prices()[ROOT].months
    path = tmp_path / "hpi.csv"
    lines = [",".join(["Date", "AreaCode", *PROPERTY_TYPES.values()])]
    for i, month in enumerate(months):
        year, mm = month.split("-")
        lines.append(",".join([f"01/{mm}/{year}", "X1", *[str(100 + i)] * len(PROPERTY_TYPES)]))
    path.write_text("\n".join(lines), encoding="utf-8")
    local = load_local_area(path, "X1", UNITED_KINGDOM, date(2100, 1, 1), "v1")

    assert local["X1.all"].broader_group == ROOT
    assert local["X1.flat"].broader_group == "X1.all"
    assert local["X1.all"].months == months
    with pytest.raises(ValueError):
        load_local_area(path, "X2", UNITED_KINGDOM, date(2100, 1, 1), "v1")


def test_volatile_series_keeps_a_finite_score() -> None:
    """Check that growth below -100% is floored and the backtest score stays finite."""
    fixed = fixed_assumption_paths(PRIORS, 5, 200, seed=19)
    volatile = _fixed(0.0, 0.5, 0.8, 200)
    result, _ = backtest(_synthetic(20, seed=20), lambda p, s: volatile, fixed, 21, 200)

    assert simulate_growth(volatile, 0.0, 5, 22).min() == pytest.approx(-0.99)
    assert np.isfinite(result.scores["model"])


def test_hpi_file_refuses_a_stored_area(tmp_path: Path) -> None:
    """Check that a downloaded file cannot replace a stored area."""
    options = ["--hpi-file", "hpi.csv", "--broader-group", "E12000007"]
    options += ["--release-date", "2100-01-01", "--version", "v1"]
    for area in ([], ["--area", "E12000007"]):
        with pytest.raises(SystemExit):
            main([str(tmp_path), *options, *area])
    with pytest.raises(ValueError, match="already stored"):
        load_local_area(tmp_path / "x.csv", UNITED_KINGDOM, UNITED_KINGDOM, date(2100, 1, 1), "v")


def test_invalid_local_series_are_refused() -> None:
    """Check that stale, gappy, and one-price local series fail clearly."""
    rates = _synthetic(30, seed=23)
    full = _series(rates, "X1", ROOT)
    cases = {
        "ends in": (slice(0, -2), "group ends"),
        "gap": (np.r_[0:10, 11:31], "missing a year"),
        "one price": (slice(-1, None), "at least three"),
    }
    for index, message in cases.values():
        local = replace(full, months=tuple(np.array(full.months)[index]), prices=full.prices[index])
        series = {ROOT: _series(rates), local.key: local}
        with pytest.raises(ValueError, match=message):
            fit_house_prices(series, _cpi(30), _synthetic(70), PRIORS, local.key, 100, 24, 100)


def test_stored_data_matches_its_metadata() -> None:
    """Check the stored public series against their recorded provenance."""
    meta = yaml.safe_load((DATA_FOLDER / "metadata.yaml").read_text(encoding="utf-8"))["datasets"]
    for entry in meta.values():
        digest = hashlib.sha256((DATA_FOLDER / entry["file"]).read_bytes()).hexdigest()
        assert digest == entry["sha256"]
        assert entry["licence"]["name"] == "Open Government Licence v3.0"
        assert entry["release_date"] <= entry["retrieval_date"] and entry["version"]
    series = load_house_prices()
    for area, info in meta["uk_hpi"]["areas"].items():
        for kind, period in info["series"].items():
            months = series[f"{area}.{kind}"].months
            assert (months[0], months[-1], len(months)) == (
                period["start"],
                period["end"],
                period["observations"],
            )
    inflation = load_series()
    assert real_growth(series[ROOT], inflation["D7BT"])[1].size == 30
    assert load_long_record(inflation["CDKO"]).size == 2025 - 1950 + 1
