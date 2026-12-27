"""The `country` life-event primitive."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar

from household_planner.events.base import (
    Claim,
    EventConfig,
    MonthContext,
    Phase,
    ResolvedEvent,
    RunContext,
    ScenarioView,
)
from household_planner.jurisdictions import JURISDICTIONS, load_jurisdiction
from household_planner.jurisdictions.base import Jurisdiction

if TYPE_CHECKING:
    from household_planner.engine import RunState


@dataclass(frozen=True)
class CountryConfig:
    """Settings of a `country` event.

    Attributes:
        jurisdiction: Registry key of the country rules.
    """

    jurisdiction: str


class CountryInstance:
    """A `country` event bound to a run."""

    def __init__(self, run: RunState, jurisdiction: Jurisdiction) -> None:
        self._run = run
        self._jurisdiction = jurisdiction

    def step(self, phase: Phase, month: MonthContext) -> None:
        """Make this country's rules the active jurisdiction."""
        self._run.jurisdiction = self._jurisdiction


class CountryPrimitive:
    """Selects the jurisdiction for the event's months."""

    type: ClassVar[str] = "country"
    config_type: ClassVar[type] = CountryConfig
    phases: ClassVar[tuple[Phase, ...]] = (Phase.HOME_VALUE,)

    def milestones(self, event: EventConfig[CountryConfig]) -> Mapping[str, int]:
        """Return no extra milestones."""
        return {}

    def claims(self, event: EventConfig[CountryConfig]) -> tuple[Claim, ...]:
        """Hold the jurisdiction for the whole event."""
        return (Claim("jurisdiction"),)

    def validate(self, event: ResolvedEvent[CountryConfig], scenario: ScenarioView) -> None:
        """Check the jurisdiction key and that country events cover the horizon."""
        key = event.config.jurisdiction
        if key not in JURISDICTIONS:
            known = ", ".join(JURISDICTIONS)
            raise scenario.error(
                event.id, "config.jurisdiction", f"unknown jurisdiction '{key}'; use {known}."
            )
        countries = sorted(
            (e for e in scenario.events if e.type == self.type), key=lambda e: e.timing.start
        )
        covered = 0
        for country in countries:
            if covered >= scenario.horizon:
                return
            if country.timing.start > covered:
                raise scenario.error(
                    country.id, "timing.start", f"no country event covers month {covered}."
                )
            if country.timing.end is None:
                return
            covered = max(covered, country.timing.end)
        if covered < scenario.horizon:
            raise scenario.error(
                countries[-1].id, "timing.end", f"no country event covers month {covered}."
            )

    def bind(self, event: ResolvedEvent[CountryConfig], run: RunContext) -> CountryInstance:
        """Create the country rules and activate them if the event starts at month 0."""
        state: RunState = run.state
        jurisdiction = load_jurisdiction(event.config.jurisdiction)
        if event.timing.start == 0:
            state.jurisdiction = jurisdiction
        return CountryInstance(state, jurisdiction)
