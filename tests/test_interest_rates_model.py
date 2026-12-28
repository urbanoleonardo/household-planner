"""Tests for the yearly interest rate models on synthetic data."""

import hashlib
from datetime import date
from pathlib import Path

import numpy as np
import pytest
import yaml

from household_planner import interest_rates_model as rates
from household_planner.config import DEFAULT_CONFIG_FOLDER, load_market_priors
from household_planner.fits import ValidationResult, read_fit, write_fit
from household_planner.inflation_model import Series
from household_planner.model_helpers import Backtest

PRIORS = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")


def _draws(n: int = 1, **values: float) -> dict[str, np.ndarray]:
    return {name: np.full(n, value) for name, value in values.items()}


def _inside(draws: np.ndarray, value: float) -> bool:
    low, high = np.percentile(draws, [5, 95])
    return bool(low <= value <= high)


def _months(years: int, start: int = 1996) -> tuple[str, ...]:
    return tuple(f"{start + i // 12}-{i % 12 + 1:02d}" for i in range(12 * years))


def _series(yearly: np.ndarray) -> rates.RateSeries:
    return rates.RateSeries(
        _months(yearly.size), np.repeat(yearly, 12), "Synthetic", date(2100, 1, 1), "synthetic-1"
    )


def _path(draws: dict[str, np.ndarray], years: int, seed: int, driver=None) -> np.ndarray:
    shocks = np.random.default_rng(seed).standard_normal((years, 1))
    start = float(draws["mean"][0])
    return rates.simulate(draws, start, shocks, None if driver is None else driver[:, None])[:, 0]


def test_worked_example() -> None:
    """Check the worked example from the modeling note."""
    bank = _draws(mean=0.02, persistence=0.8, shock_scale=0.01, inflation_response=0.2)
    next_bank = rates.next_rate(bank, 0.04, driver=0.04)
    savings = _draws(mean=0.015, persistence=0.5, shock_scale=0.004, bank_rate_response=0.25)
    savings_spread = rates.next_rate(savings, 0.02, driver=next_bank)

    assert next_bank[0] == pytest.approx(0.040)
    assert rates.mortgage_rate(next_bank, np.array([0.012]), 0.002)[0] == pytest.approx(0.054)
    assert savings_spread[0] == pytest.approx(0.020)
    assert rates.savings_rate(next_bank, savings_spread)[0] == pytest.approx(0.020)


def test_rates_do_not_fall_below_zero() -> None:
    """Check that every interest rate is floored at zero."""
    assert rates.bank_rate(np.array([-0.01]))[0] == 0.0
    assert rates.mortgage_rate(np.array([0.0]), np.array([-0.01]))[0] == 0.0
    assert rates.savings_rate(np.array([0.01]), np.array([0.02]))[0] == 0.0


def test_yearly_months_end_in_the_latest_month() -> None:
    """Check that one month per year is taken from the start year."""
    assert rates.yearly_months("1999-11") == ("1997-11", "1998-11", "1999-11")


def test_inflation_linked_fit_recovers_known_parameters() -> None:
    """Check that the Bank Rate fit recovers the parameters that made the data."""
    rng = np.random.default_rng(1)
    cpi = 0.02 + 0.015 * rng.standard_normal(3_000)
    truth = _draws(mean=0.03, persistence=0.7, shock_scale=0.01, inflation_response=0.3)
    values = _path(truth, cpi.size, 2, cpi)
    draws = rates.fit_rate(
        values, rates.BANK_RATE_PRIOR, 2_000, 3, rates.INFLATION_LINKED, rates.INFLATION_LINK, cpi
    )

    for name, value in truth.items():
        assert _inside(draws[name], float(value[0])), name


def test_spread_fits_recover_known_parameters() -> None:
    """Check that the plain, linked, and independent spread fits recover their parameters."""
    bank = 0.03 + 0.02 * np.random.default_rng(4).standard_normal(3_000)
    linked = _draws(mean=0.01, persistence=0.5, shock_scale=0.004, bank_rate_response=0.3)
    values = _path(linked, bank.size, 6, bank)
    draws = rates.fit_rate(
        values,
        rates.SAVINGS_SPREAD_PRIOR,
        2_000,
        6,
        rates.BANK_RATE_LINKED,
        rates.BANK_RATE_LINK,
        bank,
    )
    for name, value in linked.items():
        assert _inside(draws[name], float(value[0])), name

    plain = _draws(mean=0.012, persistence=0.5, shock_scale=0.008)
    draws = rates.fit_rate(_path(plain, 3_000, 11), rates.MORTGAGE_SPREAD_PRIOR, 2_000, 8)
    for name, value in plain.items():
        assert _inside(draws[name], float(value[0])), name

    noise = np.random.default_rng(9).standard_normal(3_000)
    draws = rates.fit_rate(
        0.01 + 0.005 * (noise - noise.mean()) / noise.std(),
        rates.MORTGAGE_SPREAD_PRIOR,
        2_000,
        10,
        rates.INDEPENDENT,
    )
    assert _inside(draws["mean"], 0.01) and _inside(draws["shock_scale"], 0.005)


