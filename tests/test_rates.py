"""Tests for the fitted interest rate process on synthetic fits."""

import dataclasses
import subprocess
import sys
from datetime import date
from typing import Any

import numpy as np
import pytest

from household_planner import engine, macro
from household_planner import interest_rates_model as model
from household_planner.calendar import Calendar, CalendarMonth
from household_planner.config import DEFAULT_CONFIG_FOLDER, load_market_priors
from household_planner.draws import DrawSource
from household_planner.engine import run_simulation
from household_planner.events.scenario import load_scenarios
from household_planner.fits import DataSource, FitError, SavedFit
from household_planner.house_prices import (
    DEFAULT_AREA,
    DEFAULT_PROPERTY_TYPE,
    driver_id,
)
from household_planner.ledger import Outflow, channel_total
from household_planner.macro import Macro
from household_planner.rates import (
    BANK_RATE,
    LTV_PREMIUM,
    MORTGAGE_SPREAD,
    SAVINGS_SPREAD,
    InterestRatesProcess,
)
from household_planner.tax_and_mortgage import loan_for_payment, monthly_pmt
from tests.example_fixture import EARLIER_EXAMPLE
from tests.synthetic_fits import filled

PRIORS = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
SCENARIO = load_scenarios(EARLIER_EXAMPLE)[0]
SOURCE = DataSource(
    "Synthetic", CalendarMonth(2000, 1), CalendarMonth(2020, 1), date(2020, 2, 1), "s", 21
)
CALENDAR = Calendar(CalendarMonth(2020, 1))
PROFILE = np.array([-0.1, 0.0, 0.25, 0.5, 1.0])


def _fit(
    driver: str,
    mean: float | np.ndarray = 0.0,
    persistence: float = 0.0,
    scale: float = 0.0,
    start: float = 0.0,
    kind: str = model.AR1,
    **extra: float,
) -> SavedFit:
    """Return a synthetic fit without sampler diagnostics."""
    means = np.atleast_1d(np.asarray(mean, dtype=float))
    values = {"persistence": persistence, "shock_scale": scale, **extra}
    draws = {"mean": means} | {k: np.full(means.shape, v) for k, v in values.items()}
    if driver == LTV_PREMIUM:
        draws["profile"] = np.tile(PROFILE, (means.size, 1))
    return SavedFit(driver, kind, (SOURCE,), 1, None, draws, "limited", (), {driver: start})


def _bank(**kwargs: Any) -> SavedFit:
    response = kwargs.pop("response", 0.2)
    return _fit(BANK_RATE, kind=model.INFLATION_LINKED, inflation_response=response, **kwargs)


def _fits(*replaced: SavedFit) -> dict[str, SavedFit]:
    fits = {
        BANK_RATE: _bank(mean=0.03, persistence=0.8, scale=0.01, start=0.04),
        MORTGAGE_SPREAD: _fit(MORTGAGE_SPREAD, 0.012, 0.5, 0.008, 0.012),
        LTV_PREMIUM: _fit(LTV_PREMIUM, 0.01, 0.5, 0.005, 0.01),
        SAVINGS_SPREAD: _fit(
            SAVINGS_SPREAD,
            0.015,
            0.6,
            0.004,
            0.015,
            model.BANK_RATE_LINKED,
            bank_rate_response=0.25,
        ),
    }
    return filled(fits | {fit.driver: fit for fit in replaced})


def _process(
    fits: dict[str, SavedFit], n_paths: int = 4
) -> tuple[InterestRatesProcess, DrawSource]:
    draws = DrawSource(7, n_paths)
    return InterestRatesProcess(fits, draws, CALENDAR), draws


def _step(process: InterestRatesProcess, draws: DrawSource, month: int, cpi: float) -> None:
    draws.set_month(month)
    process.step(month, np.full(process.bank_rate.shape, cpi))


def test_worked_example() -> None:
    """Check the worked example from the interest rate modeling note."""
    fits = _fits(
        _bank(mean=0.02, persistence=0.8, start=0.04),
        _fit(MORTGAGE_SPREAD, 0.012),
        _fit(LTV_PREMIUM, 0.002),
        _fit(
            SAVINGS_SPREAD, 0.015, 0.5, 0.0, 0.02, model.BANK_RATE_LINKED, bank_rate_response=0.25
        ),
    )
    process, draws = _process(fits)
    _step(process, draws, 0, 0.04)

    np.testing.assert_allclose(process.bank_rate, 0.04)
    np.testing.assert_allclose(process.mortgage_rate(np.full(4, 0.95)), 0.054)
    np.testing.assert_allclose(process.paths[SAVINGS_SPREAD].value, 0.02)
    np.testing.assert_allclose(process.savings_rate, 0.02)
    np.testing.assert_allclose(process.savings_monthly, 1.02 ** (1 / 12) - 1)


