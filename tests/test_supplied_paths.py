"""Tests for running on supplied market paths, on synthetic inputs."""

from dataclasses import replace
from datetime import date
from typing import Any

import numpy as np
import pytest

from household_planner import engine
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
from household_planner.house_prices import (
    DEFAULT_AREA,
    DEFAULT_PROPERTY_TYPE,
    HOUSE_PRICES,
    driver_id,
)
from household_planner.investments import (
    BOND_AR1,
    CORRELATION_MODEL,
    DEFAULT_INDEX,
    EQUITY_CORRELATION,
    EQUITY_NORMAL,
    FX_WALK,
    USD_GBP,
    bond_return,
)
from household_planner.macro import InflationProcess, Macro
from household_planner.market_paths import SuppliedPaths
from household_planner.rates import BANK_RATE, LTV_PREMIUM, MORTGAGE_SPREAD, SAVINGS_SPREAD
from household_planner.result import PER_PATH_WEALTH, MarketPath, MarketUnit, SimulationResult
from household_planner.tax_and_mortgage import ltv_rate_spread
from tests.example_fixture import EARLIER_EXAMPLE
from tests.synthetic_fits import filled

SCENARIOS = load_scenarios(EARLIER_EXAMPLE)
SCENARIO = SCENARIOS[0]
RSU_SCENARIO = next(
    s for s in SCENARIOS if any(getattr(e.config, "rsu_total_usd", 0) for e in s.events)
)
PRIORS = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
BASE = (
    "cpi",
    "isa_return",
    "pension_return",
    "cash_isa_rate",
    "home_value_growth",
    "mortgage_rate",
)
PATHS = 20


def _source(name: str) -> DataSource:
    return DataSource(
        name, CalendarMonth(2000, 1), CalendarMonth(2020, 1), date(2020, 2, 1), "s", 9
    )


def _fit(driver: str, model: str, state: dict[str, float] | None = None, **draws: Any) -> SavedFit:
    values = {name: np.atleast_1d(np.asarray(v, dtype=float)) for name, v in draws.items()}
    return SavedFit(driver, model, (_source(driver),), 1, None, values, "limited", (), state or {})


def _yearly(driver: str, mean: float, scale: float = 0.01, **extra: Any) -> SavedFit:
    key = "real_growth" if driver.startswith(HOUSE_PRICES) else driver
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
        *(_yearly(driver, 0.02) for driver in InflationProcess.drivers),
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
        _yearly(driver_id(DEFAULT_AREA, DEFAULT_PROPERTY_TYPE), 0.02, 0.05),
        _yearly(BANK_RATE, 0.04),
        _yearly(MORTGAGE_SPREAD, 0.01),
        _yearly(LTV_PREMIUM, 0.01, profile=np.ones((1, 5))),
        _yearly(SAVINGS_SPREAD, 0.015),
    ]
    return filled({fit.driver: fit for fit in fits} | changes)


def _run(
    scenario: ResolvedScenario = SCENARIO, priors: MarketPriors = PRIORS, **settings: Any
) -> SimulationResult:
    options = {
        "n_paths": PATHS,
        "months": 61,
        "seed": 7,
        "per_path": True,
        "fits": _fits(),
    } | settings
    return run_simulation(scenario, priors, **options)


def _constant(value: float, months: int = 61) -> np.ndarray:
    return np.full((months, PATHS), value)


def _assert_same(a: SimulationResult, b: SimulationResult) -> None:
    """Check that two runs agree up to floating-point rounding."""
    assert replace(a, per_path=None, market_paths=None, monthly=None) == replace(
        b, per_path=None, market_paths=None, monthly=None
    )
    for name in PER_PATH_WEALTH:
        np.testing.assert_allclose(getattr(a.per_path, name), getattr(b.per_path, name), rtol=1e-9)
    np.testing.assert_array_equal(a.per_path.low_cash, b.per_path.low_cash)