def test_fits_skip_missing_years_and_reject_bad_input() -> None:
    """Check that leading gaps are skipped, fits repeat, and bad input is refused."""
    values = _path(_draws(mean=0.01, persistence=0.5, shock_scale=0.005), 30, 11)
    padded = np.concatenate([[np.nan, np.nan], values])
    first = rates.fit_rate(values, rates.MORTGAGE_SPREAD_PRIOR, 100, 12)
    second = rates.fit_rate(padded, rates.MORTGAGE_SPREAD_PRIOR, 100, 12)

    np.testing.assert_allclose(first["mean"], second["mean"])
    with pytest.raises(ValueError, match="Unknown"):
        rates.fit_rate(values, rates.MORTGAGE_SPREAD_PRIOR, 10, 12, "other")
    with pytest.raises(ValueError, match="driver"):
        rates.fit_rate(values, rates.BANK_RATE_PRIOR, 10, 12, rates.AR1, rates.INFLATION_LINK)
    with pytest.raises(ValueError, match="driver"):
        rates.next_rate(
            _draws(mean=0.0, persistence=0.5, shock_scale=0.0, inflation_response=0.1), 0.0
        )


def test_ltv_premium_scales_the_profile() -> None:
    """Check that each loan takes its band's share of the LTV premium level."""
    profile = np.array([-0.1, 0.0, 0.2, 0.5, 1.0])
    premiums = np.array([0.01, 0.02, 0.03])[:, None] * profile
    found, level = rates.ltv_profile(premiums)
    draws = {"profile": np.tile(found / found[-1], (4, 1))}
    ltv = np.array([0.5, 0.75, 0.8, 0.97])

    np.testing.assert_allclose(level * found[-1], [0.01, 0.02, 0.03])
    np.testing.assert_allclose(
        rates.ltv_premium(draws, np.full(4, 0.01), ltv), [-0.001, 0.0, 0.002, 0.01]
    )
    assert np.all(rates.ltv_premium(draws, np.full(4, -0.01), ltv) == 0.0)


def test_predictive_checks_flag_a_wrong_model() -> None:
    """Check that a model with far too little spread fails the spread check."""
    truth = _draws(mean=0.03, persistence=0.6, shock_scale=0.01)
    observed = _path(truth, 30, 13)
    shocks = np.random.default_rng(14).standard_normal((30, 1_000))
    wide = _draws(1_000, mean=0.03, persistence=0.6, shock_scale=0.01)
    narrow = wide | {"shock_scale": wide["shock_scale"] / 10}

    good = rates.predictive_checks(observed, rates.simulate(wide, 0.03, shocks))
    bad = rates.predictive_checks(observed, rates.simulate(narrow, 0.03, shocks))
    assert (good[0].status, bad[0].status) == ("pass", "fail")


def test_richer_model_needs_a_clear_gain() -> None:
    """Check that a richer model is kept only with a clear improvement."""
    failed = (ValidationResult("x", "fail", "x", None, None),)

    def result(
        score: float, checks: tuple[ValidationResult, ...] = ()
    ) -> tuple[Backtest, list[ValidationResult]]:
        return Backtest({"model": score}, {}, 0), list(checks)

    assert not rates.prefer_richer(result(1.0), result(0.98))
    assert rates.prefer_richer(result(1.0), result(0.9))
    assert rates.prefer_richer(result(1.0, failed), result(0.99))
    assert not rates.prefer_richer(result(1.0), result(0.9, failed))


def test_backtest_checks_cover_each_rule() -> None:
    """Check that a backtest scores every benchmark and reports each check."""
    values = _path(_draws(mean=0.03, persistence=0.7, shock_scale=0.01), 24, 15)
    fixed = rates.fixed_paths(PRIORS, 200, 16)["mortgage_rate"]
    rng = np.random.default_rng(17)
    result = rates.backtest(
        values, lambda t, y: values[t - 1] + rng.normal(0, 0.01, (y, 200)), fixed, 18
    )

    assert result.forecasts == 14 and result.long_coverage[1] == 5
    assert set(result.scores) == {
        "model",
        "historical distribution",
        "historical mean",
        "random walk",
        "fixed assumptions",
    }
    assert len(rates.backtest_checks(result)) == 8


