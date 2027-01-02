"""Tests for per-path results and paired differences."""

import dataclasses

import numpy as np
import pytest

from household_planner.comparison import compare_results
from household_planner.config import DEFAULT_CONFIG_FOLDER, load_market_priors
from household_planner.engine import run_simulation
from household_planner.events.scenario import ResolvedScenario, load_scenarios
from household_planner.result import PER_PATH_WEALTH, OutputBasis, PerPathResults, SimulationResult
from tests.example_fixture import EARLIER_EXAMPLE

SCENARIOS = load_scenarios(EARLIER_EXAMPLE)
SCENARIO = SCENARIOS[0]
MARKET = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")


def _run(
    scenario: ResolvedScenario = SCENARIO, n_paths: int = 50, months: int = 24, seed: int = 7
) -> SimulationResult:
    return run_simulation(
        scenario, MARKET, n_paths=n_paths, months=months, seed=seed, per_path=True
    )


def _stressed() -> ResolvedScenario:
    """Return the example scenario with living costs high enough to exhaust savings."""
    household = SCENARIO.household
    spending = dataclasses.replace(
        household.spending, living_monthly_gbp=2_700.0, living_floor_monthly_gbp=1_900.0
    )
    return dataclasses.replace(
        SCENARIO, household=dataclasses.replace(household, spending=spending)
    )


def _invented(wealth: list[float]) -> SimulationResult:
    """Return a result whose wealth metrics all hold the given invented values."""
    values = np.array(wealth, dtype=float)
    paths = PerPathResults(
        seed=1,
        months=12,
        low_cash=np.zeros(len(values), dtype=bool),
        home_equity=np.zeros(len(values)),
        **dict.fromkeys(PER_PATH_WEALTH, values),
    )
    summary = dict.fromkeys(
        (
            "end_liquid",
            "end_pension",
            "end_home_equity",
            "end_child_savings",
            "end_wealth_p10",
            "end_wealth_p50",
            "end_wealth_p90",
        ),
        0,
    )
    return SimulationResult(name="Example", low_cash_pct=0.0, per_path=paths, **summary)


def test_per_path_results_are_optional() -> None:
    """Check that per-path results appear only on request and leave other outputs unchanged."""
    plain = run_simulation(SCENARIO, MARKET, n_paths=50, months=24, seed=7)
    detailed = _run()

    assert plain.per_path is None
    assert detailed.per_path is not None
    assert dataclasses.replace(detailed, per_path=None) == plain


def test_per_path_percentiles_match_the_summary() -> None:
    """Check that each future's final results reproduce the summary outputs."""
    result = _run(_stressed(), n_paths=200, months=60)
    paths = result.per_path

    assert (paths.seed, paths.months) == (7, 60)
    for name in (*PER_PATH_WEALTH, "low_cash"):
        assert getattr(paths, name).shape == (200,)
    np.testing.assert_array_equal(
        paths.total_wealth,
        paths.accessible_savings + paths.pension + paths.home_equity - paths.unpaid,
    )
    assert np.all(np.isfinite(paths.home_equity))
    assert [round(float(v)) for v in np.percentile(paths.total_wealth, (10, 50, 90))] == [
        result.end_wealth_p10,
        result.end_wealth_p50,
        result.end_wealth_p90,
    ]
    assert round(float(np.percentile(paths.accessible_savings, 50))) == result.end_liquid
    assert round(float(np.percentile(paths.pension, 50))) == result.end_pension
    assert round(float(np.percentile(paths.home_equity, 50))) == result.end_home_equity
    assert round(float(np.percentile(paths.child_savings, 50))) == result.end_child_savings
    assert paths.low_cash.dtype == bool
    assert 0 < result.low_cash_pct < 100
    assert round(float(np.mean(paths.low_cash) * 100.0), 2) == result.low_cash_pct


def test_per_path_results_are_deterministic_and_read_only() -> None:
    """Check that the same inputs and seed give identical results that cannot be changed."""
    first, second = _run(), _run()

    assert first == second
    assert first.per_path != _run(seed=8).per_path
    assert compare_results(first, second) == compare_results(second, first)
    with pytest.raises(ValueError, match="read-only"):
        first.per_path.total_wealth[0] = 0.0


def test_paired_differences_subtract_the_reference() -> None:
    """Check the differences, their percentiles, and the share of futures ahead."""
    scenario = _invented([100.0, 300.0, 500.0, 700.0, 900.0])
    reference = _invented([200.0, 300.0, 400.0, 500.0, 600.0])

    differences = compare_results(scenario, reference)

    assert set(differences) == set(PER_PATH_WEALTH)
    for difference in differences.values():
        assert difference.basis is OutputBasis.TODAYS_MONEY
        np.testing.assert_array_equal(difference.values, [-100.0, 0.0, 100.0, 200.0, 300.0])
        assert (difference.p10, difference.p50, difference.p90) == (-60, 100, 260)
        assert difference.ahead_pct == 60.0


def test_each_metric_is_compared_with_its_own() -> None:
    """Check that every wealth metric is paired with the same metric of the reference."""
    scenario, reference = _run(SCENARIOS[2]), _run()

    differences = compare_results(scenario, reference)

    for name in PER_PATH_WEALTH:
        expected = getattr(scenario.per_path, name) - getattr(reference.per_path, name)
        np.testing.assert_array_equal(differences[name].values, expected)
    assert np.any(differences["total_wealth"].values != 0)


def test_comparing_a_result_with_itself_gives_zero() -> None:
    """Check that a result compared with itself has no differences and is never ahead."""
    result = _run()

    for difference in compare_results(result, result).values():
        assert not np.any(difference.values)
        assert (difference.p10, difference.p50, difference.p90, difference.ahead_pct) == (
            0,
            0,
            0,
            0,
        )


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"seed": 8}, "different seeds: 8 and 7"),
        ({"n_paths": 40}, "different numbers of futures: 40 and 50"),
        ({"months": 12}, "different lengths in months: 12 and 24"),
    ],
)
def test_unpaired_results_are_refused(change: dict[str, int], message: str) -> None:
    """Check that results from different seeds, numbers of futures, or lengths are refused."""
    with pytest.raises(ValueError, match=message):
        compare_results(_run(**change), _run())


def test_results_without_per_path_values_are_refused() -> None:
    """Check that a comparison needs per-path results on both sides."""
    plain = run_simulation(SCENARIO, MARKET, n_paths=50, months=24, seed=7)

    with pytest.raises(ValueError, match="per_path=True"):
        compare_results(plain, _run())
    with pytest.raises(ValueError, match="per_path=True"):
        compare_results(_run(), plain)
