"""Tests for the simulated market paths, on synthetic inputs."""

from dataclasses import replace
from datetime import date
from typing import Any

import numpy as np
import pytest

from household_planner import engine, market_paths
from household_planner.calendar import CalendarMonth
from household_planner.config import (
    BOND_INDEX,
    DEFAULT_CONFIG_FOLDER,
    EQUITY_INDICES,
    ConfigError,
    Holding,
    MarketPriors,
    load_market_priors,
)
from household_planner.draws import DrawSource
from household_planner.engine import run_simulation
from household_planner.events.scenario import ResolvedScenario, load_scenarios
from household_planner.fits import DataSource, SavedFit
from household_planner.house_prices import DEFAULT_AREA, DEFAULT_PROPERTY_TYPE, driver_id
from household_planner.investments import (
    BOND_AR1,
    CORRELATION_MODEL,
    EQUITY_CORRELATION,
    EQUITY_NORMAL,
    FX_WALK,
    USD_GBP,
)
from household_planner.macro import CPI, Inflation, InflationProcess, Macro
from household_planner.market_paths import MarketPathRecorder, MarketPathsMode
from household_planner.rates import BANK_RATE, LTV_PREMIUM, MORTGAGE_SPREAD, SAVINGS_SPREAD
from household_planner.result import MarketPath, MarketPercentiles, MarketUnit, SimulationResult
from household_planner.tax_and_mortgage import ltv_rate_spread

SCENARIO = load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")[0]
PRIORS = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
BASE = (
    "cpi",
    "isa_return",
    "pension_return",
    "cash_isa_rate",
    "home_value_growth",
    "mortgage_rate",
)
HOUSE = driver_id(DEFAULT_AREA, DEFAULT_PROPERTY_TYPE)


def _run(
    scenario: ResolvedScenario = SCENARIO, priors: MarketPriors = PRIORS, **settings: Any
) -> SimulationResult:
    options = {"n_paths": 20, "months": 61, "seed": 7, "market_paths": "paths"} | settings
    return run_simulation(scenario, priors, **options)


def _source(name: str) -> DataSource:
    return DataSource(
        name, CalendarMonth(2000, 1), CalendarMonth(2020, 1), date(2020, 2, 1), "s", 9
    )


def _fit(driver: str, model: str, state: dict[str, float] | None = None, **draws: Any) -> SavedFit:
    values = {name: np.atleast_1d(np.asarray(v, dtype=float)) for name, v in draws.items()}
    return SavedFit(driver, model, (_source(driver),), 1, None, values, "limited", (), state or {})


def _yearly(driver: str, mean: float, scale: float = 0.01, **extra: Any) -> SavedFit:
    key = "real_growth" if driver == HOUSE else driver
    return _fit(
        driver,
        "yearly_ar1_normal",
        {key: mean},
        mean=mean,
        persistence=0.5,
        shock_scale=scale,
        **extra,
    )


def _fits(**changes: SavedFit) -> dict[str, SavedFit]:
    """Return a synthetic fit for every fitted process."""
    correlation = _fit(EQUITY_CORRELATION, CORRELATION_MODEL, correlation=np.eye(2)[None])
    fits = [
        _yearly(CPI, 0.03),
        *(_yearly(driver, 0.01) for driver in InflationProcess.drivers[1:]),
        *(_fit(i, EQUITY_NORMAL, mean=0.06, shock_scale=0.12) for i in EQUITY_INDICES),
        replace(correlation, data=tuple(_source(i) for i in EQUITY_INDICES)),
        _fit(
            BOND_INDEX,
            BOND_AR1,
            {"gilt_yield": 0.04},
            mean=0.04,
            persistence=0.8,
            shock_scale=0.01,
            duration=8.0,
        ),
        _fit(USD_GBP, FX_WALK, {"usd_to_gbp": 0.75}, mean=0.0, shock_scale=0.09),
        _yearly(HOUSE, 0.02, 0.05),
        _yearly(BANK_RATE, 0.04),
        _yearly(MORTGAGE_SPREAD, 0.01),
        _yearly(LTV_PREMIUM, 0.01, profile=np.zeros((1, 5))),
        _yearly(SAVINGS_SPREAD, 0.015),
    ]
    return {fit.driver: fit for fit in fits} | changes


