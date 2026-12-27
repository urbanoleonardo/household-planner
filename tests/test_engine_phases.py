"""Tests for the phased core loop."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

import pytest

from household_planner import engine
from household_planner.config import load_config_set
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
from household_planner.events.legacy import built_events, legacy_events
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


def _run(n_paths: int = 2) -> None:
    """Run the first example scenario."""
    config = load_config_set()
    engine.run_10y_sim(
        config.household, config.household.scenarios[0], config.market, n_paths=n_paths
    )


def test_core_loop_runs_phases_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that setup comes first and each month runs the design's steps in order."""
    log: list[Any] = []
    probe = EventConfig("probe", "probe", "Probe", Timing(0, 1), _ProbeConfig())
    registry = PrimitiveRegistry(
        [engine.REGISTRY.get(name) for name in engine.REGISTRY.config_types()] + [_Probe(log)]
    )
    monkeypatch.setattr(engine, "REGISTRY", registry)
    monkeypatch.setattr(
        engine,
        "legacy_events",
        lambda household, scenario: (*legacy_events(household, scenario), probe),
    )
    _log_call(monkeypatch, Macro, "inflation", log)
    _log_call(monkeypatch, Spending, "bills", log)
    _log_call(monkeypatch, Spending, "shock", log)
    _log_call(monkeypatch, engine, "settle", log)

    _run()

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
    """Check that each draw happens in the phase the design assigns it."""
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


def test_legacy_adapter_returns_events() -> None:
    """Check that the adapter turns the current config into uniquely named events."""
    config = load_config_set()
    events = legacy_events(config.household, config.household.scenarios[0])

    assert events
    assert all(isinstance(event, EventConfig) for event in events)
    assert len({event.id for event in events}) == len(events)
    assert built_events(events, PrimitiveRegistry()) == ()
