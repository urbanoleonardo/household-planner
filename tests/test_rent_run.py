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

SCENARIO = load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")[0]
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

    def capture(max_loan: float, usable: float, fees: float, jurisdiction: Any) -> float:
        seen["loan"] = max_loan
        seen["usable"] = usable
        return original(max_loan, usable, fees, jurisdiction)

    monkeypatch.setattr(housing, "solve_max_house", capture)
    return seen


def test_rent_month_spends_the_rent_and_records_no_home() -> None:
    """Check the rent-month worked example: housing spending, no loan, and no home."""
    month = _traced(_rent_scenario(), 1)[0]

    np.testing.assert_array_equal(month.outflows[Outflow.RENT], np.full(N_PATHS, RENT))
    np.testing.assert_array_equal(month.outflows[Outflow.MORTGAGE], np.zeros(N_PATHS))
    np.testing.assert_array_equal(month.closing["mortgage"], np.zeros(N_PATHS))
    np.testing.assert_array_equal(month.closing["home_value"], np.zeros(N_PATHS))


def test_rent_stays_at_the_entered_amount() -> None:
    """Check that rent does not rise with CPI and totals the entered amount over 12 months."""
    traces = _traced(_rent_scenario(), 12)
    rents = [trace.outflows[Outflow.RENT] for trace in traces]

    for amount in rents:
        np.testing.assert_array_equal(amount, np.full(N_PATHS, RENT))
    np.testing.assert_allclose(sum(rents), np.full(N_PATHS, 16_800.0))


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
                config=replace(home.config, earlier_checks=(), amount_basis="start_month"),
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
