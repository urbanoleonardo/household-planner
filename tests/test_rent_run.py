"""Tests for digesting rent as monthly housing spending."""

from dataclasses import replace
from typing import Any

import numpy as np
import pytest

from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    RentConfig,
    load_market_priors,
)
from household_planner.engine import run_simulation
from household_planner.events import housing
from household_planner.events.scenario import ResolvedScenario, load_scenarios
from household_planner.ledger import Outflow
from household_planner.monthly import HOME_METRICS
from household_planner.tax_and_mortgage import loan_for_payment
from household_planner.trace import MonthTrace
from tests.example_fixture import EARLIER_EXAMPLE

SCENARIO = load_scenarios(EARLIER_EXAMPLE)[0]
MARKET = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
RENT = 1_400.0
N_PATHS = 8


def _rent_scenario(
    monthly_gbp: float = RENT, events: tuple[Any, ...] | None = None
) -> ResolvedScenario:
    """Return the example scenario as a rent household."""
    household = replace(SCENARIO.household, mortgage=None, rent=RentConfig(monthly_gbp))
    kept = SCENARIO.events if events is None else events
    return replace(SCENARIO, household=household, events=kept)


def _traced(scenario: ResolvedScenario, months: int, **settings: Any) -> list[MonthTrace]:
    """Run a scenario and return each month's trace."""
    traces: list[MonthTrace] = []
    run_simulation(
        scenario, MARKET, n_paths=N_PATHS, months=months, seed=7, trace=traces.append, **settings
    )
    return traces


def _capture_budget(monkeypatch: pytest.MonkeyPatch) -> dict[str, float]:
    """Record the loan and usable savings passed to the house-budget solver."""
    seen: dict[str, float] = {}
    original = housing.solve_max_house

    def capture(
        max_loan: float, usable: float, fees: float, jurisdiction: Any, max_ltv: float
    ) -> float:
        seen["loan"] = max_loan
        seen["usable"] = usable
        return original(max_loan, usable, fees, jurisdiction, max_ltv)

    monkeypatch.setattr(housing, "solve_max_house", capture)
    return seen


def _cpi(annual: float, months: int) -> dict[str, np.ndarray]:
    """Return a supplied CPI path with the same yearly rate on every path."""
    return {"cpi": np.full((months, N_PATHS), annual)}


def test_rent_month_spends_the_rent_and_records_no_home() -> None:
    """Check the rent-month worked example: housing spending, no loan, and no home."""
    month = _traced(_rent_scenario(), 1, supplied_paths=_cpi(0.0, 1))[0]

    np.testing.assert_array_equal(month.outflows[Outflow.RENT], np.full(N_PATHS, RENT))
    np.testing.assert_array_equal(month.outflows[Outflow.MORTGAGE], np.zeros(N_PATHS))
    np.testing.assert_array_equal(month.closing["mortgage"], np.zeros(N_PATHS))
    np.testing.assert_array_equal(month.closing["home_value"], np.zeros(N_PATHS))


def test_rent_follows_cumulative_cpi() -> None:
    """Check that each month's rent is the entered rent times that path's CPI index."""
    traces = _traced(_rent_scenario(events=()), 12)

    assert np.all(traces[-1].cpi_cum != 1.0)
    for trace in traces:
        np.testing.assert_allclose(trace.outflows[Outflow.RENT], RENT * trace.cpi_cum)


def test_rent_worked_example() -> None:
    """Check the rent worked example at a steady 3% CPI."""
    traces = _traced(_rent_scenario(events=()), 60, supplied_paths=_cpi(0.03, 60))
    rents = np.array([trace.outflows[Outflow.RENT] for trace in traces])

    expected = [1_403.45, 1_442.00, 1_622.98]
    np.testing.assert_allclose(rents[[0, 11, 59], 0], expected, rtol=0.0, atol=0.005)
    np.testing.assert_allclose(rents[:12].sum(axis=0), 17_071.77, rtol=0.0, atol=0.005)


def test_rent_falls_with_prices() -> None:
    """Check the falling-prices worked example at a steady -1% CPI."""
    traces = _traced(_rent_scenario(events=()), 12, supplied_paths=_cpi(-0.01, 12))

    np.testing.assert_allclose(traces[11].outflows[Outflow.RENT], 1_386.00)


