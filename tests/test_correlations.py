"""Tests for correlated driver shocks and the linked bond yield, on synthetic data."""

import subprocess
import sys
from dataclasses import replace
from datetime import date
from typing import Any

import numpy as np
import pytest

from household_planner import correlations as c
from household_planner import macro
from household_planner.calendar import Calendar, CalendarMonth
from household_planner.config import (
    BOND_INDEX,
    DEFAULT_CONFIG_FOLDER,
    EQUITY_INDICES,
    load_market_priors,
)
from household_planner.config_io import REPOSITORY_ROOT
from household_planner.draws import DrawSource
from household_planner.engine import run_simulation
from household_planner.events.scenario import load_scenarios
from household_planner.fits import DataSource, FitError, SavedFit, read_fit, write_fit
from household_planner.house_prices import DEFAULT_AREA, DEFAULT_PROPERTY_TYPE, driver_id
from household_planner.investments import (
    BOND_AR1,
    CORRELATION_MODEL,
    DEFAULT_INDEX,
    EQUITY_CORRELATION,
    EQUITY_NORMAL,
    FX_WALK,
    USD_GBP,
    InvestmentProcess,
    bond_return,
)
from household_planner.macro import Macro
from household_planner.model_helpers import data_source
from household_planner.rates import BANK_RATE, LTV_PREMIUM, MORTGAGE_SPREAD, SAVINGS_SPREAD
from household_planner.result import PER_PATH_WEALTH

PRIORS = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
SCENARIO = load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")[0]
CALENDAR = Calendar(CalendarMonth(2030, 1))
HOUSE = driver_id(DEFAULT_AREA, DEFAULT_PROPERTY_TYPE)
K = len(c.DRIVERS)


def _source(name: str) -> DataSource:
    start, end = CalendarMonth(2000, 1), CalendarMonth(2020, 1)
    return DataSource(f"Synthetic {name}", start, end, date(2020, 2, 1), "s", 240)


def _fit(driver: str, model: str, state: dict[str, float] | None = None, **draws: Any) -> SavedFit:
    values = {name: np.atleast_1d(np.asarray(value, dtype=float)) for name, value in draws.items()}
    return SavedFit(driver, model, (_source(driver),), 1, None, values, "limited", (), state or {})


def _fits() -> dict[str, SavedFit]:
    """Return synthetic investment fits."""
    us, world = EQUITY_INDICES
    matrix = np.array([[[1.0, 0.8], [0.8, 1.0]]])
    joint = _fit(EQUITY_CORRELATION, CORRELATION_MODEL, correlation=matrix)
    return {
        us: _fit(us, EQUITY_NORMAL, mean=0.06, shock_scale=0.12),
        world: _fit(world, EQUITY_NORMAL, mean=0.05, shock_scale=0.14),
        EQUITY_CORRELATION: replace(joint, data=(_source(us), _source(world))),
        BOND_INDEX: _fit(
            BOND_INDEX,
            BOND_AR1,
            {"gilt_yield": 0.04},
            mean=0.04,
            persistence=0.8,
            shock_scale=0.01,
            duration=8.0,
        ),
        USD_GBP: _fit(USD_GBP, FX_WALK, {"usd_to_gbp": 0.75}, mean=0.0, shock_scale=0.09),
    }


def _matrix(rho: float = 0.0) -> np.ndarray:
    matrix = np.full((K, K), rho)
    np.fill_diagonal(matrix, 1.0)
    return matrix


def _link(matrix: np.ndarray | None = None, **changes: float) -> SavedFit:
    values = {"mean": 0.04, "persistence": 0.8, "shock_scale": 0.0, "pass_through": 0.5}
    values |= changes
    return _fit(
        c.DRIVER,
        c.MODEL,
        correlation=(_matrix() if matrix is None else matrix)[None],
        **{f"yield_{name}": value for name, value in values.items()},
    )


def _yearly(driver: str, mean: float, scale: float = 0.01, **extra: Any) -> SavedFit:
    state = "real_growth" if driver.startswith("house_prices.") else driver
    return _fit(
        driver,
        macro.YEARLY_AR1,
        {state: mean},
        mean=mean,
        persistence=0.5,
        shock_scale=scale,
        **extra,
    )


