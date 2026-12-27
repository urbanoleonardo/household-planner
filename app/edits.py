"""Tracking and resetting edits to config objects."""

from __future__ import annotations

from dataclasses import fields, is_dataclass, replace
from typing import Any

from household_planner.config import EventScenario
from household_planner.events.base import TimingReference

Path = tuple[str | int, ...]
"""The field names and tuple indexes leading to a value."""


def value_at(root: Any, path: Path) -> Any:
    """Return the value at a path."""
    for key in path:
        root = root[key] if isinstance(key, int) else getattr(root, key)
    return root


def replace_at(root: Any, path: Path, value: Any) -> Any:
    """Return a copy of `root` with the value at a path replaced."""
    if not path:
        return value
    key, rest = path[0], path[1:]
    if isinstance(key, int):
        items = list(root)
        items[key] = replace_at(items[key], rest, value)
        return tuple(items)
    return replace(root, **{key: replace_at(getattr(root, key), rest, value)})


def edited_paths(baseline: Any, current: Any, path: Path = ()) -> frozenset[Path]:
    """Return the paths of the values that differ from the baseline."""
    if baseline == current:
        return frozenset()
    if is_dataclass(baseline) and type(baseline) is type(current):
        if isinstance(baseline, TimingReference):
            return frozenset({path})
        names: tuple[str | int, ...] = tuple(f.name for f in fields(baseline))
    elif isinstance(baseline, tuple) and isinstance(current, tuple):
        if len(baseline) != len(current):
            return frozenset({path})
        names = tuple(range(len(baseline)))
    else:
        return frozenset({path})
    found: set[Path] = set()
    for name in names:
        found |= edited_paths(
            value_at(baseline, (name,)), value_at(current, (name,)), (*path, name)
        )
    return frozenset(found)


def reset_at(baseline: Any, current: Any, path: Path) -> Any:
    """Return a copy of `current` with one value restored from the baseline."""
    return replace_at(current, path, value_at(baseline, path))


def unique_name(scenarios: tuple[EventScenario, ...], wanted: str) -> str:
    """Return `wanted`, numbered if a scenario already has that name."""
    taken = {scenario.name.casefold() for scenario in scenarios}
    name, number = wanted, 2
    while name.casefold() in taken:
        name, number = f"{wanted} {number}", number + 1
    return name


def _find(scenarios: tuple[EventScenario, ...], name: str) -> int:
    for index, scenario in enumerate(scenarios):
        if scenario.name == name:
            return index
    raise ValueError(f"No scenario is named '{name}'.")


def add_scenario(
    scenarios: tuple[EventScenario, ...], source: str | None = None
) -> tuple[tuple[EventScenario, ...], str]:
    """Add a blank scenario or a copy of `source`, and return the scenarios and the new name."""
    if source is None:
        name = unique_name(scenarios, "New scenario")
        return (*scenarios, EventScenario(name, (), (), ())), name
    index = _find(scenarios, source)
    name = unique_name(scenarios, f"{source} copy")
    copy = replace(scenarios[index], name=name)
    return (*scenarios[: index + 1], copy, *scenarios[index + 1 :]), name


def rename_scenario(
    scenarios: tuple[EventScenario, ...], old: str, new: str
) -> tuple[EventScenario, ...]:
    """Rename a scenario.

    Raises:
        ValueError: If the new name is empty or another scenario has it.
    """
    new = new.strip()
    index = _find(scenarios, old)
    if not new:
        raise ValueError("Enter a scenario name.")
    if any(s.name.casefold() == new.casefold() for i, s in enumerate(scenarios) if i != index):
        raise ValueError(f"Another scenario is already named '{new}'.")
    return (*scenarios[:index], replace(scenarios[index], name=new), *scenarios[index + 1 :])


def delete_scenario(scenarios: tuple[EventScenario, ...], name: str) -> tuple[EventScenario, ...]:
    """Delete a scenario.

    Raises:
        ValueError: If it is the only scenario.
    """
    index = _find(scenarios, name)
    if len(scenarios) == 1:
        raise ValueError("At least one scenario must remain.")
    return (*scenarios[:index], *scenarios[index + 1 :])
