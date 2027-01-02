"""Tests that scenarios share their random paths under one seed."""

import dataclasses
import math
from collections.abc import Callable
from typing import Any

import numpy as np
import pytest

from household_planner.config import DEFAULT_CONFIG_FOLDER, load_market_priors
from household_planner.draws import DrawSource
from household_planner.engine import run_simulation
from household_planner.events.base import EventConfig, Timing
from household_planner.events.scenario import ResolvedScenario, load_scenarios
from tests.example_fixture import EARLIER_EXAMPLE

SCENARIOS = load_scenarios(EARLIER_EXAMPLE)
MARKET = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
METHODS = ("normal", "uniform", "random", "standard_t")
SOURCES = {
    "macro.bank_rate.parameters",
    "macro.bond_returns.parameters",
    "macro.bond_returns.shock",
    "macro.cpi.parameters",
    "macro.driver_correlations.bank_rate",
    "macro.driver_correlations.bond_returns",
    "macro.driver_correlations.cpi",
    "macro.driver_correlations.equity_developed",
    "macro.driver_correlations.house_prices",
    "macro.driver_correlations.mortgage_spread",
    "macro.driver_correlations.parameters",
    "macro.driver_correlations.usd_gbp",
    "macro.equity_correlation.parameters",
    "macro.equity_developed.shock",
    "macro.equity_us_large_cap.shock",
    "macro.house_prices.K02000001.all.parameters",
    "macro.ltv_premium.parameters",
    "macro.ltv_premium.shock",
    "macro.mortgage_spread.parameters",
    "macro.rpi_gap_post_reform.parameters",
    "macro.rpi_gap_post_reform.shock",
    "macro.rpi_gap_pre_reform.parameters",
    "macro.rpi_gap_pre_reform.shock",
    "macro.savings_spread.parameters",
    "macro.savings_spread.shock",
    "macro.usd_gbp.parameters",
    "macro.usd_gbp.shock",
    "job.salary_growth",
    "job.bonus",
    "spending.living",
    "spending.shock",
    "spending.shock_size",
}
Key = tuple[str, str | None, int]


@dataclasses.dataclass(frozen=True)
class _Draw:
    method: str
    args: tuple[float, ...]
    values: np.ndarray


@pytest.fixture
def record(monkeypatch: pytest.MonkeyPatch) -> Callable[..., dict[Key, _Draw]]:
    """Return a function that runs a scenario and returns its draws by identity."""
    calls: dict[Key, _Draw] = {}

    def wrap(method: str, original: Callable[..., np.ndarray]) -> Callable[..., np.ndarray]:
        def recording(self: DrawSource, source: str, *args: float) -> np.ndarray:
            values = original(self, source, *args)
            key = (source, self.member, self.month)
            assert key not in calls, key
            calls[key] = _Draw(method, args, values)
            return values

        return recording

    for method in METHODS:
        monkeypatch.setattr(DrawSource, method, wrap(method, getattr(DrawSource, method)))

    def run(scenario: ResolvedScenario, **settings: Any) -> dict[Key, _Draw]:
        calls.clear()
        run_simulation(scenario, MARKET, **({"n_paths": 20, "seed": 7} | settings))
        return dict(calls)

    return run


def _event(scenario: ResolvedScenario, event_id: str) -> EventConfig[Any]:
    return next(e for e in scenario.events if e.id == event_id)


def _with(
    scenario: ResolvedScenario, event_id: str, event: EventConfig[Any] | None
) -> ResolvedScenario:
    """Return a scenario with one event replaced or removed."""
    events = [event if e.id == event_id else e for e in scenario.events]
    return dataclasses.replace(scenario, events=tuple(e for e in events if e is not None))


def _both_full() -> ResolvedScenario:
    """Return a scenario in which both members' jobs use every job draw."""
    scenario = SCENARIOS[0]
    config = dataclasses.replace(_event(scenario, "primary_job").config, member="partner")
    primary, partner = scenario.household.members
    partner = dataclasses.replace(
        partner, current_job=dataclasses.replace(partner.current_job, config=config)
    )
    household = dataclasses.replace(scenario.household, members=(primary, partner))
    return dataclasses.replace(scenario, household=household)


def _assert_same(first: dict[Key, _Draw], second: dict[Key, _Draw]) -> None:
    assert first and first.keys() == second.keys()
    for key, draw in first.items():
        np.testing.assert_array_equal(draw.values, second[key].values, err_msg=str(key))


def _only(
    draws: dict[Key, _Draw],
    prefix: str = "",
    member: str | None = None,
    months: range = range(10_000),
) -> dict[Key, _Draw]:
    """Return the draws whose source starts with `prefix`, for `member` if given, in `months`."""
    return {
        key: draw
        for key, draw in draws.items()
        if key[0].startswith(prefix) and (member is None or key[1] == member) and key[2] in months
    }


