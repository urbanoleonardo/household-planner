"""Tests for the five-year example household in `configs/`."""

from household_planner.comparison import compare_results
from household_planner.config import DEFAULT_CONFIG_FOLDER, EventSchema, load_config_set
from household_planner.engine import run_simulation
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, Timing
from household_planner.events.scenario import load_scenarios

SCHEMA = EventSchema(EventConfig, Timing, REGISTRY.config_types())
SCENARIOS = load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")


def test_every_example_event_starts_within_five_years() -> None:
    """Check that each scenario runs for 60 months and starts every event inside them."""
    for scenario in SCENARIOS:
        assert scenario.simulation_months == 60
        for event in scenario.events:
            assert isinstance(event.timing.start, int)
            assert 0 <= event.timing.start < 60


def test_example_adults_hold_jobs_with_growing_pay() -> None:
    """Check that both adults start in a job whose pay grows."""
    for member in SCENARIOS[0].household.members:
        assert member.current_job is not None
        job = member.current_job.config
        assert job.pay_rules == "full"
        assert job.salary_growth_mean > 0


def test_example_scenarios_differ_and_the_move_is_affordable() -> None:
    """Check that most futures can buy in month 36 and each choice has a clear effect."""
    market = load_config_set(SCHEMA).market
    (home,) = [event for event in SCENARIOS[1].events if event.type == "new_home"]
    assert home.timing.start == 36

    stay, move, change = (
        run_simulation(scenario, market, n_paths=500, per_path=True) for scenario in SCENARIOS
    )

    assert move.could_not_buy_pct is not None
    assert move.could_not_buy_pct < 20
    moved = compare_results(move, stay)["total_wealth"]
    assert moved.p50 < -10_000
    assert moved.ahead_pct < 10
    changed = compare_results(change, stay)["total_wealth"]
    assert changed.p50 > 5_000
    assert changed.ahead_pct > 90
