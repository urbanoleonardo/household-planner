"""Reusable life-event primitives and their registry."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from household_planner.events.base import Primitive
from household_planner.events.child import ChildPrimitive
from household_planner.events.country import CountryPrimitive
from household_planner.events.housing import HousingPrimitive
from household_planner.events.job import JobPrimitive
from household_planner.events.spending_goal import SpendingGoalPrimitive


class PrimitiveRegistry:
    """Maps event type names to their primitives."""

    def __init__(self, primitives: Iterable[Primitive[Any]] = ()) -> None:
        self._primitives: dict[str, Primitive[Any]] = {}
        for primitive in primitives:
            self.register(primitive)

    def register(self, primitive: Primitive[Any]) -> None:
        """Add a primitive under its type name.

        Raises:
            ValueError: If the type name is already registered.
        """
        if primitive.type in self._primitives:
            raise ValueError(f"Event type '{primitive.type}' is already registered.")
        self._primitives[primitive.type] = primitive

    def get(self, type_name: str) -> Primitive[Any]:
        """Return the primitive registered under a type name.

        Raises:
            KeyError: If no primitive has that type name.
        """
        try:
            return self._primitives[type_name]
        except KeyError:
            raise KeyError(f"Unknown event type '{type_name}'.") from None

    def __contains__(self, type_name: object) -> bool:
        return type_name in self._primitives

    def config_types(self) -> dict[str, type[Any]]:
        """Return the config dataclass of each registered event type."""
        return {name: primitive.config_type for name, primitive in self._primitives.items()}


REGISTRY = PrimitiveRegistry(
    [
        ChildPrimitive(),
        CountryPrimitive(),
        HousingPrimitive(),
        JobPrimitive(),
        SpendingGoalPrimitive(),
    ]
)
"""The primitives available to scenarios."""
