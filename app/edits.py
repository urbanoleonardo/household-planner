"""Tracking and resetting edits to config objects."""

from __future__ import annotations

from dataclasses import fields, is_dataclass, replace
from typing import Any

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