def test_every_source_is_keyed_by_month_and_member(record: Any) -> None:
    """Check that all 13 sources are drawn and only job draws belong to a member."""
    draws = record(_both_full())

    assert {source for source, _, _ in draws} == SOURCES
    for source, member, _ in draws:
        expected = {"primary", "partner"} if source.startswith("job.") else {None}
        assert member in expected, source


def test_different_events_share_market_and_spending_draws(record: Any) -> None:
    """Check that scenarios with different events get the same market and spending draws."""
    scenario = SCENARIOS[0]
    reduced = dataclasses.replace(
        scenario, events=tuple(e for e in scenario.events if e.type == "child")
    )
    full, fewer = record(scenario), record(reduced)

    for prefix in ("macro.", "spending."):
        _assert_same(_only(full, prefix), _only(fewer, prefix))


def test_job_draws_are_independent_per_member(record: Any) -> None:
    """Check that two members with the same job settings get different draws."""
    draws = record(_both_full())

    for source in ("job.salary_growth", "job.bonus"):
        month = next(m for s, _, m in draws if s == source)
        primary = draws[(source, "primary", month)]
        partner = draws[(source, "partner", month)]
        assert primary.args == partner.args
        assert not np.array_equal(primary.values, partner.values)


def test_one_members_job_does_not_affect_anothers(record: Any) -> None:
    """Check that changing, removing, or renaming a job leaves the other member's draws."""
    scenario = _both_full()
    job = _event(scenario, "primary_job")
    expected = _only(record(scenario), member="partner")

    changed = dataclasses.replace(job, config=dataclasses.replace(job.config, bonus_std=0.2))
    later = dataclasses.replace(job, id="other_offer", timing=Timing(6, None))
    for variant in (changed, later, None):
        draws = record(_with(scenario, "primary_job", variant))
        _assert_same(expected, _only(draws, member="partner"))


def test_job_and_housing_draws_ignore_event_ids(record: Any) -> None:
    """Check that renaming the job and housing events keeps their draws."""
    scenario = SCENARIOS[0]
    renamed = dataclasses.replace(
        scenario,
        events=tuple(
            dataclasses.replace(e, id=f"new_{e.id}") if e.type in ("job", "new_home") else e
            for e in scenario.events
        ),
    )

    _assert_same(record(scenario), record(renamed))


def test_skipping_an_earlier_draw_keeps_later_draws(record: Any) -> None:
    """Check that a job starting later gets the same bonus draws in the same months."""
    scenario = SCENARIOS[0]
    job = _event(scenario, "primary_job")
    later = _with(scenario, "primary_job", dataclasses.replace(job, timing=Timing(12, None)))
    _assert_same(
        _only(record(scenario), "job.bonus", "primary", range(12, scenario.simulation_months)),
        _only(record(later), "job.bonus", "primary"),
    )


def test_shorter_run_matches_the_start_of_a_longer_run(record: Any) -> None:
    """Check that a shorter run's draws equal the first months of a longer run's."""
    short = record(SCENARIOS[0], months=40)
    long = record(SCENARIOS[0], months=120)

    early = range(40)
    _assert_same(
        {key: draw for key, draw in short.items() if key[2] is None or key[2] in early},
        _only(long, months=early),
    )


def test_shared_inputs_give_identical_outputs() -> None:
    """Check that outputs driven by shared inputs match across the example scenarios."""
    results = [run_simulation(s, MARKET, n_paths=200, seed=7) for s in SCENARIOS]

    assert len({r.end_child_savings for r in results}) == 1
    assert len({r.remortgage_payment_p50 for r in results}) == 1
    assert len({r.end_pension for r in results}) > 1


def _moments(draw: _Draw) -> tuple[float, float]:
    """Return the mean and standard deviation of a draw's distribution."""
    if draw.method == "normal":
        return draw.args[0], draw.args[1]
    if draw.method == "standard_t":
        df = draw.args[0]
        return 0.0, math.sqrt(df / (df - 2))
    low, high = draw.args if draw.method == "uniform" else (0.0, 1.0)
    return (low + high) / 2, (high - low) / math.sqrt(12)


def test_each_source_keeps_its_distribution(record: Any) -> None:
    """Check that every source's draws match their configured mean and spread."""
    draws = record(_both_full(), n_paths=2_000)

    for source in sorted(SOURCES):
        chosen = [draw for key, draw in draws.items() if key[0] == source]
        standardized = []
        for draw in chosen:
            mean, std = _moments(draw)
            standardized.append((draw.values - mean) / std)
        values = np.concatenate(standardized)
        assert abs(values.mean()) < 5 / math.sqrt(values.size), source
        assert values.std() == pytest.approx(1.0, abs=0.1), source
