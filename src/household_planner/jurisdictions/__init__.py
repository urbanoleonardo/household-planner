"""Pluggable country tax and pension jurisdiction modules."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import MappingProxyType

from household_planner.jurisdictions.base import Jurisdiction
from household_planner.jurisdictions.uk import UKJurisdiction

JURISDICTIONS: Mapping[str, Callable[[], Jurisdiction]] = MappingProxyType({"uk": UKJurisdiction})
"""Available country rules by jurisdiction key."""

COUNTRY_NAMES: Mapping[str, str] = MappingProxyType({"uk": "United Kingdom"})
"""Display name of each registered country by jurisdiction key."""


def load_jurisdiction(key: str) -> Jurisdiction:
    """Create the country rules registered under `key`.

    Raises:
        KeyError: If no jurisdiction has that key.
    """
    if key not in JURISDICTIONS:
        raise KeyError(f"Unknown jurisdiction '{key}'.")
    return JURISDICTIONS[key]()
