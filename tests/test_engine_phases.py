"""Tests for the phased core loop."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any, ClassVar

import pytest

from household_planner import engine
from household_planner.config import DEFAULT_CONFIG_FOLDER, load_market_priors
from household_planner.draws import DrawSource
from household_planner.events import PrimitiveRegistry
from household_planner.events.base import (
    Claim,
    EventConfig,
    MonthContext,
    Phase,
    ResolvedEvent,
    RunContext,
    ScenarioView,
    Timing,
)
from household_planner.events.scenario import load_scenarios
from household_planner.macro import Macro
from household_planner.spending import Spending


@dataclass(frozen=True)
class _ProbeConfig:
    """Config of a test-only event."""


class _Probe:
    """Test-only primitive that records setup and every phase."""

    type: ClassVar[str] = "probe"
    config_type: ClassVar[type] = _ProbeConfig
    phases: ClassVar[tuple[Phase, ...]] = tuple(Phase)

    def __init__(self, log: list[Any]) -> None:
        self.log = log

    def milestones(self, event: EventConfig[_ProbeConfig]) -> Mapping[str, int]:
        return {}

    def claims(self, event: EventConfig[_ProbeConfig]) -> tuple[Claim, ...]:
        return ()

    def validate(self, event: ResolvedEvent[_ProbeConfig], scenario: ScenarioView) -> None:
        pass

    def bind(self, event: ResolvedEvent[_ProbeConfig], run: RunContext) -> "_Probe":
        assert isinstance(run.state, engine.RunState)
        self.log.append("setup")
        return self

    def step(self, phase: Phase, month: MonthContext) -> None:
        assert isinstance(month.state, engine.MonthState)
        if month.month == 0:
            self.log.append(phase)


def _log_call(monkeypatch: pytest.MonkeyPatch, owner: Any, name: str, log: list[Any]) -> None:
    """Record each call of a function or method in `log`."""
    original: Callable[..., Any] = getattr(owner, name)

    def recording(*args: Any, **kwargs: Any) -> Any:
        log.append(name)
        return original(*args, **kwargs)

    monkeypatch.setattr(owner, name, recording)


def _run(*extra: EventConfig) -> None:
    """Run the first example scenario with any extra events."""
    scenario = load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")[0]
    market = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
    engine.run_simulation(replace(scenario, events=(*scenario.events, *extra)), market, n_paths=2)


def test_core_loop_runs_phases_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that setup comes first and each month runs its phases and core steps in order."""
    log: list[Any] = []
    probe = EventConfig("probe", "probe", "Probe", Timing(0, 1), _ProbeConfig())
    registry = PrimitiveRegistry(
        [engine.REGISTRY.get(name) for name in engine.REGISTRY.config_types()] + [_Probe(log)]
    )
    monkeypatch.setattr(engine, "REGISTRY", registry)
    _log_call(monkeypatch, Macro, "inflation", log)
    _log_call(monkeypatch, Spending, "bills", log)
    _log_call(monkeypatch, Spending, "shock", log)
    _log_call(monkeypatch, engine, "settle", log)

    _run(probe)

    assert log[:14] == [
        "setup",
        "inflation",
        Phase.HOME_VALUE,
        Phase.PAY_GROWTH,
        Phase.FINANCING,
        Phase.PLANS,
        Phase.INCOME,
        "bills",
        Phase.SPENDING,
        "shock",
        Phase.SAVING,
        "settle",
        Phase.REPORT,
        "inflation",
    ]


def test_draws_stay_in_their_phases(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that each draw source is used only during setup or in its expected phase."""
    current: list[Any] = ["setup"]
    seen: dict[str, set[Any]] = {}
    step = engine.Timeline.step

    def track(self: engine.Timeline, phase: Phase, month: MonthContext) -> None:
        current[0] = phase
        step(self, phase, month)

    monkeypatch.setattr(engine.Timeline, "step", track)
    for method in ("normal", "uniform", "random", "standard_t"):
        original = getattr(DrawSource, method)

        def record(self: DrawSource, source: str, *args: Any, _original=original) -> Any:
            seen.setdefault(source, set()).add(current[0])
            return _original(self, source, *args)

        monkeypatch.setattr(DrawSource, method, record)

    _run()

    expected = {
        "macro.shared": "setup",
        "housing.valuation": Phase.HOME_VALUE,
        "housing.home_value_growth": Phase.HOME_VALUE,
        "job.salary_growth": Phase.PAY_GROWTH,
        "housing.mortgage_rate": Phase.FINANCING,
        "job.rsu": Phase.INCOME,
        "job.bonus": Phase.INCOME,
        "spending.living": Phase.INCOME,
        "spending.shock": Phase.SPENDING,
        "spending.shock_size": Phase.SPENDING,
        "macro.isa": Phase.SAVING,
        "macro.pension": Phase.SAVING,
    }
    for source, phase in expected.items():
        assert seen[source] == {phase}, source