def _all(link: SavedFit | None = None) -> dict[str, SavedFit]:
    fits = _fits()
    for driver in macro.InflationProcess.drivers:
        fits[driver] = _yearly(driver, 0.02 if driver == macro.CPI else 0.0)
    for driver, mean in (
        (HOUSE, 0.02),
        (BANK_RATE, 0.04),
        (MORTGAGE_SPREAD, 0.01),
        (SAVINGS_SPREAD, 0.01),
    ):
        fits[driver] = _yearly(driver, mean)
    fits[LTV_PREMIUM] = _yearly(LTV_PREMIUM, 0.0, 0.0, profile=np.zeros((1, 5)))
    if link is not None:
        fits[c.DRIVER] = link
    return fits


def _history(years: int = 30, seed: int = 3) -> c.History:
    rng = np.random.default_rng(seed)
    months = tuple(f"{1997 + i}-10" for i in range(years))

    def ar(mean: float, scale: float, shocks: np.ndarray) -> np.ndarray:
        out = np.empty(years)
        out[0] = mean
        for i in range(1, years):
            out[i] = mean + 0.5 * (out[i - 1] - mean) + scale * shocks[i]
        return out

    z = rng.standard_normal((K, years))
    z[1] = 0.6 * z[0] + 0.8 * z[1]
    cpi = ar(0.02, 0.01, z[0])
    bank = np.maximum(ar(0.03, 0.01, z[1]), 0.0)
    equity = 0.006 + 0.04 * rng.standard_normal((years, 12))
    fx = 0.025 * rng.standard_normal((years, 12))
    gilt = ar(0.04, 0.008, z[5])
    path = np.linspace(np.r_[gilt[0], gilt[:-1]], gilt, 13, axis=1)[:, 1:]
    yearly = {
        c.CPI: cpi,
        BANK_RATE: bank,
        MORTGAGE_SPREAD: ar(0.01, 0.005, z[2]),
        c.HOUSE_PRICES: ar(0.02, 0.05, z[3]),
        DEFAULT_INDEX: equity.sum(axis=1),
        BOND_INDEX: gilt,
        USD_GBP: fx.sum(axis=1),
    }
    monthly = {DEFAULT_INDEX: equity, BOND_INDEX: path, USD_GBP: fx}
    earlier = {
        DEFAULT_INDEX: 0.006 + 0.04 * rng.standard_normal(60),
        USD_GBP: 0.025 * rng.standard_normal(60),
    }
    sources = tuple(_source(name) for name in c.DRIVERS)
    return c.History(months, yearly, monthly, earlier, 0.08, sources)


def test_worked_examples() -> None:
    """Check the worked examples from the correlations modeling note."""
    root = np.linalg.cholesky(np.array([[[1.0, 0.6], [0.6, 1.0]]]))
    np.testing.assert_allclose(c.joint_shocks(root, np.array([[1.0, 0.0]])), [[1.0, 0.6]])

    monthly = c.monthly_shocks(np.array([1.0]), np.zeros((12, 1)))
    np.testing.assert_allclose(monthly, 1.0 / np.sqrt(12.0))

    p = {"mean": 0.04, "persistence": 0.8, "shock_scale": 0.0, "pass_through": 0.5}
    assert c.yield_level(p, 0.05) == pytest.approx(0.05)
    end = c.next_yield(p, 0.04, 0.05)
    assert end == pytest.approx(0.042)
    assert bond_return(0.04, end, 8.0) == pytest.approx(0.04 / 12 - 0.016)


def test_correlations_recover_known_values() -> None:
    """Check that the normal-inverse-wishart update recovers a known correlation."""
    rng = np.random.default_rng(11)
    a, b = rng.standard_normal((2, 400))
    draws = c.fit_correlations(np.column_stack([a, -0.5 * a + np.sqrt(0.75) * b]), 2_000, 1)
    low, high = np.percentile(draws[:, 0, 1], [5, 95])
    assert low <= -0.5 <= high
    assert c.recovery_check(2026).status == "pass"


