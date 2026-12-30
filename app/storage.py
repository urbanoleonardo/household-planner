"""Saved sets kept outside the repository, and YAML and CSV exports."""

from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from app.adapter import ScenarioResult, load_inputs
from app.outputs import BASIS_HEADINGS, Basis, group_heading
from household_planner.config import ConfigError, ConfigSet
from household_planner.config_io import (
    REPOSITORY_ROOT,
    event_household_to_mapping,
    market_priors_to_mapping,
    write_config_set,
)
from household_planner.config_migration import convert_config_set, is_earlier_folder

STORE_VARIABLE = "HOUSEHOLD_PLANNER_SAVED_SETS"
"""The environment variable that moves the folder of saved sets."""
DEFAULT_STORE = Path("~/.household-planner/saved-sets")
SETTINGS_FILE = "display.json"
MAX_NAME_LENGTH = 80

STORAGE_ERRORS = (ConfigError, yaml.YAMLError, OSError, ValueError, TypeError)
"""Errors that reading or writing a saved set can raise."""


@dataclass(frozen=True)
class SavedSet:
    """A saved set's entry in the store.

    Attributes:
        name: The name the user gave the set.
        folder: The folder holding its files.
        saved_at: When the set was last saved.
    """

    name: str
    folder: Path
    saved_at: datetime


def default_store() -> Path:
    """Return the folder for saved sets."""
    return Path(os.environ.get(STORE_VARIABLE) or DEFAULT_STORE).expanduser()


def clean_name(name: str) -> str:
    """Return a trimmed set name.

    Raises:
        ValueError: If the name is empty or too long.
    """
    cleaned = " ".join(name.split())
    if not cleaned:
        raise ValueError("Enter a name for this set.")
    if len(cleaned) > MAX_NAME_LENGTH:
        raise ValueError(f"Use a name of at most {MAX_NAME_LENGTH} characters.")
    return cleaned


def _folder_name(name: str) -> str:
    """Return a safe folder name for a set name."""
    slug = re.sub(r"[^\w-]+", "-", name.casefold()).strip("-_") or "set"
    return f"set-{slug}"


def _read_settings(folder: Path) -> dict[str, Any]:
    """Read the name and display settings saved beside a set's YAML files."""
    raw = json.loads((folder / SETTINGS_FILE).read_text(encoding="utf-8"))
    if (
        not isinstance(raw, dict)
        or not isinstance(raw.get("name"), str)
        or not isinstance(raw.get("display_settings"), dict)
    ):
        raise ConfigError(f"{folder / SETTINGS_FILE}: expected a name and display settings.")
    return raw


