"""Tests for the investment models on synthetic data."""

import hashlib
import io
import zipfile
from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np
import pytest
import yaml

from household_planner import investment_model as im
from household_planner.calendar import CalendarMonth
from household_planner.config import DEFAULT_CONFIG_FOLDER, load_market_priors
from household_planner.fits import DataSource, ValidationResult, read_fit, write_fit
from household_planner.model_helpers import SPREAD_CHECK, Noise, crps, prefer_fat_tails

PRIORS = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")


def _inside(draws: np.ndarray, value: float) -> bool:
    low, high = np.percentile(draws, [5, 95])
    return bool(low <= value <= high)


def _standard(rng: np.random.Generator, n: int) -> np.ndarray:
    z = rng.standard_normal(n)
    return (z - z.mean()) / z.std()


def _series(values: np.ndarray, start: str = "1989-12") -> im.Series:
    year, month = map(int, start.split("-"))
    months = tuple(
        f"{year + (month - 1 + i) // 12}-{(month - 1 + i) % 12 + 1:02d}" for i in range(len(values))
    )
    return im.Series(months, np.asarray(values, dtype=float), "Synthetic", date(2100, 1, 1), "s-1")


def _record(seed: int = 0) -> im.LongRecord:
    rng = np.random.default_rng(seed)
    years = np.arange(1950, 2021)
    shape = (years.size, 4)
    source = DataSource(
        "Synthetic", CalendarMonth(1950, 1), CalendarMonth(2020, 12), date(2100, 1, 1), "s", 284
    )
    return im.LongRecord(
        years,
        rng.normal(0.10, 0.15, shape),
        rng.normal(0.06, 0.06, shape),
        np.full(shape, 0.04),
        rng.normal(0.0, 0.09, shape),
        source,
    )


def test_worked_examples() -> None:
    """Check the worked examples from the modeling note."""
    equity = {"mean": np.array([0.06]), "shock_scale": np.array([0.12])}
    monthly = np.expm1(im.log_returns(equity, np.array([[1.0]])))[0, 0]
    assert monthly == pytest.approx(np.expm1(0.005 + 0.12 / np.sqrt(12)))
    assert monthly == pytest.approx(0.0404, abs=1e-4)

    assert im.bond_return(0.04, 0.045, 8.0) == pytest.approx(0.04 / 12 - 0.04)
    assert im.bond_return(0.04, 0.045, 8.0) == pytest.approx(-0.0367, abs=1e-4)

    assert im.to_home_currency(0.10, -0.05) == pytest.approx(0.045)
    assert im.after_fee(0.0, 0.0012) == pytest.approx(-0.0001, abs=1e-6)


def test_noise_matches_its_distributions() -> None:
    """Check the gamma and inverse-Wishart samplers against their means."""
    noise = Noise(1, 20_000)
    gamma = noise.gamma(4.0)
    scale = np.array([[2.0, 0.5], [0.5, 1.0]])

    assert gamma.mean() == pytest.approx(4.0, rel=0.02)
    assert gamma.var() == pytest.approx(4.0, rel=0.05)
    np.testing.assert_allclose(noise.inverse_wishart(10, scale).mean(0), scale / 7, rtol=0.03)
    assert noise.student_t(5, 6.0).std() == pytest.approx(1.0, rel=0.05)


def test_equity_fit_recovers_known_parameters() -> None:
    """Check that the equity fit recovers means, volatilities, and correlation."""
    rng = np.random.default_rng(2)
    a, b = _standard(rng, 4_000), _standard(rng, 4_000)
    b = b - (a @ b) / a.size * a
    b = 0.8 * a + 0.6 * b / b.std()
    logs = 0.08 / 12 + 0.15 / np.sqrt(12) * np.column_stack([a, b])
    draws = im.fit_equity(logs, im.EQUITY_PRIOR, 2_000, seed=3)

    assert _inside(draws["mean"][:, 0], 0.08)
    assert _inside(draws["shock_scale"][:, 1], 0.15)
    assert _inside(draws["correlation"][:, 0, 1], 0.8)


def test_short_equity_series_stays_near_the_anchor() -> None:
    """Check that the long-run anchor holds the mean when data is short."""
    logs = (0.30 / 12 + 0.15 / np.sqrt(12) * _standard(np.random.default_rng(4), 120))[:, None]
    draws = im.fit_equity(logs, im.EQUITY_PRIOR, 2_000, seed=5)

    assert 0.08 < draws["mean"].mean() < 0.15