def test_prior_is_independent_and_shrinks() -> None:
    """Check that the prior centers on zero and pulls a short sample toward it."""
    prior = c.fit_correlations(np.empty((0, 3)), 2_000, 1)
    assert abs(prior[:, 0, 1].mean()) < 0.05
    rng = np.random.default_rng(2)
    a = rng.standard_normal(10)
    sample = np.column_stack([a, a + 0.5 * rng.standard_normal(10)])
    fitted = c.fit_correlations(sample, 2_000, 1)[:, 0, 1].mean()
    assert 0.0 < fitted < np.corrcoef(sample, rowvar=False)[0, 1]


@pytest.mark.parametrize("shocks", [np.ones((2, 2)), np.ones((5, 2)), np.full((5, 2), np.nan)])
def test_invalid_shocks_are_rejected(shocks: np.ndarray) -> None:
    """Check that unusable shocks raise a clear error."""
    with pytest.raises(ValueError, match="Shocks"):
        c.fit_correlations(shocks, 10, 1)


def test_linked_yield_recovers_known_values() -> None:
    """Check that the linked yield fit recovers a known pass-through."""
    rng = np.random.default_rng(5)
    bank = 0.03 + 0.02 * rng.standard_normal(300)
    truth = {"mean": 0.04, "persistence": 0.6, "shock_scale": 0.005, "pass_through": 0.7}
    yields = np.empty(300)
    yields[0] = 0.04
    for i in range(1, 300):
        yields[i] = c.next_yield(truth, yields[i - 1], bank[i], rng.standard_normal())
    draws = c.fit_linked_yield(yields, bank, 2_000, 1)
    low, high = np.percentile(draws["pass_through"], [5, 95])
    assert low <= 0.7 <= high
    with pytest.raises(ValueError, match="one Bank Rate"):
        c.fit_linked_yield(yields, bank[:-1], 10, 1)


def test_monthly_shocks_keep_the_yearly_shock() -> None:
    """Check that monthly shocks have unit variance, no autocorrelation, and sum to the year."""
    rng = np.random.default_rng(4)
    yearly = rng.standard_normal(20_000)
    monthly = c.monthly_shocks(yearly, rng.standard_normal((12, 20_000)))
    np.testing.assert_allclose(monthly.sum(axis=0) / np.sqrt(12.0), yearly)
    assert monthly.std() == pytest.approx(1.0, abs=0.02)
    assert abs(np.corrcoef(monthly[0], monthly[1])[0, 1]) < 0.03


def test_monthly_drivers_are_correlated_within_a_month() -> None:
    """Check that monthly drivers share their correlation in each month."""
    rng = np.random.default_rng(8)
    n = 20_000
    matrix = _matrix()
    i, j = c.DRIVERS.index(DEFAULT_INDEX), c.DRIVERS.index(USD_GBP)
    matrix[i, j] = matrix[j, i] = -0.5
    drawer = c.YearShocks(np.broadcast_to(matrix, (n, K, K)))
    joint, monthly = drawer.draw(rng.standard_normal((n, K)), rng.standard_normal((12, n, 3)))
    within = np.corrcoef(monthly[DEFAULT_INDEX][4], monthly[USD_GBP][4])[0, 1]
    assert within == pytest.approx(-0.5, abs=0.03)
    np.testing.assert_allclose(monthly[USD_GBP].sum(axis=0) / np.sqrt(12.0), joint[:, j])


def test_monthly_yield_path_matches_the_yearly_step() -> None:
    """Check that twelve monthly steps without shocks reach the yearly step's yield."""
    p = {
        k: np.array([v])
        for k, v in {
            "mean": 0.04,
            "persistence": 0.7,
            "shock_scale": 0.01,
            "pass_through": 0.6,
        }.items()
    }
    paths = c.linked_yield_paths(p, 0.05, np.array([[0.01]]), np.zeros((12, 1)))
    np.testing.assert_allclose(paths[-1], c.next_yield(p, 0.05, 0.01))


