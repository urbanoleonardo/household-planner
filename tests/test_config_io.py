"""Tests for config export and conversion to plain mappings."""

import copy
import dataclasses
from pathlib import Path
from typing import Any

import pytest
import yaml

from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    ConfigSet,
    EventSchema,
    load_config_set,
    load_event_household,
    load_market_priors,
)
from household_planner.config_io import (
    REPOSITORY_ROOT,
    event_household_from_mapping,
    event_household_to_mapping,
    market_priors_from_mapping,
    market_priors_to_mapping,
    write_config_set,
)
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, Timing
from tests.example_fixture import EARLIER_EXAMPLE

SCHEMA = EventSchema(EventConfig, Timing, REGISTRY.config_types())
CONFIG = load_config_set(SCHEMA)


def _write(path: Path, content: Any) -> Path:
    """Write content to a YAML file and return its path."""
    path.write_text(yaml.safe_dump(content), encoding="utf-8")
    return path


def _job_configs(mapping: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the config of each New job in a household mapping."""
    events = list(mapping.get("shared_events", []))
    for scenario in mapping.get("scenarios", []):
        events.extend(scenario.get("events", []))
    return [event["config"] for event in events if event.get("type") == "job"]


def _assert_job_bases(mapping: dict[str, Any]) -> None:
    """Check that export writes each New job's default amount basis."""
    for config in _job_configs(mapping):
        assert config["amount_basis"] == "start_month"


def _without_job_bases(mapping: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of a household mapping without New job amount bases."""
    copied = copy.deepcopy(mapping)
    for config in _job_configs(copied):
        config.pop("amount_basis", None)
    return copied


def test_written_config_set_reloads_unchanged(tmp_path: Path) -> None:
    """Check that a config set written outside the repository reloads unchanged."""
    folder = tmp_path / "saved"

    paths = write_config_set(CONFIG, folder)

    assert paths == (folder / "household.yaml", folder / "market.yaml")
    assert load_config_set(SCHEMA, folder) == CONFIG


def test_overrides_and_unicode_round_trip(tmp_path: Path) -> None:
    """Check that overrides and non-ASCII names survive export."""
    raw = event_household_to_mapping(CONFIG.household)
    raw["members"][0]["name"] = "Zoë"
    raw["scenarios"][0]["overrides"] = [{"key": "members.partner.pension_gbp", "value": 15000}]
    config = ConfigSet(event_household_from_mapping(raw, SCHEMA), CONFIG.market)

    write_config_set(config, str(tmp_path))

    assert load_config_set(SCHEMA, tmp_path) == config


@pytest.mark.parametrize(
    "folder",
    [REPOSITORY_ROOT, DEFAULT_CONFIG_FOLDER, REPOSITORY_ROOT / "exports", "configs"],
)
def test_writing_inside_repository_is_refused(
    folder: Path | str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that a folder inside the repository is refused before anything is written."""
    monkeypatch.chdir(REPOSITORY_ROOT)

    with pytest.raises(ConfigError, match="cannot be written inside the repository"):
        write_config_set(CONFIG, folder)

    assert not (REPOSITORY_ROOT / "exports").exists()
    assert not (REPOSITORY_ROOT / "household.yaml").exists()
    assert not (DEFAULT_CONFIG_FOLDER / "household.yaml").exists()


def test_symlinks_into_repository_are_refused(tmp_path: Path) -> None:
    """Check that links into the repository are refused."""
    link = tmp_path / "link"
    link.symlink_to(DEFAULT_CONFIG_FOLDER, target_is_directory=True)
    with pytest.raises(ConfigError, match="inside the repository"):
        write_config_set(CONFIG, link)

    (tmp_path / "market.yaml").symlink_to(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
    with pytest.raises(ConfigError, match="inside the repository"):
        write_config_set(CONFIG, tmp_path)
    assert not (tmp_path / "household.yaml").exists()


def test_clashing_example_file_is_refused(tmp_path: Path) -> None:
    """Check that export refuses a folder whose example file would block reloading."""
    (tmp_path / "example_market.yaml").write_text("", encoding="utf-8")

    with pytest.raises(ConfigError, match="remove example_market.yaml"):
        write_config_set(CONFIG, tmp_path)
    assert not (tmp_path / "household.yaml").exists()


def test_mappings_match_the_files_and_round_trip() -> None:
    """Check that mappings have the file layout and convert back unchanged."""
    household = event_household_to_mapping(CONFIG.household)
    market = market_priors_to_mapping(CONFIG.market)

    for name, mapping in (("household", household), ("market", market)):
        path = (
            EARLIER_EXAMPLE
            if name == "household"
            else DEFAULT_CONFIG_FOLDER / "example_market.yaml"
        )
        text = path.read_text(encoding="utf-8")
        expected = yaml.safe_load(text)
        if name == "household":
            _assert_job_bases(mapping)
            mapping = _without_job_bases(mapping)
        assert mapping == expected
    assert event_household_from_mapping(household, SCHEMA) == CONFIG.household
    assert market_priors_from_mapping(market) == CONFIG.market


def test_enabled_estate_charge_round_trips(tmp_path: Path) -> None:
    """Check that turning the estate charge on is written and reloaded."""
    household = dataclasses.replace(
        CONFIG.household,
        household=dataclasses.replace(
            CONFIG.household.household,
            estate_charge=dataclasses.replace(
                CONFIG.household.household.estate_charge, enabled=True
            ),
        ),
    )
    mapping = event_household_to_mapping(household)

    assert mapping["estate_charge"]["enabled"] is True
    loaded = event_household_from_mapping(mapping, SCHEMA)
    assert loaded.household.estate_charge.enabled is True


def test_mapping_conversion_does_not_change_its_input() -> None:
    """Check that reading a mapping leaves it as it was."""
    raw = event_household_to_mapping(CONFIG.household)
    before = copy.deepcopy(raw)

    event_household_from_mapping(raw, SCHEMA)

    assert raw == before


@pytest.mark.parametrize(
    "change",
    [
        lambda raw: raw.pop("members"),
        lambda raw: raw["mortgage"].update(initial_rate="high"),
        lambda raw: raw["scenarios"][0]["events"][0]["config"].pop("member"),
        lambda raw: raw["scenarios"][0].update(overrides=None),
    ],
)
def test_household_mapping_errors_match_file_loading(tmp_path: Path, change: Any) -> None:
    """Check that household mappings raise the same located errors as files."""
    raw = event_household_to_mapping(CONFIG.household)
    change(raw)
    path = _write(tmp_path / "household.yaml", raw)

    with pytest.raises(ConfigError) as from_file:
        load_event_household(path, SCHEMA)
    with pytest.raises(ConfigError) as from_mapping:
        event_household_from_mapping(raw, SCHEMA, str(path))

    assert str(from_mapping.value) == str(from_file.value)
    assert vars(from_mapping.value) == vars(from_file.value)
    assert from_mapping.value.key is not None


@pytest.mark.parametrize(
    "change",
    [
        lambda raw: raw.pop("usd_to_gbp"),
        lambda raw: raw.update(mortgage_rate_bounds=[0.1]),
        lambda raw: raw.update(usd_to_gbp=-1.0),
    ],
)
def test_market_mapping_errors_match_file_loading(tmp_path: Path, change: Any) -> None:
    """Check that market mappings raise the same errors as files."""
    raw = market_priors_to_mapping(CONFIG.market)
    change(raw)
    path = _write(tmp_path / "market.yaml", raw)

    with pytest.raises(ConfigError) as from_file:
        load_market_priors(path)
    with pytest.raises(ConfigError) as from_mapping:
        market_priors_from_mapping(raw, str(path))

    assert str(from_mapping.value) == str(from_file.value)
    assert vars(from_mapping.value) == vars(from_file.value)


def test_non_mappings_are_rejected() -> None:
    """Check that inputs that are not mappings are rejected."""
    with pytest.raises(ConfigError, match="household: expected a mapping"):
        event_household_from_mapping([], SCHEMA)
    with pytest.raises(ConfigError, match="market: expected a mapping"):
        market_priors_from_mapping([])


@dataclasses.dataclass(frozen=True)
class _Extra:
    """A nested section added to an event config."""

    amounts: tuple[float, ...]
    end: int | None


@dataclasses.dataclass(frozen=True)
class _Extended:
    """An invented event config with new fields."""

    extra: _Extra
    extras: tuple[_Extra, ...]


def test_new_fields_are_exported_without_changes(tmp_path: Path) -> None:
    """Check that fields added to a config dataclass are exported and reloaded."""
    schema = dataclasses.replace(SCHEMA, configs=dict(SCHEMA.configs) | {"extended": _Extended})
    raw = event_household_to_mapping(CONFIG.household)
    extra = {"amounts": [1.5, 2.0], "end": None}
    raw["shared_events"].append(
        {
            "id": "extended",
            "type": "extended",
            "name": "Extended",
            "timing": {"start": 0, "end": None},
            "config": {"extra": extra, "extras": [extra]},
        }
    )
    config = ConfigSet(event_household_from_mapping(raw, schema), CONFIG.market)

    write_config_set(config, tmp_path)

    assert event_household_to_mapping(config.household) == raw
    assert load_config_set(schema, tmp_path) == config


def test_unsupported_values_raise() -> None:
    """Check that a value with no plain form raises a clear error."""
    household = dataclasses.replace(CONFIG.household, start_month={1})

    with pytest.raises(TypeError, match="Cannot export config value of type set"):
        event_household_to_mapping(household)
