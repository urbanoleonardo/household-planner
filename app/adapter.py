"""Loads config sets and runs their scenarios on the engine."""

from __future__ import annotations

import os
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path

from app.fits import NO_FITS, LoadedFits, engine_fits
from app.outputs import Output, describe_outputs
from app.wealth_path import PathCollector
from household_planner.calendar import CalendarMonth, SimulationPeriod
from household_planner.comparison import PairedDifference, compare_results
from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    ConfigSet,
    EventSchema,
    MarketPriors,
    load_config_set,
)
from household_planner.config_io import REPOSITORY_ROOT
from household_planner.config_migration import earlier_config_error, is_earlier_folder
from household_planner.engine import run_simulation
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, Timing
from household_planner.events.scenario import ResolvedScenario, resolve_scenarios
from household_planner.fits import FitError
from household_planner.result import SimulationResult
from household_planner.stress_cases import (
    BANK,
    BANK_FILE,
    CASES,
    CRASH,
    DEVELOPED_FILE,
    EXCHANGE_FILE,
    HPI_FILE,
    INFLATION,
    US_LARGE_CAP_FILE,
    find_hpi_file,
    run_stress_case,
)
from household_planner.stress_download import COMMAND as STRESS_COMMAND
from household_planner.stress_download import default_folder as default_stress_folder

DEFAULT_PATHS = 10_000
DEFAULT_SEED = 2026
STRESS_SOURCES_VARIABLE = "HOUSEHOLD_PLANNER_STRESS_SOURCES"
"""Folder of downloaded market series for the named stress cases, outside the repository."""
STRESS_DATA_FOLDER = "stress-data"
"""Folder inside an external config folder that can hold those market series."""
_HISTORICAL_FILES = (HPI_FILE, DEVELOPED_FILE, US_LARGE_CAP_FILE, EXCHANGE_FILE)
_STRESS_FILES = {CRASH: _HISTORICAL_FILES, INFLATION: _HISTORICAL_FILES, BANK: (BANK_FILE,)}


@dataclass(frozen=True)
class SkippedEvent:
    """A life event that starts after the run ends.

    Attributes:
        id: Identifier of the event.
        name: Label of the event.
        start: First active month, counted from 0 at the start of the simulation.
    """

    id: str
    name: str
    start: int


@dataclass(frozen=True)
class ScenarioResult:
    """The result of one scenario.

    Attributes:
        result: The engine's result.
        outputs: The same outputs with their labels and bases.
        period: The months of the run that produced the result.
        fits: The saved fits the run used, by driver.
        wealth_paths: A few simulated futures of total wealth, one series per future.
        skipped: Life events that start after the run ends, in date order.
    """

    result: SimulationResult
    outputs: tuple[Output, ...]
    period: SimulationPeriod
    fits: LoadedFits = NO_FITS
    wealth_paths: tuple[tuple[float, ...], ...] = ()
    skipped: tuple[SkippedEvent, ...] = ()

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


def skipped_events(scenario: ResolvedScenario, months: int) -> tuple[SkippedEvent, ...]:
    """Return the life events of a scenario that start after a run of `months` months."""
    late = [
        SkippedEvent(event.id, event.name, event.timing.start)
        for event in scenario.view(months).events
        if event.timing.start >= months
    ]
    return tuple(sorted(late, key=lambda event: event.start))