def test_bank_rate_responds_to_simulated_inflation() -> None:
    """Check that Bank Rate uses the CPI that `Macro` simulates for the same year."""
    fits = _fits(_bank(mean=0.03, response=0.5))
    fits |= {
        driver: _fit(driver, 0.06 if driver == macro.CPI else 0.0)
        for driver in (macro.CPI, macro.RPI_GAP_PRE_REFORM, macro.RPI_GAP_POST_REFORM)
    }
    run = Macro(PRIORS, DrawSource(7, 4), 4, fits, CALENDAR)
    run.inflation(0)
    np.testing.assert_allclose(run.interest_rates.bank_rate, 0.03 + 0.5 * 0.04)

    fixed = Macro(PRIORS, DrawSource(7, 4), 4, _fits(_bank(mean=0.03, response=0.5)), CALENDAR)
    cpi = fixed.inflation(0).annual
    np.testing.assert_allclose(fixed.interest_rates.bank_rate, 0.03 + 0.5 * (cpi - 0.02))


def test_mortgage_rate_takes_the_band_at_or_above_the_ltv() -> None:
    """Check that each loan adds the premium of the lowest band at or above its LTV."""
    fits = _fits(
        _bank(mean=0.03, response=0.0), _fit(MORTGAGE_SPREAD, 0.01), _fit(LTV_PREMIUM, 0.02)
    )
    process, draws = _process(fits, 6)
    _step(process, draws, 0, 0.02)
    ltv = np.array([0.5, 0.75, 0.76, 0.9, 0.95, 1.1])
    expected = 0.04 + 0.02 * PROFILE[[0, 1, 2, 3, 4, 4]]
    np.testing.assert_allclose(process.mortgage_rate(ltv), expected)
    np.testing.assert_allclose(process.reference_mortgage_rate, 0.04)


def test_rates_are_floored_and_bank_rate_keeps_its_underlying_path() -> None:
    """Check the 0% floors and that Bank Rate carries its underlying path forward."""
    fits = _fits(
        _bank(mean=0.0, persistence=0.5, start=-0.04, response=0.0),
        _fit(MORTGAGE_SPREAD, -0.01),
        _fit(LTV_PREMIUM, -0.01),
        _fit(SAVINGS_SPREAD, 0.01),
    )
    process, draws = _process(fits)
    for month in range(13):
        _step(process, draws, month, 0.02)
        if month == 0:
            np.testing.assert_allclose(process.paths[BANK_RATE].value, -0.02)
    np.testing.assert_allclose(process.paths[BANK_RATE].value, -0.01)
    np.testing.assert_array_equal(process.bank_rate, 0.0)
    np.testing.assert_array_equal(process.mortgage_rate(np.full(4, 0.95)), 0.0)
    np.testing.assert_array_equal(process.savings_rate, 0.0)


def test_each_path_keeps_one_parameter_set_and_rates_change_yearly() -> None:
    """Check joint parameters per path and one rate for each simulation year."""
    means = np.array([0.02, 0.03, 0.04, 0.05])
    bank = _bank(mean=means, start=0.06, response=0.0)
    bank = dataclasses.replace(bank, draws=dict(bank.draws) | {"persistence": means * 10})
    process, draws = _process(_fits(bank), 200)
    parameters = process.paths[BANK_RATE].parameters
    mean, persistence = parameters["mean"], parameters["persistence"]
    np.testing.assert_allclose(persistence, mean * 10)
    assert set(mean) == set(means)

    expected = mean + persistence * (0.06 - mean)
    for month in range(12):
        _step(process, draws, month, 0.02)
        np.testing.assert_allclose(process.bank_rate, expected)
    _step(process, draws, 12, 0.02)
    np.testing.assert_allclose(process.bank_rate, mean + persistence * (expected - mean))