def test_energy_score() -> None:
    """Check the energy score on a hand-computed sample."""
    samples = np.array([[0.0, 0.0], [2.0, 0.0]])
    assert c.energy_score(samples, np.array([1.0, 0.0])) == pytest.approx(0.5)


def test_correlation_checks_need_sign_and_size() -> None:
    """Check that a flipped sign or a gap above 0.3 fails."""
    seen = _matrix(0.5)
    assert all(check.status == "pass" for check in c.correlation_checks(seen, _matrix(0.3)))
    assert all(check.status == "fail" for check in c.correlation_checks(seen, _matrix(0.1)))
    assert all(
        check.status == "fail" for check in c.correlation_checks(_matrix(0.1), _matrix(-0.1))
    )


def test_fit_is_saved_with_evidence_and_validation(tmp_path: Any) -> None:
    """Check that a synthetic fit is saved in the saved-fit format and runs in the engine."""
    rng = np.random.default_rng(0)
    record = {years: rng.normal(0.03, 0.08 / np.sqrt(years), 300) for years in (1, 5, 10)}
    fit, scores = c.fit_driver_correlations(_history(), record, n_draws=200, backtest_paths=60)
    assert read_fit(write_fit(fit, tmp_path / "fit.json")) == fit
    assert fit.driver == c.DRIVER and fit.evidence_strength in ("moderate", "strong")
    names = {check.name for check in fit.validation}
    assert "Joint score against the historical distribution" in names
    assert "Bond: 1-year width" in names
    for label in ("CPI", "Bank Rate", "Mortgage rate", "House prices", "Equity", "USD/GBP"):
        assert f"{label}: Spread" in names
    assert "Mortgage rate: Largest yearly jump" in names
    assert np.isfinite(scores["model"])
    model = Macro(PRIORS, DrawSource(1, 20), 20, _all(fit), CALENDAR)
    assert model.correlations is not None


def test_rare_mortgage_jump_is_an_accepted_limit() -> None:
    """Check that a mortgage jump beyond the simulated histories is recorded as a limit."""
    history = _history()
    drivers = c.fit_drivers(history, 200, 1)
    spread = history.yearly[MORTGAGE_SPREAD].copy()
    spread[15] += 0.2
    history = replace(history, yearly=dict(history.yearly) | {MORTGAGE_SPREAD: spread})
    checks = c.driver_checks(history, drivers, np.broadcast_to(_matrix(), (200, K, K)), 2)
    jump = next(x for x in checks if x.name == "Mortgage rate: Largest yearly jump")
    assert jump.status == "warn" and c.MORTGAGE_JUMP_LIMIT in jump.detail


def test_short_or_invalid_history_is_rejected() -> None:
    """Check that too little or malformed history raises a clear error."""
    with pytest.raises(ValueError, match="backtest needs"):
        c.fit_driver_correlations(_history(12), {})
    history = _history()
    with pytest.raises(ValueError, match="one finite value"):
        replace(history, yearly=dict(history.yearly) | {c.CPI: np.zeros(3)})
    with pytest.raises(ValueError, match="12 monthly values"):
        replace(history, monthly=dict(history.monthly) | {USD_GBP: np.zeros((30, 11))})


def _engine_shocks(fits: dict[str, SavedFit], years: int, n_paths: int) -> np.ndarray:
    draws = DrawSource(9, n_paths)
    model = Macro(PRIORS, draws, n_paths, fits, CALENDAR)
    linked = model.correlations.draws
    rows = []
    for year in range(years):
        draws.set_month(12 * year)
        row = []
        for name in c.DRIVERS:
            source = f"macro.{HOUSE if name == c.HOUSE_PRICES else name}.shock"
            if name in c.MONTHLY_DRIVERS:
                total = np.zeros(n_paths)
                for offset in range(12):
                    draws.set_month(12 * year + offset)
                    total += linked.normal(source, 0.0, 1.0)
                draws.set_month(12 * year)
                row.append(total / np.sqrt(12.0))
            else:
                row.append(linked.normal(source, 0.0, 1.0))
        rows.append(np.stack(row, axis=-1))
    return np.concatenate(rows)