def _watch(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Record each month's state as it is settled."""
    seen: list[dict[str, Any]] = []
    settle = engine.settle

    def recording(state: Any, *args: Any) -> None:
        macro, cash_rate = args[-2], args[-1]
        seen.append(
            {
                "home": state.home_value.copy(),
                "rate": np.array(state.mortgage.rate),
                "cash_rate": np.array(cash_rate),
                "isa": macro.isa_return(),
                "pension": macro.pension_return(),
                "cpi": np.array(args[2]),
            }
        )
        settle(state, *args)

    monkeypatch.setattr(engine, "settle", recording)
    return seen


@pytest.mark.parametrize("fitted", [False, True])
def test_returned_paths_reproduce_the_run(fitted: bool) -> None:
    """Check that supplying every path a run returned gives the same results."""
    settings = {"fits": _fits() if fitted else None}
    scenario = RSU_SCENARIO if fitted else SCENARIO
    original = _run(scenario, market_paths="paths", **settings)
    replay = _run(scenario, supplied_paths=original.market_paths, market_paths="paths", **settings)

    _assert_same(original, replay)
    for name, path in original.market_paths.items():
        np.testing.assert_array_equal(replay.market_paths[name].values, path.values)
        assert replay.market_paths[name].clipped_share is None
    assert _run(scenario, supplied_paths=original.market_paths, **settings) == replace(
        replay, market_paths=None
    )


@pytest.mark.parametrize("driver", BASE)
def test_each_fixed_driver_replays_alone(driver: str) -> None:
    """Check that one returned fixed driver reproduces the run and leaves the rest simulated."""
    original = _run(market_paths="paths")
    replay = _run(supplied_paths={driver: original.market_paths[driver]}, market_paths="paths")

    _assert_same(original, replay)
    for name in BASE:
        np.testing.assert_array_equal(
            replay.market_paths[name].values, original.market_paths[name].values
        )


FITTED = (
    *BASE,
    "rpi",
    "rpi_trailing",
    *EQUITY_INDICES,
    BOND_INDEX,
    "gilt_yield",
    "usd_to_gbp",
    "fx_change",
    "bank_rate",
    "reference_mortgage_rate",
    "savings_rate",
    "house_prices_real",
    "house_prices_nominal",
)


@pytest.mark.parametrize("driver", FITTED)
def test_each_fitted_driver_replays_alone(driver: str) -> None:
    """Check that one returned fitted driver reproduces the run."""
    fits = _fits()
    original = _run(RSU_SCENARIO, months=30, fits=fits, market_paths="paths")
    supplied = {driver: original.market_paths[driver].values}
    replay = _run(RSU_SCENARIO, months=30, fits=fits, supplied_paths=supplied)

    _assert_same(original, replay)


@pytest.mark.parametrize("driver", [d for d in FITTED if d not in ("rpi", "rpi_trailing")])
def test_each_fitted_driver_moves_the_results(driver: str) -> None:
    """Check that a changed fitted driver reaches the household's results."""
    fits = _fits()
    household = RSU_SCENARIO.household
    mix = tuple(Holding(i, 0.5) for i in EQUITY_INDICES)
    balances = replace(household.starting_balances, isa_mix=mix)
    scenario = replace(RSU_SCENARIO, household=replace(household, starting_balances=balances))
    original = _run(scenario, months=30, fits=fits, market_paths="paths")
    values = original.market_paths[driver].values + 0.01
    changed = _run(scenario, months=30, fits=fits, supplied_paths={driver: values})

    assert changed.per_path != original.per_path


def test_supplied_fixed_values_are_used_as_given(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that supplied values beyond the fixed bounds reach the run unchanged."""
    seen = _watch(monkeypatch)
    supplied = {
        "cpi": _constant(0.2),
        "isa_return": _constant(0.01),
        "pension_return": _constant(-0.02),
        "cash_isa_rate": _constant(0.0),
        "home_value_growth": _constant(0.5),
        "mortgage_rate": _constant(0.05),
    }
    result = _run(supplied_paths=supplied, market_paths="paths")

    for name, values in supplied.items():
        recorded = result.market_paths[name].values
        present = np.isfinite(recorded)
        np.testing.assert_array_equal(recorded[present], values[present])
    np.testing.assert_allclose(seen[11]["cpi"], 1.2)
    np.testing.assert_array_equal(seen[0]["isa"], 0.01)
    np.testing.assert_array_equal(seen[0]["pension"], -0.02)
    np.testing.assert_array_equal(seen[0]["cash_rate"], 0.0)
    monthly = (1.0 + 0.5) ** (1.0 / 12.0) - 1.0
    np.testing.assert_allclose(seen[1]["home"], seen[0]["home"] * (1.0 + monthly))


def test_ltv_spread_applies_to_a_supplied_mortgage_rate(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that the loan-to-value spread is added to a supplied mortgage rate."""
    spreads: list[np.ndarray] = []

    def recording(ltv: np.ndarray) -> np.ndarray:
        spreads.append(ltv_rate_spread(ltv))
        return spreads[-1]

    seen = _watch(monkeypatch)
    _run(months=25, supplied_paths={"mortgage_rate": _constant(0.05, 25)})

    assert np.all(np.isfinite(seen[24]["rate"]))
    assert np.any(seen[24]["rate"] != 0.05)


def test_fitted_ltv_premium_applies_to_a_supplied_mortgage_rate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Check that the fitted loan-to-value premium is added to a supplied mortgage rate."""
    premium = _yearly(LTV_PREMIUM, 0.01, 0.0, profile=np.ones((1, 5)))
    fits = _fits(**{LTV_PREMIUM: premium})
    seen = _watch(monkeypatch)
    supplied = {"reference_mortgage_rate": _constant(0.06, 25)}
    result = _run(months=25, fits=fits, supplied_paths=supplied, market_paths="paths")

    np.testing.assert_allclose(seen[24]["rate"], 0.07)
    np.testing.assert_array_equal(result.market_paths["mortgage_rate"].values, 0.06)


WEALTH = (*PER_PATH_WEALTH, "home_equity")


def _assert_replays(replay: SimulationResult, original: SimulationResult) -> None:
    """Check that per-path wealth agrees within a penny and everything else agrees exactly."""
    assert replace(replay, per_path=None) == replace(original, per_path=None, market_paths=None)
    a, b = replay.per_path, original.per_path
    assert (a.seed, a.months) == (b.seed, b.months)
    np.testing.assert_array_equal(a.low_cash, b.low_cash)
    for name in WEALTH:
        # Rebuilding the log exchange rate from a supplied level can round differently by CPU.
        np.testing.assert_allclose(
            getattr(a, name), getattr(b, name), rtol=0.0, atol=0.01, err_msg=name, strict=True
        )


def _floored_fits() -> dict[str, SavedFit]:
    """Return fits whose reference mortgage rate is below the floor."""
    return _fits(
        **{
            BANK_RATE: _yearly(BANK_RATE, 0.005, 0.0),
            MORTGAGE_SPREAD: _yearly(MORTGAGE_SPREAD, -0.02, 0.005),
            LTV_PREMIUM: _yearly(LTV_PREMIUM, 0.02, 0.0, profile=np.ones((1, 5))),
        }
    )


@pytest.mark.parametrize("driver", ["mortgage_rate", "reference_mortgage_rate", None])
def test_floored_fitted_mortgage_rate_replays(
    monkeypatch: pytest.MonkeyPatch, driver: str | None
) -> None:
    """Check that replaying a mortgage rate below the floor keeps the original loan rate."""
    fits = _floored_fits()
    seen = _watch(monkeypatch)
    original = _run(fits=fits, market_paths="paths")
    paths = original.market_paths
    reference = paths["reference_mortgage_rate"].values
    assert (reference[24] < 0.0).any()
    np.testing.assert_array_equal(seen[24]["rate"], np.maximum(reference[24] + 0.02, 0.0))

    seen.clear()
    supplied = paths if driver is None else {driver: paths[driver]}
    replay = _run(fits=fits, supplied_paths=supplied)
    np.testing.assert_array_equal(seen[24]["rate"], np.maximum(reference[24] + 0.02, 0.0))
    _assert_replays(replay, original)


def test_replay_check_catches_a_mismatch() -> None:
    """Check that the replay comparison fails on a small error in one future's wealth."""
    fits = _floored_fits()
    original = _run(fits=fits, market_paths="paths")
    replay = replace(original, market_paths=None)
    _assert_replays(replay, original)

    for name in WEALTH:
        values = getattr(replay.per_path, name).copy()
        values[3] += 0.02
        changed = replace(replay, per_path=replace(replay.per_path, **{name: values}))
        with pytest.raises(AssertionError, match=name):
            _assert_replays(changed, original)

    paths = original.market_paths
    rate = paths["usd_to_gbp"].values.copy()
    rate[:, 3] *= 1.001
    wrong = _run(fits=fits, supplied_paths={**paths, "usd_to_gbp": rate})
    # Keep the other results equal so that only the per-path comparison can fail.
    with pytest.raises(AssertionError, match="Not equal to tolerance"):
        _assert_replays(replace(replay, per_path=wrong.per_path), original)


def test_other_drivers_are_still_simulated() -> None:
    """Check that drivers left out keep their simulated values."""
    plain = _run(months=6, market_paths="paths").market_paths
    mixed = _run(
        months=6, market_paths="paths", supplied_paths={"isa_return": _constant(0.0, 6)}
    ).market_paths

    np.testing.assert_array_equal(mixed["isa_return"].values, 0.0)
    for name in ("cpi", "pension_return", "cash_isa_rate"):
        assert mixed[name] == plain[name]


def _macro(supplied: dict[str, np.ndarray], months: int) -> tuple[Macro, DrawSource]:
    draws = DrawSource(7, PATHS)
    macro = Macro(PRIORS, draws, PATHS, _fits(), SCENARIO.calendar)
    macro.investments.follow(SCENARIO.household)
    SuppliedPaths(supplied, macro, draws, SCENARIO.household, PATHS, months)
    return macro, draws


def test_derived_fitted_drivers_follow_supplied_ones() -> None:
    """Check that drivers built from a supplied driver use the supplied value."""
    months = 14
    macro, draws = _macro(
        {
            "cpi": _constant(0.1, months),
            "bank_rate": _constant(-0.01, months),
            DEFAULT_INDEX: _constant(0.02, months),
            "fx_change": _constant(0.01, months),
            "gilt_yield": _constant(0.05, months),
            "house_prices_real": _constant(-0.995, months),
        },
        months,
    )
    house = macro.processes[HOUSE_PRICES]
    inflation = macro.inflation(0)
    nominal = house.step(0, inflation)
    market = macro.investments.current()

    np.testing.assert_array_equal(inflation.annual, 0.1)
    gap = macro.processes["inflation"].pre_reform.value
    np.testing.assert_allclose(inflation.rpi.monthly, (1.1 + gap) ** (1 / 12) - 1)
    np.testing.assert_array_equal(macro.interest_rates.bank_rate, -0.01)
    spread = macro.interest_rates.paths[SAVINGS_SPREAD].value
    np.testing.assert_allclose(macro.interest_rates.savings_rate, np.maximum(-0.01 - spread, 0.0))
    np.testing.assert_allclose(market.returns[BOND_INDEX], bond_return(0.04, 0.05, 8.0))
    np.testing.assert_allclose(market.usd_to_gbp, 0.75 * 1.01)
    np.testing.assert_allclose(macro.isa_return(), 1.02 * 1.01 - 1)
    np.testing.assert_allclose(nominal, (0.005 * 1.1) ** (1 / 12) - 1)

    draws.set_month(1)
    market = macro.investments.current()
    np.testing.assert_allclose(market.returns[BOND_INDEX], 0.05 / 12)
    np.testing.assert_allclose(macro.investments.equity_before[DEFAULT_INDEX], np.log1p(0.02))


def test_supplied_rpi_and_exchange_rate_level() -> None:
    """Check that supplied RPI feeds trailing RPI and a supplied rate level sets its change."""
    macro, _ = _macro(
        {"rpi": _constant(0.01, 2), "usd_to_gbp": _constant(0.9, 2)},
        2,
    )
    inflation = macro.inflation(0)
    np.testing.assert_array_equal(inflation.rpi.monthly, 0.01)
    window = macro.processes["inflation"]._window
    np.testing.assert_allclose(inflation.rpi.trailing, np.expm1(window.sum(axis=0)))
    np.testing.assert_allclose(macro.investments.current().fx_change, 0.2)


def test_custom_pension_paths() -> None:
    """Check that a member's own pension mix takes its own supplied path."""
    household = SCENARIO.household
    first, *rest = household.members
    members = (replace(first, pension_mix=(Holding(BOND_INDEX, 1.0),)), *rest)
    scenario = replace(SCENARIO, household=replace(household, members=members))
    name = f"pension_return.{first.id}"
    fits = _fits()
    original = _run(scenario, months=12, fits=fits, market_paths="paths")
    _assert_same(
        original, _run(scenario, months=12, fits=fits, supplied_paths=original.market_paths)
    )

    supplied = {"pension_return": _constant(0.0, 12), name: _constant(0.01, 12)}
    result = _run(scenario, months=12, fits=fits, supplied_paths=supplied, market_paths="paths")
    np.testing.assert_array_equal(result.market_paths[name].values, 0.01)
    np.testing.assert_array_equal(result.market_paths["pension_return"].values, 0.0)

    supplied[name] = _constant(0.0, 12)
    flat = _run(scenario, months=12, fits=fits, supplied_paths=supplied)
    assert np.all(result.per_path.pension > flat.per_path.pension)


def test_empty_housing_months_may_stay_empty() -> None:
    """Check that months without a housing draw may be empty and others may not."""
    rate = np.full((30, PATHS), 0.05)
    _run(months=30, supplied_paths={"mortgage_rate": rate})

    rate[24, 3] = np.nan
    with pytest.raises(ConfigError, match="mortgage_rate: value for month 24, future 3"):
        _run(months=30, supplied_paths={"mortgage_rate": rate})
    growth = _constant(0.03, 40)
    growth[36] = np.nan
    with pytest.raises(ConfigError, match="home_value_growth: value for month 36"):
        _run(months=40, supplied_paths={"home_value_growth": growth})


def _with(value: float) -> np.ndarray:
    values = _constant(0.02, 3)
    values[1, 2] = value
    return values


@pytest.mark.parametrize(
    ("supplied", "message"),
    [
        ({"cpi": np.zeros((PATHS, 3))}, "shape"),
        ({"cpi": np.zeros(3)}, "shape"),
        ({"cpi": [[0.1], [0.1, 0.2]]}, "shape"),
        ({"unknown": _constant(0.0, 3)}, "unknown market driver"),
        ({"not_a_driver": _constant(0.0, 3)}, "unknown market driver"),
        ({"cpi": None}, "missing"),
        ({"cpi": _with(np.nan)}, "month 1, future 2 is missing or not finite"),
        ({"cpi": _with(np.inf)}, "not finite"),
        ({"mortgage_rate": _with(-np.inf)}, "finite"),
        ({"cpi": np.ma.masked_array(_constant(0.0, 3), mask=True)}, "missing"),
        ({"cpi": np.full((3, PATHS), None, dtype=object)}, "missing"),
        ({"cpi": np.full((3, PATHS), "a")}, "numbers"),
        ({"cpi": MarketPath("rpi", MarketUnit.ANNUAL_RATE, _constant(0.0, 3))}, "describes"),
        ({"cpi": MarketPath("cpi", MarketUnit.MONTHLY_RATE, _constant(0.0, 3))}, "unit"),
        ([_constant(0.0, 3)], "must map"),
    ],
)
def test_invalid_supplied_paths_are_refused(supplied: Any, message: str) -> None:
    """Check that malformed supplied paths are refused with a clear error."""
    with pytest.raises(ConfigError, match=message):
        _run(months=3, supplied_paths=supplied)


def test_percentiles_and_conflicting_aliases_are_refused() -> None:
    """Check that percentile outputs and two values for one rate are refused."""
    bands = _run(months=3, market_paths="percentiles").market_paths
    with pytest.raises(ConfigError, match="percentiles"):
        _run(months=3, supplied_paths=bands)
    supplied = {"cash_isa_rate": _constant(0.02, 3), "savings_rate": _constant(0.03, 3)}
    with pytest.raises(ConfigError, match="same rate"):
        _run(months=3, fits=_fits(), supplied_paths=supplied)