def test_each_driver_uses_its_own_named_streams() -> None:
    """Check that every driver's parameters and shocks come from its own named streams."""
    fits = _fits(
        _bank(mean=0.1, scale=0.01, response=0.0),
        _fit(MORTGAGE_SPREAD, 0.1, scale=0.01),
        _fit(LTV_PREMIUM, np.array([0.1, 0.2]), scale=0.01),
        _fit(SAVINGS_SPREAD, 0.1, scale=0.01),
    )
    process, draws = _process(fits, 50)
    _step(process, draws, 0, 0.02)
    reference = DrawSource(7, 50)
    for driver in process.drivers:
        fit = fits[driver]
        index = (reference.random(f"macro.{driver}.parameters") * fit.draw_count).astype(int)
        shock = reference.normal(f"macro.{driver}.shock", 0.0, 1.0)
        np.testing.assert_allclose(
            process.paths[driver].value, fit.draws["mean"][index] + 0.01 * shock
        )


def test_spread_and_persistence_match_the_parameters() -> None:
    """Check that simulated yearly rates have the configured spread and persistence."""
    n_paths, mean, persistence, scale = 20_000, 0.2, 0.6, 0.01
    fits = _fits(
        _bank(mean=mean, persistence=persistence, scale=scale, start=mean, response=0.0),
        _fit(MORTGAGE_SPREAD, mean, persistence, scale, mean),
        _fit(LTV_PREMIUM, mean, persistence, scale, mean),
        _fit(SAVINGS_SPREAD, mean, persistence, scale, mean),
    )
    process, draws = _process(fits, n_paths)
    history: dict[str, list[np.ndarray]] = {driver: [] for driver in process.drivers}
    for month in range(12 * 12):
        _step(process, draws, month, 0.02)
        if month % 12 == 0 and month >= 48:
            for driver, values in history.items():
                values.append(process.paths[driver].value)

    stationary = scale / np.sqrt(1 - persistence**2)
    for values in history.values():
        yearly = np.array(values)
        assert yearly.mean() == pytest.approx(mean, abs=0.0005)
        assert yearly.std() == pytest.approx(stationary, rel=0.03)
        before, after = yearly[:-1] - mean, yearly[1:] - mean
        assert (before * after).sum() / (before * before).sum() == pytest.approx(
            persistence, abs=0.02
        )


def test_fallback_models_are_accepted() -> None:
    """Check that the plain and independent fallbacks the fit can save run."""
    fits = _fits(
        _fit(BANK_RATE, 0.03),
        _fit(MORTGAGE_SPREAD, 0.01, kind=model.INDEPENDENT),
        _fit(SAVINGS_SPREAD, 0.01),
    )
    process, draws = _process(fits)
    _step(process, draws, 0, 0.1)
    np.testing.assert_allclose(process.reference_mortgage_rate, 0.04)
    np.testing.assert_allclose(process.savings_rate, 0.02)


