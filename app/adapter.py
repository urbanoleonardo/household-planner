"""Loads config sets and runs their scenarios on the engine."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path

from app.fits import NO_FITS, LoadedFits, engine_fits
from app.outputs import Output, describe_outputs
from household_planner.calendar import CalendarMonth, SimulationPeriod
from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    ConfigSet,
    EventSchema,
    MarketPriors,
    load_config_set,
)
from household_planner.config_migration import earlier_config_error, is_earlier_folder
from household_planner.engine import run_simulation
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, Timing
from household_planner.events.scenario import ResolvedScenario, resolve_scenarios
from household_planner.result import SimulationResult

DEFAULT_PATHS = 50_000
DEFAULT_SEED = 2026


@dataclass(frozen=True)
class ScenarioResult:
    """The result of one scenario.

    Attributes:
        result: The engine's result.
        outputs: The same outputs with their labels and bases.
        period: The months of the run that produced the result.
        fits: The saved fits the run used, by driver.
    """

    result: SimulationResult
    outputs: tuple[Output, ...]
    period: SimulationPeriod
    fits: LoadedFits = NO_FITS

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
        ConfigError: If the folder or one of its files is missing or invalid, or the folder
            holds an earlier format that must be converted first.
    """
    schema = EventSchema(EventConfig, Timing, REGISTRY.config_types())
    if folder is None:
        return load_config_set(schema, DEFAULT_CONFIG_FOLDER)
    path = Path(folder).expanduser()
    if path.is_dir() and is_earlier_folder(path):
        raise earlier_config_error(path)
    return load_config_set(schema, path)


def _choose(
    config: ConfigSet, names: Iterable[str] | None, current_month: CalendarMonth | None
) -> tuple[ResolvedScenario, ...]:
    """Resolve the chosen scenarios in the given order."""
    household = config.household
    if names is None:
        return resolve_scenarios(household, current_month=current_month)
    by_name = {scenario.name: scenario for scenario in household.scenarios}
    chosen = list(names)
    unknown = [name for name in chosen if name not in by_name]
    if unknown:
        raise ConfigError(f"Unknown scenario '{unknown[0]}'.", unknown[0])
    if len(set(chosen)) != len(chosen):
        raise ConfigError("Each scenario can be chosen only once.")
    chosen_only = replace(household, scenarios=tuple(by_name[n] for n in chosen))
    return resolve_scenarios(chosen_only, current_month=current_month)


def _run(
    scenarios: tuple[ResolvedScenario, ...],
    market: MarketPriors,
    n_paths: int,
    seed: int,
    months: int | None,
    fits: LoadedFits,
) -> Iterator[ScenarioResult]:
    """Simulate the scenarios one at a time."""
    for scenario in scenarios:
        length = scenario.simulation_months if months is None else months
        result = run_simulation(
            scenario,
            market,
            n_paths=n_paths,
            months=length,
            seed=seed,
            monthly=True,
            fits=engine_fits(fits),
        )
        period = SimulationPeriod(scenario.calendar.start, length)
        cpi = engine_fits(fits).get("cpi")
        outputs = describe_outputs(result, scenario, market, length, cpi)
        yield ScenarioResult(result, outputs, period, fits)


def run_scenarios(
    config: ConfigSet,
    scenario_names: Iterable[str] | None = None,
    *,
    n_paths: int = DEFAULT_PATHS,
    seed: int = DEFAULT_SEED,
    months: int | None = None,
    current_month: CalendarMonth | None = None,
    fits: LoadedFits = NO_FITS,
) -> Iterator[ScenarioResult]:
    """Simulate chosen scenarios with one seed and path count.

    Each scenario runs when the caller asks for its result, so stopping early skips the rest.

    Args:
        config: The config set to simulate.
        scenario_names: Names of the scenarios to run, in order, or `None` for all of them.
        n_paths: Number of simulated paths per scenario.
        seed: Seed for the random draws of every scenario.
        months: Number of simulated months. Defaults to the configured length.
        current_month: The month a current-month start resolves to.
        fits: Saved fits by driver. A run needs a complete set.

    Returns:
        An iterator that yields each scenario's result, with its monthly metrics, as it finishes.

    Raises:
        ConfigError: If a name is unknown or repeated, or a scenario is invalid. Errors found
            during a run are raised when its result is requested.
    """
    scenarios = _choose(config, scenario_names, current_month)
    return _run(scenarios, config.market, n_paths, seed, months, fits)