def test_exchange_rate_fit_recovers_volatility_without_trend() -> None:
    """Check that the exchange-rate fit recovers volatility and has no trend."""
    changes = 0.10 / np.sqrt(12) * _standard(np.random.default_rng(6), 2_000)
    draws = im.fit_exchange_rate(changes, im.FX_PRIOR, 2_000, seed=7)

    assert _inside(draws["shock_scale"], 0.10)
    assert np.all(draws["mean"] == 0.0)
    paths = im.exchange_rate_paths(draws, 0.8, np.zeros((3, 2_000)))
    np.testing.assert_allclose(paths, 0.8)


def test_yield_fit_recovers_known_parameters() -> None:
    """Check that the yield fit recovers its mean, persistence, and shock."""
    rng = np.random.default_rng(8)
    yields = np.empty(3_000)
    yields[0] = 0.04
    for i, shock in enumerate(_standard(rng, 2_999), start=1):
        yields[i] = 0.04 + 0.85 * (yields[i - 1] - 0.04) + 0.01 * shock
    draws = im.fit_yield(yields, im.BOND_PRIOR, 2_000, seed=9)

    assert _inside(draws["mean"], 0.04)
    assert _inside(draws["persistence"], 0.85)
    assert _inside(draws["shock_scale"], 0.01)


def test_monthly_yields_match_yearly_parameters() -> None:
    """Check that monthly yield paths reproduce the yearly persistence and shock."""
    n = 20_000
    draws = {
        "mean": np.full(n, 0.04),
        "persistence": np.full(n, 0.8),
        "shock_scale": np.full(n, 0.01),
    }
    paths = im.yield_paths(draws, 0.06, Noise(10, n).normal(12))

    assert paths[-1].mean() == pytest.approx(0.056, abs=0.0003)
    assert paths[-1].std() == pytest.approx(0.01, rel=0.03)
    walk = im.fit_yield_walk(np.array([0.04, 0.05, 0.04, 0.05]), im.BOND_PRIOR, 10, seed=11)
    assert np.all(walk["persistence"] == 1.0)
    np.testing.assert_allclose(im.yield_paths(walk, 0.05, np.zeros((2, 10))), 0.05)


def test_correlated_shocks_follow_the_correlation() -> None:
    """Check that correlated shocks have the requested correlation."""
    correlation = np.tile([[1.0, 0.6], [0.6, 1.0]], (1_000, 1, 1))
    raw = np.random.default_rng(12).standard_normal((100, 1_000, 2))
    shocks = im.correlated_shocks(correlation, raw)

    assert np.corrcoef(shocks.reshape(-1, 2).T)[0, 1] == pytest.approx(0.6, abs=0.01)


def test_fits_are_reproducible_and_reject_bad_input() -> None:
    """Check that the same seed repeats a fit and invalid data is refused."""
    changes = np.random.default_rng(13).normal(0, 0.02, 100)
    first, second = (im.fit_exchange_rate(changes, im.FX_PRIOR, 50, seed=14) for _ in range(2))

    np.testing.assert_array_equal(first["shock_scale"], second["shock_scale"])
    with pytest.raises(ValueError):
        im.fit_yield(np.array([0.01, np.nan, 0.02]), im.BOND_PRIOR, 10, seed=14)


def test_anchor_restates_real_returns_before_1990() -> None:
    """Check that the anchor uses real equity returns before 1990 plus 2% inflation."""
    record = _record()
    equity = np.where(record.years[:, None] < 1990, 1.04 * 1.05 - 1, 0.5)
    record = replace(record, equity=np.broadcast_to(equity, record.equity.shape))

    assert record.anchor() == pytest.approx(np.log(1.05 * 1.02))


def test_validation_helpers() -> None:
    """Check the forecast score, the tail estimate, and the fat-tail rule."""
    assert crps(np.array([0.0, 2.0]), 1.0) == pytest.approx(0.5)
    assert im.tail_df(np.random.default_rng(15).standard_t(5.0, 20_000)) == 5.0
    normal = (im.Backtest({"model": 1.0}, np.zeros(1), (0, 0)), [])
    small = (im.Backtest({"model": 0.98}, np.zeros(1), (0, 0)), [])
    large = (im.Backtest({"model": 0.9}, np.zeros(1), (0, 0)), [])
    failing = (large[0], [ValidationResult("x", "fail", "x", None, None)])

    assert not prefer_fat_tails(normal, small)
    assert prefer_fat_tails(normal, large)
    assert not prefer_fat_tails(normal, failing)


