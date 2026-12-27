"""Temporary adapter from the current household config to life events."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from household_planner.config import HouseholdConfig, ScenarioConfig
from household_planner.events import PrimitiveRegistry
from household_planner.events.base import EventConfig, Timing
from household_planner.events.country import CountryConfig
from household_planner.events.spending_goal import SpendingGoalConfig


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
        EventConfig(
            f"goal_{i}",
            "spending_goal",
            pot.name,
            Timing(0, pot.active_until_month),
            SpendingGoalConfig("outflow", pot.monthly_gbp, 0.0),
        )
        for i, pot in enumerate(household.goal_pots)
        if pot.active_until_month > 0
    )
    savings = household.savings_pot
    return (
        EventConfig("country", "country", "United Kingdom", Timing(0, None), CountryConfig("uk")),
        _event("partner_job", "job", jobs.partner.name, jobs.partner),
        _event("child_1", "child", "Child", household.child, start=household.child.birth_month),
        *goals,
        EventConfig(
            "savings_pot",
            "spending_goal",
            "Savings pot",
            Timing(0, None),
            SpendingGoalConfig("reserve", savings.max_monthly_gbp, savings.target_gbp),
        ),
        _event("home", "housing", "Home", (household.housing, scenario)),
        _event("primary_job", "job", offer.name, (offer, scenario)),
    )


def built_events(
    events: tuple[EventConfig, ...], registry: PrimitiveRegistry
) -> tuple[EventConfig, ...]:
    """Return the events whose primitive is registered."""
    return tuple(event for event in events if event.type in registry)