def test_purchase_stops_rent_only_on_paths_that_buy() -> None:
    """Check that rent stops from the purchase month and continues where a path cannot buy."""
    home = next(event for event in SCENARIO.events if event.type == "new_home")
    event = replace(
        home,
        timing=replace(home.timing, start=24),
        config=replace(
            home.config, price_gbp=250_000.0, earlier_checks=(), amount_basis="start_month"
        ),
    )
    months = 30
    # Half the paths lose their investments before the purchase month.
    returns = np.zeros((months, N_PATHS))
    returns[20, N_PATHS // 2 :] = -0.99
    paths = {**_cpi(0.03, months), "isa_return": returns}
    scenario = _rent_scenario(events=(event,))
    balances = replace(scenario.household.starting_balances, isa_gbp=150_000.0)
    household = replace(scenario.household, starting_balances=balances)
    traces = _traced(replace(scenario, household=household), months, supplied_paths=paths)
    bought = traces[24].closing["home_value"] > 0.0

    assert bought.any() and not bought.all()
    for trace in traces:
        rent = RENT * trace.cpi_cum
        expected = np.where(bought, 0.0, rent) if trace.month >= 24 else rent
        np.testing.assert_allclose(trace.outflows[Outflow.RENT], expected)


def test_mortgage_month_matches_the_synthetic_example() -> None:
    """Check the mortgage-month worked example on the synthetic household."""
    month = _traced(SCENARIO, 1)[0]
    payment = SCENARIO.household.mortgage.monthly_payment_gbp
    principal = payment - 175_655.0 * 0.0404 / 12.0

    np.testing.assert_allclose(month.outflows[Outflow.MORTGAGE], np.full(N_PATHS, payment))
    np.testing.assert_array_equal(month.outflows[Outflow.RENT], np.zeros(N_PATHS))
    np.testing.assert_allclose(month.closing["mortgage"], np.full(N_PATHS, 175_655.0 - principal))
    assert np.all(np.isfinite(month.closing["home_value"]))
    assert np.all(month.closing["home_value"] > 0.0)


def test_rent_purchase_records_home_metrics_for_every_month() -> None:
    """Check that a rent start which buys on some paths records home metrics for every month."""
    result = run_simulation(
        _rent_scenario(), MARKET, n_paths=40, months=120, seed=2026, monthly=True
    )

    assert result.could_not_buy_pct is not None
    assert result.could_not_buy_pct < 100.0
    assert result.monthly is not None
    for name in HOME_METRICS:
        metric = result.monthly[name]
        assert len(metric.p50) == 120, name
        assert metric.p50[0] == 0.0


def test_rent_run_leaves_remortgage_and_home_metrics_empty() -> None:
    """Check that a rent run reports no remortgage and no monthly home metrics."""
    result = run_simulation(
        _rent_scenario(), MARKET, n_paths=N_PATHS, months=30, seed=7, monthly=True
    )

    assert result.ltv_within_threshold_pct is None
    assert result.remortgage_payment_p50 is None
    assert result.monthly is not None
    for name in HOME_METRICS:
        assert name not in result.monthly


def test_rent_and_mortgage_together_are_an_error() -> None:
    """Check that a rent run given mortgage fields is rejected."""
    household = replace(SCENARIO.household, rent=RentConfig(RENT))
    scenario = replace(SCENARIO, household=household)

    with pytest.raises(ConfigError, match="rent: cannot be set together with mortgage"):
        run_simulation(scenario, MARKET, n_paths=N_PATHS, months=1)


def test_higher_rent_lowers_wealth() -> None:
    """Check that a higher rent lowers ending wealth."""
    low = run_simulation(_rent_scenario(1_400.0), MARKET, n_paths=40, months=24, seed=7)
    high = run_simulation(_rent_scenario(1_800.0), MARKET, n_paths=40, months=24, seed=7)

    assert high.end_wealth_p50 < low.end_wealth_p50


def test_new_home_check_on_a_rent_household_uses_the_market_rate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Check the rent New home worked example at a supplied market rate of 4.80%."""
    seen = _capture_budget(monkeypatch)
    months = 109
    rate = np.full((months, N_PATHS), 0.048)
    scenario = _rent_scenario(
        events=tuple(
            replace(event, config=replace(event.config, amount_basis="start_month"))
            if event.type == "new_home"
            else event
            for event in SCENARIO.events
        )
    )
    result = run_simulation(
        scenario,
        MARKET,
        n_paths=N_PATHS,
        months=months,
        seed=7,
        supplied_paths={"mortgage_rate": rate},
    )
    expected_loan = float(loan_for_payment(1_013.0, np.array([0.048]), 300)[0])

    assert result.home_budget_3 is not None
    assert seen["loan"] == pytest.approx(expected_loan, abs=0.01)
    assert expected_loan == pytest.approx(176_789.77, abs=0.01)


def test_rent_new_home_check_does_not_count_the_example_home(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Check that a rent New home budget starts from zero equity."""
    rent_seen = _capture_budget(monkeypatch)
    months = 109
    run_simulation(_rent_scenario(), MARKET, n_paths=N_PATHS, months=months, seed=7)
    rent_usable = rent_seen["usable"]

    mortgage_seen = _capture_budget(monkeypatch)
    run_simulation(SCENARIO, MARKET, n_paths=N_PATHS, months=months, seed=7)

    assert rent_usable < mortgage_seen["usable"]
    assert mortgage_seen["usable"] - rent_usable > 50_000.0


def test_mortgage_new_home_check_keeps_the_current_loan_rate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Check that a mortgage household still uses its current loan rate for a New home."""
    seen = _capture_budget(monkeypatch)
    home = next(event for event in SCENARIO.events if event.type == "new_home")
    household = replace(
        SCENARIO.household,
        mortgage=replace(SCENARIO.household.mortgage, remortgage=None),
    )
    scenario = replace(
        SCENARIO,
        household=household,
        events=(
            replace(
                home,
                timing=replace(home.timing, start=0),
                config=replace(
                    home.config,
                    earlier_checks=(),
                    amount_basis="start_month",
                    max_loan_to_income=None,
                ),
            ),
        ),
    )
    rate = np.full((1, N_PATHS), 0.048)
    run_simulation(
        scenario,
        MARKET,
        n_paths=N_PATHS,
        months=1,
        seed=7,
        supplied_paths={"mortgage_rate": rate},
    )
    expected = float(loan_for_payment(1_013.0, np.array([0.0404]), 300)[0])

    assert seen["loan"] == pytest.approx(expected, abs=0.01)
    assert expected == pytest.approx(191_114.78, abs=0.01)


def test_reported_wealth_includes_home_equity() -> None:
    """Check that total wealth adds home equity, and that a rent start adds none."""
    mortgage = run_simulation(SCENARIO, MARKET, n_paths=N_PATHS, months=12, seed=7, per_path=True)
    rent = run_simulation(
        _rent_scenario(), MARKET, n_paths=N_PATHS, months=12, seed=7, per_path=True
    )
    assert mortgage.per_path is not None
    assert rent.per_path is not None

    np.testing.assert_allclose(
        mortgage.per_path.total_wealth,
        mortgage.per_path.accessible_savings
        + mortgage.per_path.pension
        + mortgage.per_path.home_equity,
    )
    assert np.all(mortgage.per_path.home_equity > 0)
    np.testing.assert_array_equal(rent.per_path.home_equity, np.zeros(N_PATHS))
    assert mortgage.end_home_equity > 0
    assert rent.end_home_equity == 0
    np.testing.assert_allclose(
        rent.per_path.total_wealth,
        rent.per_path.accessible_savings + rent.per_path.pension,
    )


def test_estate_charge_stays_off_for_a_rent_household() -> None:
    """Check that listing rent does not turn the estate charge on."""
    rent_bills = _traced(_rent_scenario(), 1)[0].outflows[Outflow.BILLS]
    mortgage_bills = _traced(SCENARIO, 1)[0].outflows[Outflow.BILLS]

    np.testing.assert_allclose(rent_bills, mortgage_bills)