def _record_engine(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    seen: list[dict[str, Any]] = []
    original = engine.settle

    def recording(state: Any, ledger: Any, month: int, *args: Any) -> None:
        macro_run, cash_rate = args[-2:]
        rates = macro_run.interest_rates
        loan = state.mortgage
        seen.append(
            {
                "month": month,
                "cash": cash_rate,
                "loan": loan.rate,
                "home": np.copy(state.home_value),
                "cpi": args[0],
                "macro": macro_run,
                "rates": rates,
                "savings": None if rates is None else rates.savings_monthly,
                "expected": None
                if rates is None
                else rates.mortgage_rate(
                    # The rate is set before this month's payment, and settle runs after it.
                    (loan.balance + channel_total(ledger.outflow, Outflow.MORTGAGE))
                    / (1.0 + loan.rate / 12.0)
                    / state.home_value
                ),
            }
        )
        original(state, ledger, month, *args)

    monkeypatch.setattr(engine, "settle", recording)
    return seen


def test_engine_uses_fitted_mortgage_and_savings_rates(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that remortgages and cash savings take the fitted rates of that month."""
    seen = _record_engine(monkeypatch)
    fitted = run_simulation(SCENARIO, PRIORS, n_paths=20, months=61, fits=_fits())

    for row in seen:
        np.testing.assert_array_equal(row["cash"], row["savings"])
    assert not np.array_equal(seen[0]["cash"], seen[12]["cash"])
    for month in (24, 60):
        np.testing.assert_allclose(seen[month]["loan"], seen[month]["expected"])
    np.testing.assert_array_equal(seen[59]["loan"], seen[24]["loan"])

    seen.clear()
    other = run_simulation(SCENARIO, PRIORS, n_paths=20, months=61, fits=_fits(_bank(mean=0.05)))
    assert fitted != other


def test_engine_runs_house_prices_and_interest_rates_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Check that a remortgage prices the fitted rate on the fitted home value."""
    driver = driver_id(DEFAULT_AREA, DEFAULT_PROPERTY_TYPE)
    prices = dataclasses.replace(_fit(driver, 0.05), initial_state={"real_growth": 0.0})
    seen = _record_engine(monkeypatch)
    run_simulation(SCENARIO, PRIORS, n_paths=20, months=25, fits=_fits(prices))

    assert set(seen[0]["macro"].processes) == {process.name for process in macro.FITTED_PROCESSES}
    start = SCENARIO.household.mortgage.purchase_price_gbp
    for month in (0, 24):
        row = seen[month]
        expected = start * row["cpi"] * 1.05 ** ((month + 1) / 12)
        np.testing.assert_allclose(row["home"], expected)
        np.testing.assert_array_equal(row["cash"], row["savings"])
    np.testing.assert_allclose(seen[24]["loan"], seen[24]["expected"])


def test_engine_handles_interest_free_mortgages() -> None:
    """Check that a 0% mortgage rate still gives finite payments and house budgets."""
    fits = _fits(_bank(mean=0.0, response=0.0), _fit(MORTGAGE_SPREAD, -0.05))
    result = run_simulation(SCENARIO, PRIORS, n_paths=5, months=109, fits=fits)
    assert np.isfinite(
        [result.remortgage_payment_p50, result.home_budget_1, result.end_wealth_p50]
    ).all()
    assert result.remortgage_payment_p50 > 0 and result.home_budget_1 > 0

    rates = np.array([0.0, 0.06])
    principal = np.array([120_000.0, 200_000.0])
    payment = monthly_pmt(principal, rates, np.array([240.0, 300.0]))
    np.testing.assert_allclose(payment, [500.0, 1_288.602803])
    np.testing.assert_allclose(loan_for_payment(500.0, rates, 240)[0], 120_000.0)
    np.testing.assert_allclose(loan_for_payment(payment[1], rates, 300)[1], 200_000.0)


def test_partial_years_match_the_start_of_a_longer_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that the rates in any month do not depend on the run's length."""
    seen = _record_engine(monkeypatch)
    run_simulation(SCENARIO, PRIORS, n_paths=5, months=29, fits=_fits())
    short = seen[-1]
    seen.clear()
    run_simulation(SCENARIO, PRIORS, n_paths=5, months=40, fits=_fits())
    np.testing.assert_array_equal(short["cash"], seen[28]["cash"])
    np.testing.assert_array_equal(short["loan"], seen[28]["loan"])


@pytest.mark.parametrize(
    ("fits", "message"),
    [
        ({BANK_RATE: _bank()}, "also needs"),
        (_fits(_fit(BANK_RATE, kind=model.BANK_RATE_LINKED)), "model must be"),
        (_fits(_fit(BANK_RATE, kind=model.INFLATION_LINKED)), "inflation_response"),
        (_fits(_bank(response=2.0)), "inflation_response"),
        (_fits(_fit(MORTGAGE_SPREAD, bank_rate_response=0.1)), "does not belong"),
        (_fits(_bank(persistence=1.0)), "persistence"),
        (_fits(_bank(scale=-0.1)), "shock_scale"),
        (_fits(dataclasses.replace(_bank(), initial_state={})), "initial_state"),
        (
            _fits(
                dataclasses.replace(
                    _fit(LTV_PREMIUM),
                    draws=dict(_fit(LTV_PREMIUM).draws) | {"profile": np.ones((1, 3))},
                )
            ),
            "profile",
        ),
    ],
)
def test_invalid_fits_are_rejected(fits: dict[str, SavedFit], message: str) -> None:
    """Check that unusable fits raise a clear error."""
    with pytest.raises(FitError, match=message):
        Macro(PRIORS, DrawSource(7, 2), 2, fits, CALENDAR)


def test_months_are_taken_in_order() -> None:
    """Check that the process needs consecutive months."""
    process, draws = _process(_fits())
    with pytest.raises(ValueError, match="expects month 0"):
        _step(process, draws, 1, 0.02)


def test_rates_do_not_import_pymc() -> None:
    """Check that building the process loads no PyMC or ArviZ."""
    code = (
        "import sys\n"
        "import household_planner.rates\n"
        "import household_planner.interest_rates_model\n"
        "assert not {'pymc', 'arviz', 'pytensor'} & set(sys.modules)\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