def _replay(months: int, fits: dict[str, SavedFit] | None = None) -> list[dict[str, Any]]:
    """Run the market processes alone with the same seed as `_run`."""
    draws = DrawSource(7, 20)
    macro = Macro(PRIORS, draws, 20, fits, SCENARIO.calendar)
    house = macro.processes.get("house_prices")
    rows = []
    for month in range(months):
        draws.set_month(month)
        inflation = macro.inflation(month)
        row: dict[str, Any] = {
            "cpi": inflation.annual,
            "isa_return": macro.isa_return(),
            "pension_return": macro.pension_return(),
        }
        if fits:
            rates, market = macro.interest_rates, macro.investments.current()
            house.step(month, inflation)
            row |= {
                "rpi": inflation.rpi.monthly,
                "rpi_trailing": inflation.rpi.trailing,
                **market.returns,
                "gilt_yield": market.gilt_yield,
                "usd_to_gbp": market.usd_to_gbp,
                "fx_change": market.fx_change,
                "bank_rate": rates.bank_rate,
                "reference_mortgage_rate": rates.bank_rate + rates.paths[MORTGAGE_SPREAD].value,
                "savings_rate": rates.savings_rate,
                "house_prices_real": house.real,
                "house_prices_nominal": house.nominal,
            }
        rows.append(row)
    return rows


@pytest.mark.parametrize("mode", list(MarketPathsMode))
@pytest.mark.parametrize("fitted", [False, True])
def test_market_paths_are_optional_and_deterministic(mode: str, fitted: bool) -> None:
    """Check that market paths appear only on request and leave other outputs unchanged."""
    settings = {"months": 30, "fits": _fits() if fitted else None, "monthly": True}
    plain = _run(market_paths=None, **settings)
    detailed = _run(market_paths=mode, **settings)

    assert plain.market_paths is None
    assert detailed.market_paths
    assert replace(detailed, market_paths=None) == plain
    assert _run(market_paths=mode, **settings) == detailed
    assert _run(market_paths=mode, seed=8, **settings).market_paths != detailed.market_paths


def test_fixed_drivers_match_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check the six fixed drivers against the values the engine used."""
    seen: list[tuple[np.ndarray, np.ndarray]] = []
    settle = engine.settle

    def recording(state: Any, *args: Any) -> None:
        seen.append((state.home_value.copy(), state.mortgage.rate))
        settle(state, *args)

    monkeypatch.setattr(engine, "settle", recording)
    paths = _run().market_paths

    assert tuple(paths) == BASE
    for name, path in paths.items():
        assert isinstance(path, MarketPath)
        assert path.driver == name
        assert path.unit is market_paths.DRIVERS[name]
        assert path.values.shape == (61, 20)
    for month, row in enumerate(_replay(61)):
        for name, value in row.items():
            np.testing.assert_array_equal(paths[name].values[month], value)
    np.testing.assert_allclose(paths["cash_isa_rate"].values, 0.033)

    growth = paths["home_value_growth"].values
    assert np.flatnonzero(np.isfinite(growth).all(axis=1)).tolist() == [36, 48, 60]
    np.testing.assert_allclose(seen[36][0], seen[35][0] * (1.0 + growth[36]))

    rate = paths["mortgage_rate"].values
    assert np.flatnonzero(np.isfinite(rate).all(axis=1)).tolist() == [24, 60]
    spreads = ltv_rate_spread(np.array([0.5, 0.7, 0.8, 0.88, 0.95]))
    candidates = np.clip(rate[24] + spreads[:, None], *PRIORS.mortgage_rate_bounds)
    assert np.isclose(candidates, seen[24][1]).any(axis=0).all()


def test_drivers_without_values_stay_empty() -> None:
    """Check that housing drivers are empty for every month without a housing event."""
    household = replace(
        SCENARIO.household,
        mortgage=replace(SCENARIO.household.mortgage, remortgage=None),
    )
    events = tuple(e for e in SCENARIO.events if e.type != "new_home")
    paths = _run(replace(SCENARIO, household=household, events=events), months=3).market_paths

    for name in ("home_value_growth", "mortgage_rate"):
        assert np.isnan(paths[name].values).all()
        assert np.isnan(paths[name].clipped_share)


def test_clipped_share_counts_draws_cut_off() -> None:
    """Check the share of draws cut off by each fixed bound."""
    paths = _run().market_paths
    cpi = paths["cpi"].values
    low, high = PRIORS.cpi_bounds
    assert paths["cpi"].clipped_share == pytest.approx(np.mean((cpi == low) | (cpi == high)))
    assert paths["cpi"].clipped_share > 0
    assert paths["isa_return"].clipped_share is None
    assert paths["pension_return"].clipped_share is None
    assert paths["cash_isa_rate"].clipped_share == 0.0

    tight = replace(
        PRIORS,
        cash_isa_rate_floor=0.05,
        home_value_growth_bounds=(1.0, 1.0),
        mortgage_rate_mapping_bounds=(0.5, 0.5),
    )
    paths = _run(priors=tight).market_paths
    for name in ("cash_isa_rate", "home_value_growth", "mortgage_rate"):
        assert paths[name].clipped_share == 1.0
    np.testing.assert_allclose(paths["cash_isa_rate"].values, 0.05)


def test_fitted_drivers_are_included() -> None:
    """Check that RPI and the fitted investment, rate, and house price drivers are recorded."""
    fits = _fits()
    paths = _run(months=25, fits=fits).market_paths
    rows = _replay(25, fits)

    assert tuple(paths)[: len(BASE)] == BASE
    assert set(paths) == {*BASE, *rows[0]}
    for month, row in enumerate(rows):
        for name, value in row.items():
            np.testing.assert_array_equal(paths[name].values[month], value)
    np.testing.assert_array_equal(paths["cash_isa_rate"].values, paths["savings_rate"].values)
    np.testing.assert_array_equal(
        paths["mortgage_rate"].values, paths["reference_mortgage_rate"].values
    )
    nominal = (1.0 + paths["home_value_growth"].values) ** (1 / 12) - 1.0
    np.testing.assert_allclose(nominal, paths["house_prices_nominal"].values)
    assert paths["cpi"].clipped_share is None
    assert paths[BOND_INDEX].unit is MarketUnit.MONTHLY_RATE
    assert paths["usd_to_gbp"].unit is MarketUnit.GBP_PER_USD


def test_fitted_floors_report_clipped_share() -> None:
    """Check the share of fitted rate and house price draws cut off by their floors."""
    fits = _fits(
        **{
            BANK_RATE: _yearly(BANK_RATE, -0.02, 0.0),
            MORTGAGE_SPREAD: _yearly(MORTGAGE_SPREAD, 0.01, 0.0),
            SAVINGS_SPREAD: _yearly(SAVINGS_SPREAD, 0.01, 0.0),
            HOUSE: _yearly(HOUSE, -1.5, 0.0),
        }
    )
    fits[HOUSE] = replace(fits[HOUSE], initial_state={"real_growth": 0.0})
    paths = _run(months=13, fits=fits).market_paths

    assert paths["bank_rate"].clipped_share == 1.0
    assert paths["reference_mortgage_rate"].clipped_share is None
    assert paths["savings_rate"].clipped_share == 1.0
    assert paths["house_prices_real"].clipped_share == pytest.approx(1 / 13)
    np.testing.assert_allclose(paths["house_prices_real"].values[12], -0.99)


def test_custom_pension_mixes_are_recorded() -> None:
    """Check that a member's own pension mix gets its own return path."""
    household = SCENARIO.household
    mix = (Holding(BOND_INDEX, 1.0),)
    first, *rest = household.members
    members = (replace(first, pension_mix=mix), *rest)
    scenario = replace(SCENARIO, household=replace(household, members=members))
    paths = _run(scenario, months=3, fits=_fits()).market_paths

    np.testing.assert_allclose(paths[f"pension_return.{first.id}"].values, paths[BOND_INDEX].values)
    assert f"pension_return.{rest[0].id}" not in paths


