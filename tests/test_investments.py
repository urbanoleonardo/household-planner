"""Tests for fitted investment returns in the engine, on synthetic fits."""

from dataclasses import replace
from datetime import date
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
import yaml

from household_planner import engine, investment_model, investments, macro
from household_planner.calendar import Calendar, CalendarMonth
from household_planner.config import (
    BOND_INDEX,
    DEFAULT_CONFIG_FOLDER,
    EQUITY_INDICES,
    ConfigError,
    EventSchema,
    Holding,
    load_market_priors,
)
from household_planner.config_io import event_household_from_mapping, event_household_to_mapping
from household_planner.draws import DrawSource
from household_planner.engine import run_simulation
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, RunContext, Timing
from household_planner.events.job import IncomeCap, JobInstance
from household_planner.events.scenario import load_scenarios
from household_planner.events.timeline import resolve_scenario
from household_planner.fits import DataSource, FitError, SavedFit
from household_planner.house_prices import DEFAULT_AREA, DEFAULT_PROPERTY_TYPE, driver_id
from household_planner.investments import (
    BOND_AR1,
    BOND_WALK,
    CORRELATION_MODEL,
    EQUITY_CORRELATION,
    EQUITY_FAT,
    EQUITY_NORMAL,
    FX_FAT,
    FX_WALK,
    USD_GBP,
    InvestmentMonth,
    InvestmentProcess,
)
from household_planner.ledger import ISA, Growth, HouseholdState, Ledger, Mortgage, channel_total
from household_planner.macro import Macro
from household_planner.rates import BANK_RATE, LTV_PREMIUM, MORTGAGE_SPREAD, SAVINGS_SPREAD
from household_planner.settlement import settle

HOUSEHOLD_PATH = DEFAULT_CONFIG_FOLDER / "example_household.yaml"
PRIORS = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
SCENARIO = load_scenarios(HOUSEHOLD_PATH)[0]
SCHEMA = EventSchema(EventConfig, Timing, REGISTRY.config_types())
CALENDAR = Calendar(CalendarMonth(2030, 1))
US, WORLD = EQUITY_INDICES


def _source(name: str) -> DataSource:
    return DataSource(
        f"Synthetic {name}",
        CalendarMonth(2000, 1),
        CalendarMonth(2020, 1),
        date(2020, 2, 1),
        "s",
        240,
    )


def _fit(driver: str, model: str, state: dict[str, float] | None = None, **draws: Any) -> SavedFit:
    values = {name: np.atleast_1d(np.asarray(value, dtype=float)) for name, value in draws.items()}
    count = max(value.shape[0] for value in values.values())
    values = {
        name: np.broadcast_to(value, (count, *value.shape[1:])) for name, value in values.items()
    }
    return SavedFit(driver, model, (_source(driver),), 1, None, values, "limited", (), state or {})


def _correlation(
    rho: float | np.ndarray = 0.8, order: tuple[str, ...] = EQUITY_INDICES
) -> SavedFit:
    rho = np.atleast_1d(rho)
    matrix = np.tile(np.eye(2), (rho.size, 1, 1))
    matrix[:, 0, 1] = matrix[:, 1, 0] = rho
    fit = _fit(EQUITY_CORRELATION, CORRELATION_MODEL, correlation=matrix)
    return replace(fit, data=tuple(_source(name) for name in order))