def test_predictive_checks_flag_a_wrong_model() -> None:
    """Check that a model with far too little spread fails the spread check."""
    rng = np.random.default_rng(16)
    observed = rng.normal(0.0, 0.04, 400)
    simulated = rng.normal(0.0, 0.04, (400, 500))

    assert im.predictive_checks(observed, simulated)[0].status == "pass"
    assert im.predictive_checks(observed, simulated / 10)[0].status == "fail"


def test_backtest_uses_only_earlier_months() -> None:
    """Check that each forecast starts after the months it was fitted on."""
    observed = np.random.default_rng(17).normal(0.0, 0.03, 12 * 22)
    origins: list[int] = []

    def forecaster(t: int, noise: Noise) -> np.ndarray:
        origins.append(t)
        return 0.03 * noise.normal(120)

    result = im.backtest(observed, forecaster, np.zeros((60, 200)), seed=18, n_paths=200)

    assert origins[0] == 120 and origins[-1] == observed.size - 12
    assert result.ranks.size == 12 and result.long_coverage[1] == 3
    assert len(im.backtest_checks(result)) == 7


def test_fit_investments_saves_every_fit(tmp_path: Path) -> None:
    """Check that the full fit produces saveable fits for each driver."""
    rng = np.random.default_rng(19)
    months = 12 * 21 + 1
    shared = rng.normal(0.007, 0.04, months)
    indices = {
        "first": _series(shared + rng.normal(0, 0.02, months)),
        "second": _series(shared + rng.normal(0, 0.02, months)),
    }
    gilt = _series(0.04 + 0.01 * np.sin(np.arange(months) / 20) + rng.normal(0, 0.002, months))
    rate = _series(0.8 * np.exp(np.cumsum(rng.normal(0, 0.025, months))))
    fits, backtests = im.fit_investments(
        indices, gilt, rate, _record(), PRIORS, n_draws=200, seed=20, backtest_paths=100
    )

    assert set(fits) == {
        "equity_first",
        "equity_second",
        "equity_correlation",
        "bond_returns",
        "usd_gbp",
    }
    assert fits["bond_returns"].initial_state["gilt_yield"] == gilt.values[-1]
    assert fits["usd_gbp"].initial_state["usd_to_gbp"] == rate.values[-1]
    assert f"first {im.EQUITY_FAT}" in backtests
    for driver, fit in fits.items():
        assert fit.diagnostics is None and fit.validation
        assert read_fit(write_fit(fit, tmp_path / f"{driver}.json")) == fit


def test_stored_gilt_yield_records_its_provenance() -> None:
    """Check that the stored gilt yield matches its metadata and licence."""
    meta = yaml.safe_load((im.DATA_FOLDER / "metadata.yaml").read_text(encoding="utf-8"))
    entry = meta["series"]["IUDMNZC"]
    series = im.load_gilt_yield()
    text = (im.DATA_FOLDER / entry["file"]).read_text(encoding="utf-8")

    assert len(series.months) == entry["observations"]
    assert (series.months[0], series.months[-1]) == (
        entry["period"]["start"],
        entry["period"]["end"],
    )
    assert hashlib.sha256(text.encode()).hexdigest() == entry["sha256"]
    assert entry["licence"]["name"] == "Open Government Licence v3.0"
    assert {p.name for p in im.DATA_FOLDER.iterdir()} == {"metadata.yaml", entry["file"]}
    assert all(local["licence"] for local in meta["local"].values())