def wealth_gap(run: ScenarioResult, base: ScenarioResult) -> PairedDifference:
    """Return the engine's paired difference in total wealth between a result and a reference.

    Raises:
        ValueError: If the two results do not share the same simulated futures.
    """
    return compare_results(run.result, base.result)["total_wealth"]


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
        paths = PathCollector(n_paths, scenario.household.pension_tax_rate)
        result = run_simulation(
            scenario,
            market,
            n_paths=n_paths,
            months=length,
            seed=seed,
            monthly=True,
            per_path=True,
            fits=engine_fits(fits),
            trace=paths,
        )
        period = SimulationPeriod(scenario.calendar.start, length)
        cpi = engine_fits(fits).get("cpi")
        outputs = describe_outputs(result, scenario, market, length, cpi)
        skipped = skipped_events(scenario, length)
        yield ScenarioResult(result, outputs, period, fits, paths.paths(), skipped)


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
        An iterator that yields each scenario's result, with its monthly metrics and each
        future's final wealth, as it finishes.

    Raises:
        ConfigError: If a name is unknown or repeated, or a scenario is invalid. Errors found
            during a run are raised when its result is requested.
    """
    scenarios = _choose(config, scenario_names, current_month)
    return _run(scenarios, config.market, n_paths, seed, months, fits)


@dataclass(frozen=True)
class StressOutcome:
    """One named stress case for one scenario.

    Attributes:
        case: The case name.
        scenario: The scenario that was run.
        end_wealth_p50: Ending typical total wealth in today's money, or `None` if the case failed.
        error: Why the case did not finish, or `None` when it quoted a figure.
    """

    case: str
    scenario: str
    end_wealth_p50: int | None = None
    error: str | None = None


def stress_sources_folder(config_folder: str | Path | None = None) -> Path:
    """Return the folder of market series for the stress cases.

    `HOUSEHOLD_PLANNER_STRESS_SOURCES` comes first. Next is stress data kept with an external
    config folder: its `stress-data` folder, or the config folder itself when it holds any of
    the files. Otherwise the default user folder of the download command is used.
    """
    override = os.environ.get(STRESS_SOURCES_VARIABLE)
    if override:
        return Path(override).expanduser()
    return _config_stress_folder(config_folder) or default_stress_folder()


def _config_stress_folder(config_folder: str | Path | None) -> Path | None:
    """Return stress data kept with an external config folder, if there is any."""
    if config_folder is None:
        return None
    root = Path(config_folder).expanduser()
    try:
        if root.resolve().is_relative_to(REPOSITORY_ROOT):
            return None
    except OSError:
        return root
    nested = root / STRESS_DATA_FOLDER
    if nested.is_dir():
        return nested
    files = (*_HISTORICAL_FILES, BANK_FILE)
    return root if any(_has_stress_file(root, name) for name in files) else None


def _has_stress_file(folder: Path, name: str) -> bool:
    if name == HPI_FILE:
        return find_hpi_file(folder) is not None
    return (folder / name).is_file()


def missing_stress_cases(sources: str | Path | None) -> tuple[str, ...]:
    """Return the market stress cases whose data files are not in the sources folder."""
    folder = None if sources is None else Path(sources).expanduser().resolve()
    if folder is None or folder.is_relative_to(REPOSITORY_ROOT):
        return tuple(_STRESS_FILES)
    return tuple(
        case
        for case, files in _STRESS_FILES.items()
        if not all(_has_stress_file(folder, name) for name in files)
    )


def stress_data_help(config_folder: str | Path | None = None) -> str:
    """Say how to download the market data for the stress cases."""
    command = f'"{STRESS_COMMAND}"'
    if os.environ.get(STRESS_SOURCES_VARIABLE):
        return (
            f"To get it, run {command} followed by the folder named by {STRESS_SOURCES_VARIABLE}."
        )
    kept = _config_stress_folder(config_folder)
    if kept is None:
        return f"To get it, run {command} in the project folder."
    where = "your config folder"
    if kept != Path(str(config_folder)).expanduser():
        where = f"the {STRESS_DATA_FOLDER} folder inside your config folder"
    return f"To get it, run {command} followed by the path of {where}."


def run_one_stress(
    config: ConfigSet,
    scenario_name: str,
    case: str,
    *,
    n_paths: int = DEFAULT_PATHS,
    seed: int = DEFAULT_SEED,
    months: int | None = None,
    current_month: CalendarMonth | None = None,
    fits: LoadedFits = NO_FITS,
    sources: str | Path | None = None,
) -> StressOutcome:
    """Run one stress case with the same settings as the quoted range.

    A failure is returned on the outcome so the Monte Carlo results can stay on screen.
    """
    if case not in CASES:
        return StressOutcome(case, scenario_name, error=f"{case}: unknown stress case.")
    try:
        (scenario,) = _choose(config, [scenario_name], current_month)
        result = run_stress_case(
            case,
            scenario,
            config.market,
            engine_fits(fits),
            n_paths=n_paths,
            months=months,
            seed=seed,
            sources=sources,
        )
    except (ConfigError, FitError, ValueError, OSError) as error:
        return StressOutcome(case, scenario_name, error=str(error) or type(error).__name__)
    return StressOutcome(case, scenario_name, result.end_wealth_p50)
