"""The state of one app session, which outlives the pages that show it."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.adapter import DEFAULT_PATHS, DEFAULT_SEED, ScenarioResult, StressOutcome
from app.fits import FitSet, load_run_fits
from app.style import CB_SOFT
from household_planner.calendar import Calendar, CalendarMonth, SimulationPeriod, local_month
from household_planner.config import ConfigError, ConfigSet
from household_planner.events.scenario import resolve_period


@dataclass
class AppState:
    """Inputs, selection, run status, and results of the app.

    Attributes:
        config: The loaded config set, or `None` if it could not be loaded.
        set_name: Name of the loaded set.
        load_error: Why the config set could not be loaded.
        selected: Name of the selected scenario, or `None` for Shared setup.
        colors: The color of each scenario.
        results: Results of the last successful run.
        running: Whether a run is in progress.
        current: Name of the scenario being simulated.
        completed: Number of scenarios finished in the current run.
        error: Why the last run failed.
        n_paths: Number of simulated paths per scenario.
        seed: Seed for every scenario.
        display_settings: Settings that change only how results are shown.
        baseline: The config set as loaded, which Reset all edits restores.
        ran_with: The config set that produced `results`.
        open_sections: Whether each input section was left open.
        current_month: The month a current-month start resolves to for the loaded set.
        config_folder: The external folder the inputs came from, which may hold saved fits.
            Without that folder, or when it has no saved fits, the committed UK historical fits
            are used.
        fits: The saved fits for the next run.
        stress: Named stress cases run on request for `results`, beside the Monte Carlo range.
        page: The newest page that shows this state, which the next page takes over from.
    """

    config: ConfigSet | None
    set_name: str
    load_error: str | None = None
    selected: str | None = None
    colors: dict[str, str] = field(default_factory=dict)
    results: tuple[ScenarioResult, ...] = ()
    running: bool = False
    current: str = ""
    completed: int = 0
    error: str | None = None
    n_paths: int = DEFAULT_PATHS
    seed: int = DEFAULT_SEED
    display_settings: dict[str, Any] = field(default_factory=dict)
    baseline: ConfigSet | None = None
    ran_with: ConfigSet | None = None
    open_sections: dict[str, bool] = field(default_factory=dict)
    current_month: CalendarMonth = field(default_factory=local_month)
    config_folder: Path | None = None
    fits: FitSet = field(default_factory=FitSet, init=False)
    stress: tuple[StressOutcome, ...] = ()
    page: Any = field(default=None, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.baseline is None:
            self.baseline = self.config
        self.reload_fits()
        names = self.scenario_names
        if self.selected is None and names:
            self.selected = names[0]
        for name in names:
            self.color(name)

    @property
    def scenario_names(self) -> tuple[str, ...]:
        """Names of the scenarios in config order."""
        if self.config is None:
            return ()
        return tuple(scenario.name for scenario in self.config.household.scenarios)

    @property
    def period(self) -> SimulationPeriod:
        """The simulation period of the current inputs."""
        assert self.config is not None
        return resolve_period(self.config.household, current_month=self.current_month)

    @property
    def edited(self) -> bool:
        """Whether the inputs differ from the loaded set."""
        return self.config != self.baseline

    @property
    def stale(self) -> bool:
        """Whether the inputs changed since the results were produced."""
        return bool(self.results) and self.ran_with is not None and self.config != self.ran_with

    def reload_fits(self) -> None:
        """Read the saved fits for the next run."""
        if self.config is None:
            self.fits = FitSet()
            return
        try:
            start = self.period.start
        except ConfigError:
            start = self.current_month
        calendar = Calendar(start)
        self.fits = load_run_fits(self.config_folder, calendar)

    def reset_edits(self) -> None:
        """Return the inputs to the loaded set."""
        self.config = self.baseline

    def color(self, name: str) -> str:
        """Return a scenario's color, assigning the next palette color to a new one."""
        if name not in self.colors:
            self.colors[name] = CB_SOFT[len(self.colors) % len(CB_SOFT)]
        return self.colors[name]