def test_local_loaders_read_their_formats(tmp_path: Path) -> None:
    """Check the loaders for the locally downloaded series."""
    french = tmp_path / "french.zip"
    with zipfile.ZipFile(french, "w") as archive:
        archive.writestr(
            "f.csv", "Notes\n\n,Mkt-RF,RF\n199001, 1.00, 0.50\n199002,-2.00,0.50\n\n1990, 9, 9\n"
        )
    series = im.load_french(french, ["Mkt-RF", "RF"], "Synthetic")
    assert series.months == ("1990-01", "1990-02")
    np.testing.assert_allclose(series.values, [0.015, -0.015])

    fx = tmp_path / "fx.csv"
    fx.write_text("DATE,XUDLUSS\n30 Jan 1990,2.0\n31 Jan 1990,1.25\n01 Feb 1990,1.6\n")
    rate = im.load_exchange_rate(fx, "Synthetic")
    assert rate.months == ("1990-01",) and rate.values[0] == pytest.approx(0.8)

    book = tmp_path / "book.xlsx"
    rows = [["year", "iso", "eq_tr", "bond_tr", "cpi", "xrusd"]]
    for year, level in ((1949, 1.0), (1950, 1.1)):
        rows += [[year, "USA", 0.1, 0.05, 100 * level, 1.0], [year, "GBR", 0.2, 0.04, 100, level]]
    _write_xlsx(book, rows)
    record = im.load_long_record(book, "Synthetic")
    assert list(record.years) == [1950]
    np.testing.assert_allclose(record.equity, [[0.2, 0.1]])
    np.testing.assert_allclose(record.inflation, [[0.0, 0.1]])
    assert record.exchange[0, 0] == pytest.approx(1 / 1.1 - 1) and np.isnan(record.exchange[0, 1])


def _write_xlsx(path: Path, rows: list[list[object]]) -> None:
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    strings: list[str] = []
    body = []
    for i, row in enumerate(rows, start=1):
        cells = []
        for j, value in enumerate(row):
            ref = f"{chr(65 + j)}{i}"
            if isinstance(value, str):
                strings.append(value)
                cells.append(f'<c r="{ref}" t="s"><v>{len(strings) - 1}</v></c>')
            else:
                cells.append(f'<c r="{ref}"><v>{value}</v></c>')
        body.append(f"<row>{''.join(cells)}</row>")
    with zipfile.ZipFile(path, "w") as archive:
        shared = "".join(f"<si><t>{s}</t></si>" for s in strings)
        archive.writestr("xl/sharedStrings.xml", f"<sst {ns}>{shared}</sst>")
        archive.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}>{''.join(body)}</worksheet>")
        archive.writestr("docProps/core.xml", "<modified>2024-07-03T00:00:00Z</modified>")


def test_download_stays_outside_the_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that downloads go to a folder outside the repository."""
    monkeypatch.setattr(im, "urlopen", lambda request, timeout: io.BytesIO(b"data"))
    im.download(tmp_path / "local")

    assert (tmp_path / "local" / "XUDLUSS.csv").read_bytes() == b"data"
    with pytest.raises(ValueError, match="outside the repository"):
        im.download(im.DATA_FOLDER)


def _equity_checks(gap: float) -> dict[str, ValidationResult]:
    rng = np.random.default_rng(21)
    observed = rng.normal(0.02, 0.04, 12 * 20)
    simulated = rng.normal(0.005, 0.04, (120, 2_000))
    record = {
        years: np.percentile(im.annualized(simulated[: 12 * years]), [10, 50, 90]) + gap
        for years in (1, 5, 10)
    }
    return {c.name: c for c in im.range_checks(observed, simulated, record, equity=True)}


@pytest.mark.parametrize(
    ("gap", "five", "ten"), [(0.01, "pass", "pass"), (0.02, "pass", "fail"), (0.04, "fail", "fail")]
)
def test_equity_medians_follow_the_long_record(gap: float, five: str, ten: str) -> None:
    """Check the equity median limits and that the other comparisons are informational."""
    checks = _equity_checks(gap)

    assert checks["5-year median"].status == five
    assert checks["10-year median"].status == ten
    for name in ("1-year median", "1-year median since 1990", "5-year median since 1990"):
        assert checks[name].status == "pass" and "information only" in checks[name].detail


def test_fixed_assumptions_are_informational() -> None:
    """Check that a worse score than the fixed assumptions does not fail."""
    scores = {
        "model": 1.0,
        "historical distribution": 2.0,
        "historical mean": 2.0,
        "fixed assumptions": 0.5,
    }
    checks = im.backtest_checks(im.Backtest(scores, np.linspace(0.05, 0.95, 20), (0, 0)))
    fixed = next(c for c in checks if c.name == "Backtest against the fixed assumptions")

    assert fixed.status == "pass" and "information only" in fixed.detail


def test_accepted_limits_become_warnings() -> None:
    """Check that accepted failures warn and other failures stay failures."""
    checks = [
        ValidationResult(name, status, "x.", 1.0, None)
        for name, status in (
            ("Largest monthly move", "fail"),
            ("Fat tails", "pass"),
            (SPREAD_CHECK, "fail"),
            ("Spread", "fail"),
        )
    ]
    us = im.accept_limits(checks, im.EQUITY_NORMAL, "us_large_cap")
    other = im.accept_limits(checks, im.EQUITY_NORMAL, "developed")
    fat = im.accept_limits(checks, im.EQUITY_FAT, "developed")

    assert [c.status for c in us] == ["warn", "warn", "warn", "fail"]
    assert other[2].status == "fail" and fat[1].status == "pass"
    assert "Accepted limit" in us[0].detail
    assert im._evidence(us[:3], 400) == "moderate"
    assert im._evidence(fat[1:2], 400) == "strong"


def test_later_months_leave_earlier_forecasts_unchanged() -> None:
    """Check that changing later observations does not change earlier forecasts."""
    observed = np.random.default_rng(22).normal(0.0, 0.03, 12 * 20)
    changed = observed.copy()
    changed[180:] += 0.05

    def forecasts(logs: np.ndarray) -> list[np.ndarray]:
        seen: list[np.ndarray] = []

        def forecaster(t: int, noise: Noise) -> np.ndarray:
            draws = im.fit_exchange_rate(logs[:t], im.FX_PRIOR, noise.size, t)
            seen.append(im.log_returns(draws, noise.normal(120)))
            return seen[-1]

        im.backtest(logs, forecaster, np.zeros((60, 50)), seed=23, n_paths=50)
        return seen

    before, after = forecasts(observed), forecasts(changed)
    np.testing.assert_array_equal(before[:6], after[:6])
    assert not np.array_equal(before[6], after[6])


def test_bonds_fall_back_to_a_random_walk_yield(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that a poor bond forecast score falls back to the random-walk yield."""
    monkeypatch.setattr(im.Backtest, "ratio", lambda self, benchmark: 2.0)
    months = 12 * 16 + 1
    rng = np.random.default_rng(24)
    gilt = _series(0.04 + 0.01 * np.sin(np.arange(months) / 20) + rng.normal(0, 0.002, months))
    fit = im._fit_bonds(gilt, _record(), np.zeros((60, 50)), 50, 25, {})

    assert fit.model == im.BOND_WALK


