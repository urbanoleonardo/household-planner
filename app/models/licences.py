"""Licence attributions of the data sources behind saved fits."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import Path

import yaml

from app.fits import FITS_FOLDER
from app.models.inflation import EXAMPLE_FOLDER
from household_planner.config_io import REPOSITORY_ROOT
from household_planner.fits import DataSource

DATA = REPOSITORY_ROOT / "data"
UNKNOWN = "No licence is recorded for this source."
SYNTHETIC = "Synthetic example data."


@dataclass(frozen=True)
class Licence:
    """The attribution a data source's licence asks for."""

    attribution: str
    url: str = ""


def _licence(entry: dict) -> Licence | None:
    licence = entry.get("licence")
    if isinstance(licence, str):
        return Licence(licence, entry.get("licence_url", ""))
    if not isinstance(licence, dict):
        return None
    parts = (licence.get("copyright"), licence.get("attribution") or licence.get("name"))
    attribution = " ".join(part for part in parts if part)
    return Licence(attribution, licence.get("url", "")) if attribution else None


def read_licences(folder: Path) -> dict[str, Licence]:
    """Read the licences described in the `metadata.yaml` files of a folder.

    Each licence is keyed by its source's name and, where recorded, its version.
    """
    found: dict[str, Licence] = {}
    for path in sorted(folder.rglob("metadata.yaml")):
        meta = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for section in ("series", "datasets", "local"):
            for key, entry in (meta.get(section) or {}).items():
                licence = _licence(entry)
                source = entry.get("source")
                if licence is None or not source:
                    continue
                if isinstance(source, dict):
                    publisher = source.get("publisher")
                    if not publisher:
                        continue
                    source = f"{publisher} {source.get('series_id', key)}"
                found[source] = licence
                if entry.get("version"):
                    found[str(entry["version"])] = licence
    return found


@cache
def _stored() -> dict[str, Licence]:
    return read_licences(DATA)


def licence_of(source: DataSource) -> Licence:
    """Return the licence attribution of a data source."""
    if source.version == "synthetic-1" and source.source in _examples():
        return Licence(SYNTHETIC)
    stored = _stored()
    return stored.get(source.source) or stored.get(source.version) or Licence(UNKNOWN)


@cache
def _examples() -> frozenset[str]:
    folder = EXAMPLE_FOLDER / FITS_FOLDER
    return frozenset(
        source
        for path in folder.glob("*history.yaml")
        for source in yaml.safe_load(path.read_text(encoding="utf-8"))
    )
