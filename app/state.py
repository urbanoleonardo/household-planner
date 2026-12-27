"""The state of one app session."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.adapter import DEFAULT_PATHS, DEFAULT_SEED, ScenarioResult
from app.style import CB_SOFT
from household_planner.config import ConfigSet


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

    def __post_init__(self) -> None:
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

    def color(self, name: str) -> str:
        """Return a scenario's color, assigning the next palette color to a new one."""
        if name not in self.colors:
            self.colors[name] = CB_SOFT[len(self.colors) % len(CB_SOFT)]
        return self.colors[name]
