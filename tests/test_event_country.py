"""Tests for the household's country."""

from dataclasses import replace
from typing import Any

import numpy as np
import pytest
import yaml

from household_planner import config as config_module
from household_planner import jurisdictions
from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    EventHousehold,
    EventSchema,
    Override,
    event_household_from_mapping,
    load_market_priors,
)
from household_planner.config_io import event_household_to_mapping
from household_planner.engine import run_simulation
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, Timing
from household_planner.events.scenario import resolve_scenarios
from household_planner.jurisdictions import COUNTRY_NAMES, JURISDICTIONS, load_jurisdiction
from household_planner.jurisdictions.uk import UKJurisdiction
from tests.example_fixture import EARLIER_EXAMPLE

SCHEMA = EventSchema(EventConfig, Timing, REGISTRY.config_types())
MARKET = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
RUN = {"n_paths": 5, "months": 12}


class _HalfPay(UKJurisdiction):
    """Invented country rules that halve take-home pay."""

    def net_pay(self, *args: Any, **kwargs: Any) -> tuple[np.ndarray, np.ndarray]:
        net, pension = super().net_pay(*args, **kwargs)
        return net / 2, pension


@pytest.fixture
def second_country(monkeypatch: pytest.MonkeyPatch) -> str:
    """Register an invented second country for one test."""
    monkeypatch.setattr(jurisdictions, "JURISDICTIONS", dict(JURISDICTIONS) | {"zz": _HalfPay})
    monkeypatch.setattr(config_module, "COUNTRIES", (*config_module.COUNTRIES, "zz"))
    return "zz"


def _raw() -> dict[str, Any]:
    """Return the example household file as a plain mapping."""
    return yaml.safe_load((EARLIER_EXAMPLE).read_text("utf-8"))


def _with_override(config: EventHousehold, override: Override) -> EventHousehold:
    """Return the config with one override on its first scenario."""
    first, *rest = config.scenarios
    return replace(config, scenarios=(replace(first, overrides=(override,)), *rest))


def test_only_uk_is_registered() -> None:
    """Check that the jurisdiction registry holds only the UK."""
    assert list(JURISDICTIONS) == ["uk"]
    assert isinstance(load_jurisdiction("uk"), UKJurisdiction)
    with pytest.raises(KeyError, match="Unknown jurisdiction"):
        load_jurisdiction("fr")


def test_every_country_has_a_display_name() -> None:
    """Check that each registered country has a name to show."""
    assert set(COUNTRY_NAMES) == set(JURISDICTIONS) == set(config_module.COUNTRIES)
    assert COUNTRY_NAMES["uk"] == "United Kingdom"


def test_starting_household_names_its_country() -> None:
    """Check that the household holds the country and no country event remains."""
    config = event_household_from_mapping(_raw(), SCHEMA)

    assert config.household.country == "uk"
    assert "country" not in REGISTRY
    assert all(event.type != "country" for event in config.shared_events)


def test_unknown_country_is_rejected() -> None:
    """Check that an unknown country names its key."""
    with pytest.raises(ConfigError, match="unknown country 'fr'") as caught:
        event_household_from_mapping(_raw() | {"country": "fr"}, SCHEMA)
    assert (caught.value.scenario, caught.value.key) == (None, "country")


def test_scenario_can_override_the_country(second_country: str) -> None:
    """Check that an override changes one scenario's country and its results."""
    config = _with_override(
        event_household_from_mapping(_raw(), SCHEMA), Override("country", second_country)
    )
    reloaded = event_household_from_mapping(event_household_to_mapping(config), SCHEMA)
    changed, other, *_ = resolve_scenarios(reloaded)

    assert reloaded == config
    assert (changed.household.country, other.household.country) == (second_country, "uk")
    expected = run_simulation(changed, MARKET, jurisdiction=_HalfPay(), **RUN)
    assert run_simulation(changed, MARKET, **RUN) == expected
    assert run_simulation(changed, MARKET, jurisdiction=UKJurisdiction(), **RUN) != expected


@pytest.mark.parametrize(
    ("override", "key"),
    [
        (Override("country", "fr"), "country"),
        (Override("country", 3), "overrides[0].value"),
        (Override("country.code", "uk"), "overrides[0].key"),
    ],
)
def test_invalid_country_overrides_are_rejected(override: Override, key: str) -> None:
    """Check that a bad country override names its scenario and key."""
    config = _with_override(event_household_from_mapping(_raw(), SCHEMA), override)

    with pytest.raises(ConfigError) as caught:
        resolve_scenarios(config)
    assert (caught.value.scenario, caught.value.key) == (config.scenarios[0].name, key)