def test_engine_draws_correlated_shocks() -> None:
    """Check that the engine's yearly shocks reproduce the fitted correlations."""
    matrix = _matrix(0.4)
    matrix[0, 1] = matrix[1, 0] = -0.2
    np.linalg.cholesky(matrix)
    shocks = _engine_shocks(_all(_link(matrix)), 3, 5_000)
    np.testing.assert_allclose(np.corrcoef(shocks, rowvar=False), matrix, atol=0.05)


def test_processes_use_the_correlated_shocks() -> None:
    """Check that each process's move follows the correlated shock of its driver."""
    fits = _all(_link(_matrix(0.5)))
    draws = DrawSource(9, 50)
    model = Macro(PRIORS, draws, 50, fits, CALENDAR)
    linked = model.correlations.draws
    inflation = model.inflation(0)
    houses = model.processes["house_prices"]
    houses.step(0, inflation)
    market = model.investments.current()

    def shock(name: str) -> np.ndarray:
        return linked.normal(f"macro.{name}.shock", 0.0, 1.0)

    np.testing.assert_allclose(inflation.annual, 0.02 + 0.01 * shock(c.CPI))
    np.testing.assert_allclose(model.interest_rates.bank_rate, 0.04 + 0.01 * shock(BANK_RATE))
    np.testing.assert_allclose(houses.real, 0.02 + 0.01 * shock(HOUSE))
    assert model.investments.order[0] == DEFAULT_INDEX
    equity = np.log1p(market.returns[DEFAULT_INDEX])
    np.testing.assert_allclose(equity, 0.05 / 12 + 0.14 / np.sqrt(12) * shock(DEFAULT_INDEX))
    np.testing.assert_allclose(np.log1p(market.fx_change), 0.09 / np.sqrt(12) * shock(USD_GBP))


def test_bonds_follow_bank_rate() -> None:
    """Check that the bond yield moves toward the level set by this year's Bank Rate."""
    fits = _all(_link())
    draws = DrawSource(9, 20)
    model = Macro(PRIORS, draws, 20, fits, CALENDAR)
    model.inflation(0)
    bank = model.interest_rates.bank_rate
    market = model.investments.current()
    level = 0.04 + 0.5 * (bank - 0.03)
    expected = level + 0.8 ** (1 / 12) * (0.04 - level)
    np.testing.assert_allclose(market.gilt_yield, expected)
    np.testing.assert_allclose(market.returns[BOND_INDEX], bond_return(0.04, expected, 8.0))


def test_engine_yield_matches_the_validation_path() -> None:
    """Check that the engine's linked yield equals the path used in validation."""
    fits = _all(_link(shock_scale=0.01))
    draws = DrawSource(9, 10)
    model = Macro(PRIORS, draws, 10, fits, CALENDAR)
    linked = model.correlations.draws
    seen, shocks = [], []
    for month in range(12):
        draws.set_month(month)
        model.inflation(month)
        seen.append(model.investments.current().gilt_yield)
        shocks.append(linked.normal(f"macro.{BOND_INDEX}.shock", 0.0, 1.0))
    bank = model.interest_rates.bank_rate[None]
    paths = c.linked_yield_paths(model.correlations.linked_yield, 0.04, bank, np.array(shocks))
    np.testing.assert_allclose(np.array(seen), paths)


def test_shared_shock_is_dropped_only_with_the_fit() -> None:
    """Check that the shared macro shock is unused with the correlation fit and kept without."""
    model = Macro(PRIORS, DrawSource(9, 10), 10, _all(_link()), CALENDAR)
    np.testing.assert_array_equal(model.shared_shock, np.zeros(10))
    plain = Macro(PRIORS, DrawSource(9, 10), 10, _all(), CALENDAR)
    assert plain.correlations is None
    np.testing.assert_array_equal(
        plain.shared_shock, DrawSource(9, 10).normal("macro.shared", 0.0, 1.0)
    )
    assert plain.investments.order == list(InvestmentProcess.drivers[:2])