class Store:
    """A folder of saved sets outside the repository."""

    def __init__(self, folder: str | Path | None = None) -> None:
        self.folder = default_store() if folder is None else Path(folder).expanduser()

    def _check_folder(self) -> None:
        if self.folder.resolve().is_relative_to(REPOSITORY_ROOT):
            raise ConfigError(
                f"{self.folder}: saved sets cannot be kept inside the repository. "
                f"Set {STORE_VARIABLE} to a folder outside it."
            )

    def sets(self) -> tuple[SavedSet, ...]:
        """Return the saved sets, newest first."""
        self._check_folder()
        if not self.folder.exists():
            return ()
        found = []
        for folder in self.folder.iterdir():
            settings = folder / SETTINGS_FILE
            if folder.name.startswith("set-") and settings.is_file():
                saved_at = datetime.fromtimestamp(settings.stat().st_mtime)
                found.append(SavedSet(_read_settings(folder)["name"], folder, saved_at))
        return tuple(sorted(found, key=lambda entry: entry.saved_at, reverse=True))

    def find(self, name: str) -> SavedSet | None:
        """Return the saved set with this name, ignoring case."""
        wanted = clean_name(name).casefold()
        return next((entry for entry in self.sets() if entry.name.casefold() == wanted), None)

    def _entry(self, name: str) -> SavedSet:
        entry = self.find(name)
        if entry is None:
            raise ValueError(f"There is no saved set named {name}.")
        return entry

    def _new_folder(self, name: str) -> Path:
        base = _folder_name(name)
        folder, count = self.folder / base, 1
        while folder.exists():
            count += 1
            folder = self.folder / f"{base}-{count}"
        return folder

    def save(
        self,
        name: str,
        config: ConfigSet,
        display_settings: Mapping[str, Any],
        *,
        overwrite: bool = False,
    ) -> SavedSet:
        """Save inputs, scenarios, and display settings under a name.

        Raises:
            ValueError: If the name is invalid, or is taken and `overwrite` is false.
            ConfigError: If the store is inside the repository or the inputs cannot be reloaded.
        """
        name = clean_name(name)
        existing = self.find(name)
        if existing is not None and not overwrite:
            raise ValueError(f"A saved set named {existing.name} already exists.")
        settings = json.dumps(
            {"name": name, "display_settings": dict(display_settings)},
            indent=2,
            ensure_ascii=False,
        )
        target = existing.folder if existing is not None else self._new_folder(name)
        self.folder.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".saving-", dir=self.folder))
        try:
            write_config_set(config, staging)
            load_inputs(staging)
            (staging / SETTINGS_FILE).write_text(settings, encoding="utf-8")
            if existing is None:
                staging.rename(target)
            else:
                for path in staging.iterdir():
                    path.replace(target / path.name)
        finally:
            if staging.exists():
                shutil.rmtree(staging)
        return self._entry(name)

    def load(self, name: str) -> tuple[ConfigSet, dict[str, Any]]:
        """Return a saved set's inputs and display settings.

        A set saved in the earlier format is converted in memory. Its files change only when
        the set is saved again.
        """
        folder = self._entry(name).folder
        settings = _read_settings(folder)["display_settings"]
        if is_earlier_folder(folder):
            try:
                return convert_config_set(folder), settings
            except ConfigError as error:
                raise ConfigError(f"{folder}: cannot convert this saved set: {error}") from error
        return load_inputs(folder), settings

    def delete(self, name: str) -> None:
        """Delete a saved set."""
        shutil.rmtree(self._entry(name).folder)


def _yaml(content: dict[str, Any]) -> str:
    return yaml.safe_dump(content, sort_keys=False, allow_unicode=True)


def household_yaml(config: ConfigSet) -> str:
    """Return the household inputs and scenarios as the text of `household.yaml`."""
    return _yaml(event_household_to_mapping(config.household))


def market_yaml(config: ConfigSet) -> str:
    """Return the market assumptions as the text of `market.yaml`."""
    return _yaml(market_priors_to_mapping(config.market))


def results_csv(results: Iterable[ScenarioResult]) -> str:
    """Return results as CSV with one row per scenario and output."""
    runs = tuple(results)
    shown = {
        output.key
        for run in runs
        for output in run.outputs
        if (
            not output.key.startswith(("home_budget_", "home_price_"))
            or output.value is not None
            or output.after_end
        )
    }
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(
        [
            "scenario",
            "start_month",
            "end_month",
            "output",
            "group",
            "label",
            "basis",
            "value",
            "unit",
            "share_of_wealth_pct",
        ]
    )
    for run in runs:
        start, end = str(run.period.start), str(run.period.end)
        for output in run.outputs:
            if output.key not in shown:
                continue
            unit = "%" if output.basis is Basis.PERCENTAGE else "GBP"
            value = "" if output.value is None else output.value
            heading, note = group_heading(output)
            group = f"{heading} ({note})"
            basis = BASIS_HEADINGS[output.basis]
            share = "" if output.share_of_wealth is None else f"{output.share_of_wealth:.2f}"
            writer.writerow(
                [
                    run.name,
                    start,
                    end,
                    output.key,
                    group,
                    output.label,
                    basis,
                    value,
                    unit,
                    share,
                ]
            )
    return out.getvalue()