def _fits(**changes: SavedFit) -> dict[str, SavedFit]:
    """Return a complete synthetic set of investment fits."""
    fits = {
        US: _fit(US, EQUITY_NORMAL, mean=0.06, shock_scale=0.12),
        WORLD: _fit(WORLD, EQUITY_NORMAL, mean=0.05, shock_scale=0.14),
        EQUITY_CORRELATION: _correlation(),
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
    return fits | changes


def _steady() -> dict[str, SavedFit]:
    """Return fits without shocks."""
    return {
        name: fit
        if name == EQUITY_CORRELATION
        else replace(fit, draws=dict(fit.draws) | {"shock_scale": [0.0]})
        for name, fit in _fits().items()
    }


def _macro(fits: dict[str, SavedFit], n_paths: int = 4) -> tuple[Macro, DrawSource]:
    draws = DrawSource(7, n_paths)
    return Macro(PRIORS, draws, n_paths, fits, CALENDAR), draws


def _run(
    fits: dict[str, SavedFit], months: int, n_paths: int = 4
) -> tuple[InvestmentProcess, list[InvestmentMonth]]:
    model, draws = _macro(fits, n_paths)
    history = []
    for month in range(months):
        draws.set_month(month)
        history.append(model.investments.current())
    return model.investments, history


def _household(isa: tuple[Holding, ...] | None = None, **pensions: tuple[Holding, ...]) -> Any:
    household = SCENARIO.household
    members = tuple(replace(m, pension_mix=pensions.get(m.id)) for m in household.members)
    balances = replace(household.starting_balances, isa_mix=isa)
    return replace(household, members=members, starting_balances=balances)


def test_worked_examples() -> None:
    """Check the worked examples from the investment modeling note."""
    parameters = {"mean": np.array([0.06]), "shock_scale": np.array([0.12])}
    equity = np.expm1(investments.log_return(parameters, np.ones(1)))
    assert round(float(equity[0]), 4) == 0.0404
    assert round(float(investments.bond_return(0.04, 0.045, 8.0)), 4) == -0.0367
    assert investments.to_home_currency(0.10, -0.05) == pytest.approx(0.045)
    assert float(investments.after_fee(0.0, 0.0012)) == pytest.approx(-0.0001, abs=1e-6)


def test_steps_match_the_fitting_code() -> None:
    """Check that each monthly step equals the fitting code's simulation on the same shocks."""
    assert investments.EQUITY_NORMAL == investment_model.EQUITY_NORMAL
    assert investments.EQUITY_FAT == investment_model.EQUITY_FAT
    assert investments.BOND_AR1 == investment_model.BOND_AR1
    assert investments.BOND_WALK == investment_model.BOND_WALK
    assert investments.FX_WALK == investment_model.FX_WALK
    assert investments.FX_FAT == investment_model.FX_FAT
    assert investments.CORRELATION_MODEL == investment_model.CORRELATION
    assert InvestmentProcess in macro.FITTED_PROCESSES

    months = 6
    process, history = _run(_fits(), months)
    reference = DrawSource(7, 4)
    shocks: dict[str, list[np.ndarray]] = {name: [] for name in (US, WORLD, BOND_INDEX, USD_GBP)}
    for month in range(months):
        reference.set_month(month)
        for name, values in shocks.items():
            values.append(reference.normal(f"macro.{name}.shock", 0.0, 1.0))
    drawn = {name: np.array(values) for name, values in shocks.items()}

    raw = np.stack([drawn[US], drawn[WORLD]], axis=-1)
    correlated = investment_model.correlated_shocks(process.correlation, raw)
    for i, name in enumerate(EQUITY_INDICES):
        expected = np.expm1(
            investment_model.log_returns(process.equity[name].parameters, correlated[..., i])
        )
        np.testing.assert_allclose([m.returns[name] for m in history], expected)
    yields = investment_model.yield_paths(process.bonds.parameters, 0.04, drawn[BOND_INDEX])
    np.testing.assert_allclose([m.gilt_yield for m in history], yields)
    np.testing.assert_allclose(
        [m.returns[BOND_INDEX] for m in history], investment_model.bond_returns(0.04, yields)
    )
    rates = investment_model.exchange_rate_paths(process.fx.parameters, 0.75, drawn[USD_GBP])
    np.testing.assert_allclose([m.usd_to_gbp for m in history], rates)
    np.testing.assert_allclose(
        investments.after_fee(0.01, 0.002), investment_model.after_fee(0.01, 0.002)
    )


def test_each_path_keeps_one_joint_parameter_set() -> None:
    """Check that a path keeps one draw and that the equity fits share it."""
    means = np.array([0.02, 0.04, 0.06, 0.08])
    fits = _fits(
        **{
            US: _fit(US, EQUITY_NORMAL, mean=means, shock_scale=0.0),
            WORLD: _fit(WORLD, EQUITY_NORMAL, mean=means / 2, shock_scale=0.0),
            EQUITY_CORRELATION: _correlation(means * 10),
            USD_GBP: _fit(USD_GBP, FX_WALK, {"usd_to_gbp": 0.75}, mean=0.0, shock_scale=means),
        }
    )
    process, history = _run(fits, 3, n_paths=200)

    us = process.equity[US].parameters["mean"]
    assert set(us) == set(means)
    np.testing.assert_allclose(process.equity[WORLD].parameters["mean"], us / 2)
    np.testing.assert_allclose(process.correlation[:, 0, 1], us * 10)
    for month in history:
        np.testing.assert_allclose(np.log1p(month.returns[US]), us / 12)
    reference = DrawSource(7, 200)
    index = (reference.random(f"macro.{USD_GBP}.parameters") * 4).astype(int)
    np.testing.assert_allclose(process.fx.parameters["shock_scale"], means[index])


def test_correlation_follows_its_data_sources() -> None:
    """Check that the correlation matrix is read in the order of its data sources."""
    process, history = _run(_fits(**{EQUITY_CORRELATION: _correlation(0.5, (WORLD, US))}), 1)

    assert process.order == [WORLD, US]
    shock = DrawSource(7, 4).normal(f"macro.{WORLD}.shock", 0.0, 1.0)
    expected = 0.05 / 12 + 0.14 / np.sqrt(12) * shock
    np.testing.assert_allclose(np.log1p(history[0].returns[WORLD]), expected)


def test_spread_persistence_and_correlation_match_the_parameters() -> None:
    """Check that simulated drivers have the fitted spread, persistence, and correlation."""
    n_paths, months = 10_000, 36
    _, history = _run(_fits(), months, n_paths)
    us = np.log1p([m.returns[US] for m in history])
    world = np.log1p([m.returns[WORLD] for m in history])
    fx = np.log1p([m.fx_change for m in history])
    yields = np.array([m.gilt_yield for m in history])

    def autocorrelation(values: np.ndarray) -> float:
        centered = values - values.mean()
        return float(np.mean(centered[1:] * centered[:-1]) / centered.var())

    assert us.mean() * 12 == pytest.approx(0.06, abs=0.003)
    assert us.std() * np.sqrt(12) == pytest.approx(0.12, rel=0.02)
    assert world.std() * np.sqrt(12) == pytest.approx(0.14, rel=0.02)
    assert abs(autocorrelation(us)) < 0.01
    assert np.corrcoef(us.ravel(), world.ravel())[0, 1] == pytest.approx(0.8, abs=0.01)
    assert abs(fx.mean()) < 0.0003
    assert fx.std() * np.sqrt(12) == pytest.approx(0.09, rel=0.02)
    assert abs(autocorrelation(fx)) < 0.01
    before, after = yields[:-1] - 0.04, yields[1:] - 0.04
    slope = (before * after).sum() / (before * before).sum()
    assert slope == pytest.approx(0.8 ** (1 / 12), abs=0.002)
    stationary = 0.01 / np.sqrt(1 - 0.8**2)
    expected = stationary * np.sqrt(1 - 0.8 ** (2 * months / 12))
    assert yields[-1].std() == pytest.approx(expected, rel=0.03)


def test_alternate_models_run() -> None:
    """Check that fat-tailed and random-walk yield fits run."""
    fits = _fits(
        **{
            US: _fit(US, EQUITY_FAT, mean=0.06, shock_scale=0.12, tail_df=5.0),
            USD_GBP: _fit(
                USD_GBP, FX_FAT, {"usd_to_gbp": 0.75}, mean=0.0, shock_scale=0.09, tail_df=5.0
            ),
            BOND_INDEX: _fit(
                BOND_INDEX,
                BOND_WALK,
                {"gilt_yield": 0.04},
                mean=0.04,
                persistence=1.0,
                shock_scale=0.01,
                duration=8.0,
            ),
        }
    )
    _, history = _run(fits, 1)
    reference = DrawSource(7, 4)
    t = reference.standard_t(f"macro.{USD_GBP}.shock", np.full(4, 5.0)) / np.sqrt(5 / 3)
    np.testing.assert_allclose(np.log1p(history[0].fx_change), 0.09 / np.sqrt(12) * t)
    z = reference.normal(f"macro.{BOND_INDEX}.shock", 0.0, 1.0)
    np.testing.assert_allclose(history[0].gilt_yield, 0.04 + 0.01 / np.sqrt(12) * z)


def test_holdings_convert_currency_and_subtract_fees() -> None:
    """Check currency conversion, hedging, and fees on a holding."""
    model, _ = _macro(_fits())
    process = model.investments
    market = process.current()
    local = market.returns[US]

    np.testing.assert_allclose(
        process.holding_return(Holding(US, 1.0)), (1 + local) * (1 + market.fx_change) - 1
    )
    np.testing.assert_allclose(process.holding_return(Holding(US, 1.0, hedged=True)), local)
    np.testing.assert_allclose(
        process.holding_return(Holding(BOND_INDEX, 1.0)), market.returns[BOND_INDEX]
    )
    fee = (1 - 0.0012) ** (1 / 12)
    np.testing.assert_allclose(
        process.holding_return(Holding(US, 1.0, annual_fee=0.0012, hedged=True)),
        (1 + local) * fee - 1,
    )


def test_accounts_mix_and_share_index_draws() -> None:
    """Check that each account earns its mix and that shared indices share draws."""
    model, _ = _macro(_fits())
    process = model.investments
    mix = (Holding(US, 0.6), Holding(BOND_INDEX, 0.4, annual_fee=0.001))
    process.follow(_household(mix, primary=mix, partner=(Holding(WORLD, 1.0),)))

    expected = 0.6 * process.holding_return(mix[0]) + 0.4 * process.holding_return(mix[1])
    np.testing.assert_allclose(model.isa_return(), expected)
    np.testing.assert_array_equal(process.pension_return("primary"), model.isa_return())
    np.testing.assert_allclose(
        process.pension_return("partner"), process.holding_return(Holding(WORLD, 1.0))
    )


def test_unset_mixes_follow_the_defaults() -> None:
    """Check that an unset ISA is all equity and an unset pension is 70% equity, 30% bonds."""
    model, _ = _macro(_fits())
    process = model.investments
    equity = process.holding_return(Holding(WORLD, 1.0))
    pension = 0.7 * equity + 0.3 * process.holding_return(Holding(BOND_INDEX, 1.0))

    np.testing.assert_allclose(model.pension_return(), pension)
    process.follow(SCENARIO.household)
    np.testing.assert_allclose(model.isa_return(), equity)
    for member in SCENARIO.members:
        np.testing.assert_allclose(process.pension_return(member), pension)


def test_settlement_grows_each_pension_with_its_mix() -> None:
    """Check that settlement applies each member's pension mix."""
    model, _ = _macro(_steady(), 1)
    model.investments.follow(
        _household(primary=(Holding(US, 1.0, hedged=True),), partner=(Holding(BOND_INDEX, 1.0),))
    )
    zero = np.zeros(1)
    state = HouseholdState(
        1, 0.0, {"primary": 1_000.0, "partner": 1_000.0}, Mortgage(zero, zero, zero, zero), 0.0
    )
    state.declare_account(ISA, Growth.ISA, liquid=True, balance=1_000.0)
    settle(state, Ledger(), 0, np.ones(1), SCENARIO.household.emergency_fund, model, 0.0)

    np.testing.assert_allclose(state.pensions["primary"], 1_000.0 * np.exp(0.06 / 12))
    np.testing.assert_allclose(state.pensions["partner"], 1_000.0 * (1 + 0.04 / 12))
    np.testing.assert_allclose(state.account(ISA).balance, 1_000.0 * np.exp(0.05 / 12))


def test_shared_macro_shock_does_not_move_fitted_returns() -> None:
    """Check that the shared macro shock leaves fitted ISA returns unchanged."""
    first, _ = _macro(_fits())
    second, _ = _macro(_fits())
    second.shared_shock = second.shared_shock + 5.0

    np.testing.assert_array_equal(first.isa_return(), second.isa_return())


def _job(**changes: Any) -> EventConfig:
    event = next(e for e in SCENARIO.events if e.id == "primary_job")
    config = replace(event.config, income_cap=IncomeCap(False, 0.0, None), **changes)
    return replace(event, config=config)


def _rsus(
    event: EventConfig, fits: dict[str, SavedFit] | None, months: int = 25, n_paths: int = 4
) -> list[np.ndarray]:
    """Return each month's RSU value of one job."""
    draws = DrawSource(7, n_paths)
    model = Macro(PRIORS, draws, n_paths, fits, CALENDAR)
    run = SimpleNamespace(priors=PRIORS, draws=draws, macro=model)
    view = resolve_scenario((event,), 120, "Example", SCENARIO.members, REGISTRY)
    job: JobInstance = REGISTRY.get("job").bind(view.events[0], RunContext(view, n_paths, run))
    values = []
    for month in range(months):
        draws.set_month(month)
        if model.investments is not None:
            model.investments.current()
        elapsed = month - view.events[0].timing.start
        values.append(job._rsu(elapsed) if elapsed >= 0 else np.zeros(n_paths))
    return values


def test_rsus_follow_equity_and_the_exchange_rate() -> None:
    """Check that vested RSUs grow with the index and convert at the simulated rate."""
    _, history = _run(_fits(), 25)
    values = _rsus(_job(rsu_index=US), _fits())
    config = _job().config

    growth = np.prod([1 + m.returns[US] for m in history[:12]], axis=0)
    rate = PRIORS.usd_to_gbp * history[11].usd_to_gbp / 0.75
    grant = config.rsu_total_usd / config.rsu_vest_years
    np.testing.assert_allclose(values[12], grant * growth * rate)
    assert not values[11].any()


def test_later_jobs_grant_rsus_at_their_start() -> None:
    """Check that a later job's grant grows only from its own start."""
    event = replace(_job(), timing=Timing(6, None))
    values = _rsus(event, _steady())
    config = event.config

    grant = config.rsu_total_usd / config.rsu_vest_years
    np.testing.assert_allclose(values[18], grant * PRIORS.usd_to_gbp * np.exp(0.05))


def test_company_variation_widens_rsus() -> None:
    """Check that optional company-specific variation adds its own spread."""
    n_paths = 20_000
    values = _rsus(_job(rsu_company_std=0.3), _steady(), months=13, n_paths=n_paths)
    config = _job().config
    base = config.rsu_total_usd / config.rsu_vest_years * PRIORS.usd_to_gbp * np.exp(0.05)

    assert np.log(values[12] / base).std() == pytest.approx(0.3, rel=0.03)


def test_rsus_without_fits_keep_the_fixed_multiplier() -> None:
    """Check that RSUs use the fixed multiplier without investment fits."""
    plain = _rsus(_job(), None, months=13)
    chosen = _rsus(_job(rsu_index=US, rsu_company_std=0.2), None, months=13)

    np.testing.assert_array_equal(plain[12], chosen[12])


def test_partial_periods_match_a_longer_run() -> None:
    """Check that a short run matches the start of a longer one."""
    _, short = _run(_fits(), 7)
    _, long = _run(_fits(), 30)

    np.testing.assert_array_equal(short[-1].usd_to_gbp, long[6].usd_to_gbp)
    np.testing.assert_array_equal(short[-1].gilt_yield, long[6].gilt_yield)


def test_engine_uses_investment_fits_and_mixes() -> None:
    """Check that the engine runs investment fits with the household's mixes."""
    fixed = run_simulation(SCENARIO, PRIORS, n_paths=20, months=24)
    fitted = run_simulation(SCENARIO, PRIORS, n_paths=20, months=24, fits=_steady())
    bonds = (Holding(BOND_INDEX, 1.0),)
    mixed = replace(SCENARIO, household=_household(bonds, primary=bonds, partner=bonds))

    assert fitted != fixed
    assert run_simulation(mixed, PRIORS, n_paths=20, months=24, fits=_steady()) != fitted
    assert run_simulation(mixed, PRIORS, n_paths=20, months=24) == fixed


def _yearly(driver: str, mean: float, state: str | None = None, **extra: Any) -> SavedFit:
    """Return a yearly fit that holds `mean` every year."""
    return _fit(
        driver,
        macro.YEARLY_AR1,
        {state or driver: mean},
        mean=mean,
        persistence=0.0,
        shock_scale=0.0,
        **extra,
    )


def test_engine_runs_every_fitted_process_together(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that inflation, investments, house prices, and rates all apply in one run."""
    fits = _steady() | {
        driver: _yearly(driver, 0.03 if driver == macro.CPI else 0.0)
        for driver in macro.InflationProcess.drivers
    }
    fits |= {
        fit.driver: fit
        for fit in (
            _yearly(driver_id(DEFAULT_AREA, DEFAULT_PROPERTY_TYPE), 0.05, "real_growth"),
            _yearly(BANK_RATE, 0.04),
            _yearly(MORTGAGE_SPREAD, 0.01),
            _yearly(LTV_PREMIUM, 0.0, profile=np.zeros((1, 5))),
            _yearly(SAVINGS_SPREAD, 0.015),
        )
    }
    isa_returns: list[np.ndarray] = []
    isa_return = Macro.isa_return

    def recorded_isa(self: Macro) -> np.ndarray:
        isa_returns.append(isa_return(self))
        return isa_returns[-1]

    seen: list[dict[str, Any]] = []
    original = engine.settle

    def recording(state: HouseholdState, ledger: Ledger, month: int, *args: Any) -> None:
        run, cash_rate = args[-2:]
        before = state.pensions["partner"].copy()
        added = channel_total(ledger.pension_contribution, "partner")
        original(state, ledger, month, *args)
        seen.append(
            {
                "processes": set(run.processes),
                "cpi": args[0],
                "home": np.copy(state.home_value),
                "cash": cash_rate,
                "loan": state.mortgage.rate,
                "before": before,
                "added": added,
                "after": state.pensions["partner"].copy(),
            }
        )

    monkeypatch.setattr(Macro, "isa_return", recorded_isa)
    monkeypatch.setattr(engine, "settle", recording)
    result = run_simulation(SCENARIO, PRIORS, n_paths=8, months=25, fits=fits)

    assert np.isfinite(result.end_wealth_p50)
    expected = {process.name for process in macro.FITTED_PROCESSES} - {"driver_correlations"}
    assert seen[0]["processes"] == expected
    start = SCENARIO.household.mortgage.purchase_price_gbp
    equity = np.expm1(0.05 / 12)
    pension = 0.7 * equity + 0.3 * 0.04 / 12
    for month, row in enumerate(seen):
        years = (month + 1) / 12
        np.testing.assert_allclose(row["cpi"], 1.03**years)
        np.testing.assert_allclose(row["home"], start * (1.03 * 1.05) ** years)
        np.testing.assert_allclose(row["cash"], 1.025 ** (1 / 12) - 1)
        np.testing.assert_allclose(isa_returns[month], equity)
        np.testing.assert_allclose(row["after"], row["before"] * (1 + pension) + row["added"])
    np.testing.assert_allclose(seen[24]["loan"], 0.05)


def test_mixes_round_trip() -> None:
    """Check that mixes and RSU settings load from a file and export unchanged."""
    raw = yaml.safe_load(HOUSEHOLD_PATH.read_text(encoding="utf-8"))
    raw["starting_balances"]["isa_mix"] = [
        {"index": US, "weight": 0.7, "annual_fee": 0.001},
        {"index": BOND_INDEX, "weight": 0.3, "hedged": True},
    ]
    raw["members"][0]["pension_mix"] = [{"index": WORLD, "weight": 1.0}]
    job = raw["scenarios"][0]["events"][0]["config"]
    job["rsu_index"] = US
    job["rsu_company_std"] = 0.2

    loaded = event_household_from_mapping(raw, SCHEMA)

    assert loaded.household.starting_balances.isa_mix == (
        Holding(US, 0.7, 0.001),
        Holding(BOND_INDEX, 0.3, hedged=True),
    )
    assert loaded.household.members[0].pension_mix == (Holding(WORLD, 1.0),)
    assert loaded.scenarios[0].events[0].config.rsu_company_std == 0.2
    assert event_household_from_mapping(event_household_to_mapping(loaded), SCHEMA) == loaded


@pytest.mark.parametrize(
    ("mix", "key"),
    [
        ([], "isa_mix"),
        ([{"index": "other", "weight": 1.0}], "isa_mix[0].index"),
        ([{"index": US, "weight": 0.0}], "isa_mix[0].weight"),
        ([{"index": US, "weight": 1.0, "annual_fee": 1.0}], "isa_mix[0].annual_fee"),
        ([{"index": US, "weight": 0.5}], "isa_mix"),
    ],
)
def test_invalid_mixes_are_located(mix: list[dict[str, Any]], key: str) -> None:
    """Check that invalid mixes name their location."""
    raw = yaml.safe_load(HOUSEHOLD_PATH.read_text(encoding="utf-8"))
    raw["starting_balances"]["isa_mix"] = mix
    with pytest.raises(ConfigError) as caught:
        event_household_from_mapping(raw, SCHEMA)
    assert caught.value.key == f"starting_balances.{key}"


@pytest.mark.parametrize(
    ("changes", "key"),
    [({"rsu_index": BOND_INDEX}, "rsu_index"), ({"rsu_company_std": -0.1}, "rsu_company_std")],
)
def test_invalid_rsu_settings_are_located(changes: dict[str, Any], key: str) -> None:
    """Check that invalid RSU settings name their location."""
    with pytest.raises(ConfigError) as caught:
        replace(SCENARIO, events=(_job(**changes),)).view(120)
    assert caught.value.key == f"config.{key}"


def _changed(driver: str, **draws: Any) -> dict[str, SavedFit]:
    fit = _fits()[driver]
    return _fits(**{driver: replace(fit, draws=dict(fit.draws) | draws)})


@pytest.mark.parametrize(
    ("fits", "message"),
    [
        ({US: _fits()[US]}, "also needs"),
        (_fits(**{US: replace(_fits()[US], model="other")}), "model must be"),
        (_changed(US, shock_scale=[-0.1]), "shock_scale"),
        (_fits(**{US: replace(_fits()[US], model=EQUITY_FAT)}), "tail_df"),
        (_changed(BOND_INDEX, persistence=[1.0]), "persistence"),
        (_changed(BOND_INDEX, duration=[-1.0]), "duration"),
        (_fits(**{BOND_INDEX: replace(_fits()[BOND_INDEX], initial_state={})}), "gilt_yield"),
        (_changed(USD_GBP, mean=[0.01]), "no trend"),
        (
            _fits(**{USD_GBP: replace(_fits()[USD_GBP], initial_state={"usd_to_gbp": 0.0})}),
            "above 0",
        ),
        (_fits(**{EQUITY_CORRELATION: _correlation([0.5, 0.6])}), "as many draws"),
        (_fits(**{EQUITY_CORRELATION: _correlation(0.5, (US, "other"))}), "first data source"),
        (_fits(**{EQUITY_CORRELATION: _correlation(1.5)}), "positive definite"),
        (_changed(EQUITY_CORRELATION, correlation=np.ones((1, 3, 3))), "2x2"),
    ],
)
def test_invalid_fits_are_rejected(fits: dict[str, SavedFit], message: str) -> None:
    """Check that unusable fits raise a clear error."""
    with pytest.raises(FitError, match=message):
        _macro(fits)


def test_months_must_be_in_order() -> None:
    """Check that the process rejects skipped months."""
    model, draws = _macro(_fits())
    draws.set_month(1)
    with pytest.raises(ValueError, match="expects month 0"):
        model.isa_return()