def test_percentiles_summarize_the_paths() -> None:
    """Check that the percentile output matches the per-future paths and keeps empty months."""
    paths = _run().market_paths
    summary = _run(market_paths="percentiles").market_paths

    assert tuple(summary) == BASE
    for name, path in paths.items():
        band = summary[name]
        assert isinstance(band, MarketPercentiles)
        assert (band.driver, band.unit, band.clipped_share) == (name, path.unit, path.clipped_share)
        present = np.isfinite(path.values).all(axis=1)
        expected = np.percentile(path.values[present], (10, 50, 90), axis=1)
        for values, wanted in zip((band.p10, band.p50, band.p90), expected, strict=True):
            assert values.shape == (61,)
            np.testing.assert_array_equal(values[present], wanted)
            assert np.isnan(values[~present]).all()


def test_a_later_driver_needs_no_engine_change(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that a new collector adds a driver to the run's market paths."""

    def later(recorder: MarketPathRecorder, inflation: Inflation) -> None:
        recorder.observe("later", inflation.cumulative)

    monkeypatch.setitem(market_paths.DRIVERS, "later", MarketUnit.ANNUAL_RATE)
    monkeypatch.setattr(market_paths, "COLLECTORS", (*market_paths.COLLECTORS, later))
    paths = _run(months=4).market_paths

    assert paths["later"].unit is MarketUnit.ANNUAL_RATE
    np.testing.assert_allclose(paths["later"].values[0], (1.0 + paths["cpi"].values[0]) ** (1 / 12))


def test_outputs_are_read_only_and_modes_are_checked() -> None:
    """Check that recorded values cannot change and unknown modes are refused."""
    paths = _run(months=2).market_paths
    with pytest.raises(ValueError, match="read-only"):
        paths["cpi"].values[0, 0] = 0.0
    with pytest.raises(ConfigError, match="market_paths"):
        _run(months=2, market_paths="all")
