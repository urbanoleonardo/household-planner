"""Temporary adapter from the current household config to life events."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from household_planner.config import HouseholdConfig, ScenarioConfig
from household_planner.events import PrimitiveRegistry
from household_planner.events.base import EventConfig, Timing


@dataclass(frozen=True)
class LegacyConfig:
    """Inputs of an event whose primitive has not been built yet."""

    source: Any


def _event(
    event_id: str, type_name: str, name: str, source: Any, start: int = 0, end: int | None = None
) -> EventConfig[Any]:
    """Build a placeholder event for a legacy config section."""
    return EventConfig(event_id, type_name, name, Timing(start, end), LegacyConfig(source))


def legacy_events(household: HouseholdConfig, scenario: ScenarioConfig) -> tuple[EventConfig, ...]:
    """Translate one scenario of the current household config into events.

    Events whose primitive is not built yet carry a `LegacyConfig`, and their behavior stays
    in the core loop.
    """
    jobs = household.jobs
    offer = {"offer_a": jobs.offer_a, "offer_b": jobs.offer_b}[scenario.offer_key]
    goals = tuple(
        _event(f"goal_{i}", "spending_goal", pot.name, pot, end=pot.active_until_month)
        for i, pot in enumerate(household.goal_pots)
    )
    return (
        _event("country", "country", "United Kingdom", "uk"),
        _event("partner_job", "job", jobs.partner.name, jobs.partner),
        _event("child_1", "child", "Child", household.child, start=household.child.birth_month),
        *goals,
        _event("savings_pot", "spending_goal", "Savings pot", household.savings_pot),
        _event("home", "housing", "Home", (household.housing, scenario)),
        _event("primary_job", "job", offer.name, (offer, scenario)),
    )


def built_events(
    events: tuple[EventConfig, ...], registry: PrimitiveRegistry
) -> tuple[EventConfig, ...]:
    """Return the events whose primitive is registered."""
    return tuple(event for event in events if event.type in registry)
