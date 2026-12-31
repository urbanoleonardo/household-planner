"""Conversion of config inputs to plain mappings and their export to YAML."""

from __future__ import annotations

from dataclasses import fields, is_dataclass
from pathlib import Path
from typing import Any

import yaml

from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    ConfigSet,
    CurrentJob,
    EventHousehold,
    MarketPriors,
    event_household_from_mapping,
    is_optional,
    market_priors_from_mapping,
)

__all__ = [
    "event_household_from_mapping",
    "event_household_to_mapping",
    "market_priors_from_mapping",
    "market_priors_to_mapping",
    "write_config_set",
]

REPOSITORY_ROOT = DEFAULT_CONFIG_FOLDER.parent


def _to_plain(value: Any) -> Any:
    """Convert a config value to the plain form that YAML loading produces."""
    if isinstance(value, CurrentJob):
        raw = _to_plain(value.config)
        if value.end is not None:
            raw["end"] = _to_plain(value.end)
        return raw
    if isinstance(value, dict):
        return {key: _to_plain(item) for key, item in value.items()}
    if is_dataclass(value) and not isinstance(value, type):
        return {
            f.name: _to_plain(getattr(value, f.name))
            for f in fields(value)
            if not (is_optional(f) and getattr(value, f.name) == f.default)
        }
    if isinstance(value, tuple | list):
        return [_to_plain(item) for item in value]
    if value is None or isinstance(value, str | int | float | bool):
        return value
    raise TypeError(f"Cannot export config value of type {type(value).__name__}.")


def value_to_plain(value: Any) -> Any:
    """Convert one config value to the plain form that YAML loading produces."""
    return _to_plain(value)


def _write_amount_basis(events: object) -> None:
    """Write each covered event's amount basis, including the default."""
    if not isinstance(events, list):
        return
    for event in events:
        if not isinstance(event, dict):
            continue
        config = event.get("config")
        if not isinstance(config, dict):
            continue
        if event.get("type") == "new_home":
            config.setdefault("amount_basis", "today")
        elif event.get("type") == "job" or (
            event.get("type") == "spending_change" and config.get("action") in ("add", "change")
        ):
            config.setdefault("amount_basis", "start_month")


def event_household_to_mapping(household: EventHousehold) -> dict[str, Any]:
    """Convert household inputs to a plain mapping with the layout of a household file.

    A current-month start stays `current`, and the simulation length is always written.
    Each New job, New home, and Spending change that adds or changes an item writes its
    `amount_basis`.
    """
    raw: dict[str, Any] = {}
    for f in fields(household):
        value = _to_plain(getattr(household, f.name))
        if f.name == "household":
            raw.update(value)
        else:
            raw[f.name] = value
    _write_amount_basis(raw.get("shared_events"))
    for scenario in raw.get("scenarios", []):
        if isinstance(scenario, dict):
            _write_amount_basis(scenario.get("events"))
    return raw


def market_priors_to_mapping(market: MarketPriors) -> dict[str, Any]:
    """Convert market assumptions to a plain mapping with the layout of a market file."""
    return _to_plain(market)


def _check_outside_repository(path: Path) -> None:
    """Raise if a path lies inside the repository."""
    if path.resolve().is_relative_to(REPOSITORY_ROOT):
        raise ConfigError(
            f"{path}: configs cannot be written inside the repository {REPOSITORY_ROOT}. "
            "Choose a folder outside it."
        )


def write_config_set(
    config: ConfigSet, folder: str | Path, *, overwrite: bool = True
) -> tuple[Path, Path]:
    """Write a config set as `household.yaml` and `market.yaml` in a folder.

    The folder is created if needed. Existing files with those names are replaced unless
    `overwrite` is false.

    Args:
        config: The household and market inputs to write.
        folder: A folder outside the repository.
        overwrite: Whether existing `household.yaml` or `market.yaml` files may be replaced.

    Returns:
        The paths of the household and market files.

    Raises:
        ConfigError: If the folder or one of its files is inside the repository, the folder
            holds an `example_` file that would clash with the written one, or `overwrite` is
            false and an output file already exists.
    """
    folder = Path(folder).expanduser()
    _check_outside_repository(folder)
    contents = {
        "household": event_household_to_mapping(config.household),
        "market": market_priors_to_mapping(config.market),
    }
    texts: dict[Path, str] = {}
    for kind, content in contents.items():
        path = folder / f"{kind}.yaml"
        _check_outside_repository(path)
        if (folder / f"example_{kind}.yaml").exists():
            raise ConfigError(f"{folder}: remove example_{kind}.yaml before writing {kind}.yaml.")
        if not overwrite and path.exists():
            raise ConfigError(f"{path}: already exists.")
        texts[path] = yaml.safe_dump(content, sort_keys=False, allow_unicode=True)

    folder.mkdir(parents=True, exist_ok=True)
    for path, text in texts.items():
        path.write_text(text, encoding="utf-8")
    household_path, market_path = texts
    return household_path, market_path