def test_engine_runs_with_correlations() -> None:
    """Check that a run with correlated shocks is finite and repeatable."""
    fits = _all(_link(_matrix(0.3), shock_scale=0.01))
    first = run_simulation(SCENARIO, PRIORS, n_paths=20, months=30, fits=fits)
    assert np.isfinite(first.end_wealth_p50)
    assert first == run_simulation(SCENARIO, PRIORS, n_paths=20, months=30, fits=fits)
    assert first != run_simulation(SCENARIO, PRIORS, n_paths=20, months=30, fits=_all())


def test_correlated_run_replays_from_supplied_paths() -> None:
    """Check that supplying a correlated run's market paths reproduces it."""
    fits = _all(_link(_matrix(0.3), shock_scale=0.01))
    settings = {"n_paths": 20, "months": 30, "fits": fits, "per_path": True}
    original = run_simulation(SCENARIO, PRIORS, market_paths="paths", **settings)
    replay = run_simulation(
        SCENARIO, PRIORS, market_paths="paths", supplied_paths=original.market_paths, **settings
    )
    assert replace(replay, market_paths=None, per_path=None) == replace(
        original, market_paths=None, per_path=None
    )
    for name in PER_PATH_WEALTH:
        np.testing.assert_allclose(
            getattr(replay.per_path, name), getattr(original.per_path, name), rtol=1e-9
        )
    for name, path in original.market_paths.items():
        np.testing.assert_array_equal(replay.market_paths[name].values, path.values)

    bank = original.market_paths[BANK_RATE].values + 0.02
    higher = run_simulation(
        SCENARIO, PRIORS, market_paths="paths", supplied_paths={BANK_RATE: bank}, **settings
    )
    assert np.all(
        higher.market_paths["gilt_yield"].values[-1]
        > original.market_paths["gilt_yield"].values[-1]
    )


def _changed(**draws: Any) -> SavedFit:
    fit = _link()
    return replace(fit, draws=dict(fit.draws) | draws)


@pytest.mark.parametrize(
    ("fits", "message"),
    [
        (_all(replace(_link(), model="other")), "model must be"),
        (_all(_changed(correlation=np.eye(2)[None])), "7x7"),
        (_all(_changed(correlation=2 * np.eye(K)[None])), "correlation matrices"),
        (_all(_link(_matrix(-0.5))), "positive definite"),
        (_all(_changed(yield_mean=np.zeros((1, 2)))), "yield_mean"),
        (_all(_link(persistence=1.0)), "yield_persistence"),
        (_all(_link(shock_scale=-0.1)), "yield_shock_scale"),
        (_all(_link(pass_through=1.5)), "yield_pass_through"),
        ({c.DRIVER: _link()}, "also needs"),
        (
            _all(_link())
            | {c.CPI: replace(_yearly(c.CPI, 0.02, tail_df=5.0), model=macro.YEARLY_AR1_FAT)},
            "normal shocks",
        ),
    ],
)
def test_invalid_fits_are_rejected(fits: dict[str, SavedFit], message: str) -> None:
    """Check that unusable correlation fits raise a clear error."""
    with pytest.raises(FitError, match=message):
        Macro(PRIORS, DrawSource(1, 2), 2, fits, CALENDAR)


def test_command_refuses_the_repository() -> None:
    """Check that the fitting command will not write inside the repository."""
    with pytest.raises(SystemExit):
        c.main([str(REPOSITORY_ROOT / "fits"), "data"])


def test_correlations_do_not_import_pymc() -> None:
    """Check that the module loads no PyMC or ArviZ."""
    code = (
        "import sys\n"
        "from household_planner import correlations\n"
        "correlations._models()\n"
        "assert not {'pymc', 'arviz', 'pytensor'} & set(sys.modules)\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_shift_crosses_years() -> None:
    """Check the month arithmetic used to align histories."""
    assert c._shift("2000-01", -1) == "1999-12"
    assert c._shift("1999-12", 12) == "2000-12"
    item = type(
        "Item", (), {"source": "s", "release_date": _source("x").release_date, "version": "v"}
    )
    source = data_source(item, ("2000-01", "2001-01"))
    assert isinstance(source, DataSource) and source.end == CalendarMonth(2001, 1)