def test_backtest_checks_follow_the_accepted_rules() -> None:
    """Check that fixed assumptions are informational and an accepted spread limit warns."""
    scores = {"model": 1.0, "historical distribution": 2.0, "fixed assumptions": 0.5}
    scores |= {"random walk": 2.0, "historical mean": 2.0}
    result = Backtest(scores, {0.5: 10, 0.8: 16}, 20, (0.3,) * 20, (0, 0))
    strict = {c.name: c.status for c in rates.backtest_checks(result)}
    accepted = {c.name: c.status for c in rates.backtest_checks(result, accepted_spread=True)}
    spread = "Spread across the forecast distribution"

    assert strict["Backtest against the fixed assumptions"] == "warn"
    assert (strict[spread], accepted[spread]) == ("fail", "warn")
    assert rates._evidence(30, rates.backtest_checks(result, accepted_spread=True)) == "moderate"
    assert rates._evidence(30, []) == "strong"


def test_width_is_judged_against_simulated_histories() -> None:
    """Check that history's width must lie inside the widths of simulated histories."""
    observed = _path(_draws(mean=0.03, persistence=0.6, shock_scale=0.01), 30, 23)
    shocks = np.random.default_rng(24).standard_normal((30, 500))
    draws = _draws(500, mean=0.03, persistence=0.6, shock_scale=0.01)
    histories = rates.simulate(draws, 0.03, shocks)
    narrow = rates.simulate(draws | {"shock_scale": draws["shock_scale"] / 10}, 0.03, shocks)

    def widths(simulated: np.ndarray) -> list[str]:
        checks = rates.range_checks(histories[:10], _series(observed), None, observed, simulated)
        return [c.status for c in checks if c.name in ("1-year width", "5-year width")]

    assert widths(histories) == ["pass", "pass"]
    assert widths(narrow) == ["fail", "fail"]


def test_fit_interest_rates_saves_four_fits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that the full fit produces saveable fits for every interest rate driver."""
    monkeypatch.setattr(rates, "BACKTEST_PATHS", 100)
    years = 31
    rng = np.random.default_rng(19)
    cpi = 0.02 + 0.01 * rng.standard_normal(years)
    bank = np.maximum(_path(_draws(mean=0.03, persistence=0.7, shock_scale=0.01), years, 20), 0)
    mortgage = bank + _path(_draws(mean=0.012, persistence=0.5, shock_scale=0.005), years, 21)
    premium = 0.01 + 0.003 * rng.standard_normal(years)
    shares = {60: -0.1, 75: 0.0, 85: 0.2, 90: 0.5, 95: 1.0}
    series = {
        rates.BANK_RATE_SERIES: _series(bank),
        rates.SAVINGS_SERIES: _series(0.5 * bank + 0.005 + 0.001 * rng.standard_normal(years)),
    }
    for ltv, series_id in rates.MORTGAGE_SERIES.items():
        series[series_id] = _series(mortgage + shares[ltv] * premium)
    index = np.repeat(100.0 * np.cumprod(1.0 + cpi), 12)
    cpi_series = Series(_months(years), index, "Synthetic", date(2100, 1, 1), "synthetic-1")
    record = {name: _series(bank) for name in rates.LONG_RECORD_SERIES.values()}

    fits, backtests = rates.fit_interest_rates(series, cpi_series, PRIORS, record, 200, 22)

    assert set(fits) == {"bank_rate", "mortgage_spread", "savings_spread", "ltv_premium"}
    assert {"bank_rate", "mortgage_rate", "savings_rate"} <= set(backtests)
    assert fits["bank_rate"].initial_state["bank_rate"] == pytest.approx(bank[-1])
    np.testing.assert_allclose(fits["ltv_premium"].draws["profile"][0], list(shares.values()))
    for driver, fit in fits.items():
        assert fit.diagnostics is None and fit.validation
        assert read_fit(write_fit(fit, tmp_path / f"{driver}.json")) == fit


def test_stored_series_record_their_provenance() -> None:
    """Check that each stored public series has its source, dates, version, and licence."""
    meta = yaml.safe_load((rates.DATA_FOLDER / "metadata.yaml").read_text(encoding="utf-8"))
    expected = {rates.BANK_RATE_SERIES, rates.SAVINGS_SERIES, *rates.MORTGAGE_SERIES.values()}
    loaded = rates.load_rates()

    assert set(meta["series"]) == expected
    for series_id, entry in meta["series"].items():
        series = loaded[series_id]
        text = (rates.DATA_FOLDER / entry["file"]).read_bytes()
        assert hashlib.sha256(text).hexdigest() == entry["sha256"]
        assert (series.months[0], series.months[-1]) == tuple(entry["period"].values())
        assert len(series.months) == entry["observations"]
        assert entry["release_date"] <= entry["retrieval_date"]
        assert entry["licence"]["name"] == "Open Government Licence v3.0"
        assert np.all((series.rates >= 0) & (series.rates < 0.25))
