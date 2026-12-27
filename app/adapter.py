"""Loads config sets and runs their scenarios on the engine."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path

from app.outputs import Output, describe_outputs
from household_planner.calendar import SimulationPeriod
from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    ConfigSet,
    EventSchema,
    MarketPriors,
    load_config_set,
)
from household_planner.engine import run_10y_sim
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, Timing
from household_planner.events.scenario import ResolvedScenario, resolve_scenarios
from household_planner.result import SimulationResult

DEFAULT_PATHS = 50_000
DEFAULT_SEED = 2026
HORIZON_MONTHS = 120


@dataclass(frozen=True)
class ScenarioResult:
    """The result of one scenario.

    Attributes:
        result: The engine's result.
        outputs: The same outputs with their labels and bases.
        period: The months of the run that produced the result.
    """

    result: SimulationResult
    outputs: tuple[Output, ...]
    period: SimulationPeriod

    @property
    def name(self) -> str:
        """Name of the scenario."""
        return self.result.name


def load_inputs(folder: str | Path | None = None) -> ConfigSet:
    """Load a config set.

    Args:
        folder: An external folder with the household and market files, or `None` for the
            synthetic examples.

    Returns:
        The household and market inputs.

    Raises:
        ConfigError: If the folder or one of its files is missing or invalid.
    """
    schema = EventSchema(EventConfig, Timing, REGISTRY.config_types())
    return load_config_set(schema, DEFAULT_CONFIG_FOLDER if folder is None else folder)


def _choose(config: ConfigSet, names: Iterable[str] | None) -> tuple[ResolvedScenario, ...]:
    """Resolve the chosen scenarios in the given order."""
    household = config.household
    if names is None:
        return resolve_scenarios(household)
    by_name = {scenario.name: scenario for scenario in household.scenarios}
    chosen = list(names)
    unknown = [name for name in chosen if name not in by_name]
    if unknown:
        raise ConfigError(f"Unknown scenario '{unknown[0]}'.", unknown[0])
    if len(set(chosen)) != len(chosen):
        raise ConfigError("Each scenario can be chosen only once.")
    return resolve_scenarios(replace(household, scenarios=tuple(by_name[n] for n in chosen)))


def _run(
    scenarios: tuple[ResolvedScenario, ...],
    market: MarketPriors,
    n_paths: int,
    seed: int,
    months: int,
) -> Iterator[ScenarioResult]:
    """Simulate the scenarios one at a time."""
    for scenario in scenarios:
        result = run_10y_sim(scenario, market, n_paths=n_paths, months=months, seed=seed)
        period = SimulationPeriod(scenario.calendar.start, months)
        yield ScenarioResult(result, describe_outputs(result, scenario, market, months), period)


def run_scenarios(
    config: ConfigSet,
    scenario_names: Iterable[str] | None = None,
    *,
    n_paths: int = DEFAULT_PATHS,
    seed: int = DEFAULT_SEED,
    months: int = HORIZON_MONTHS,
) -> Iterator[ScenarioResult]:
    """Simulate chosen scenarios with one seed and path count.

    Each scenario runs when the caller asks for its result, so stopping early skips the rest.

    Args:
        config: The config set to simulate.
        scenario_names: Names of the scenarios to run, in order, or `None` for all of them.
        n_paths: Number of simulated paths per scenario.
        seed: Seed for the random draws of every scenario.
        months: Number of simulated months.

    Returns:
        An iterator that yields each scenario's result as it finishes.

    Raises:
        ConfigError: If a name is unknown or repeated, or a scenario is invalid. Errors found
            during a run are raised when its result is requested.
    """
    return _run(_choose(config, scenario_names), config.market, n_paths, seed, months)