def test_invalid_inputs_raise_clear_errors(tmp_path: Path) -> None:
    """Check that gaps, short histories, and invalid settings are refused."""
    series = _series(np.ones(3))
    with pytest.raises(ValueError, match="consecutive month"):
        replace(series, months=("1990-01", "1990-02", "1990-04"))
    with pytest.raises(ValueError, match="at least 15 years"):
        im.backtest(np.zeros(120), lambda t, n: n.normal(120), np.zeros((60, 5)), 1, 5)
    with pytest.raises(ValueError, match="one draw"):
        im.fit_exchange_rate(np.zeros(5), im.FX_PRIOR, 0, seed=1)
    with pytest.raises(ValueError, match="annual fee"):
        im.after_fee(0.0, 1.5)
    with pytest.raises(ValueError, match="Unknown fixed assumption"):
        im.fixed_assumption_logs(PRIORS, "gold", 1, 1, 1)
    fx = tmp_path / "fx.csv"
    fx.write_text("DATE,XUDLUSS\n01 Feb 1990,1.6\n31 Jan 1990,1.25\n30 Jan 1990,2.0\n")
    assert im.load_exchange_rate(fx, "Synthetic").values[0] == pytest.approx(0.8)
    fx.write_text("DATE,XUDLUSS\n")
    with pytest.raises(ValueError, match="no complete month"):
        im.load_exchange_rate(fx, "Synthetic")


def test_provenance_keeps_the_retrieval_date(tmp_path: Path) -> None:
    """Check that provenance is written and keeps the retrieval date of the same version."""
    (tmp_path / "XUDLUSS.csv").write_text("data")
    source = _series(np.ones(3)).data_source()
    path = im.write_provenance(tmp_path, {"usd_gbp": source})
    saved = yaml.safe_load(path.read_text())
    saved["series"]["usd_gbp"]["retrieval_date"] = "2020-01-01"
    path.write_text(yaml.safe_dump(saved))
    im.write_provenance(tmp_path, {"usd_gbp": source})
    entry = yaml.safe_load(path.read_text())["series"]["usd_gbp"]

    assert entry["retrieval_date"] == "2020-01-01" and entry["licence"]
