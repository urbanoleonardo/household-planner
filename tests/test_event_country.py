"""Tests for the `country` primitive."""

from types import SimpleNamespace

import pytest

from household_planner.config import ConfigError
from household_planner.events import REGISTRY
from household_planner.events.base import (
    EventConfig,
    MonthContext,
    Phase,
    RunContext,
    ScenarioView,
    Timing,
)
from household_planner.events.country import CountryConfig
from household_planner.events.timeline import Timeline, resolve_scenario
from household_planner.jurisdictions import JURISDICTIONS, load_jurisdiction
from household_planner.jurisdictions.uk import UKJurisdiction

HORIZON = 24


def _country(event_id: str, start: int, end: int | None, key: str = "uk") -> EventConfig:
    """Return a country event."""
    return EventConfig(event_id, "country", event_id, Timing(start, end), CountryConfig(key))


def _resolve(*events: EventConfig) -> ScenarioView:
    """Resolve country events over a short horizon."""
    return resolve_scenario(events, HORIZON, "Example", ("primary",), REGISTRY)


def test_only_uk_is_registered() -> None:
    """Check that the jurisdiction registry holds only the UK."""
    assert list(JURISDICTIONS) == ["uk"]
    assert isinstance(load_jurisdiction("uk"), UKJurisdiction)
    with pytest.raises(KeyError, match="Unknown jurisdiction"):
        load_jurisdiction("fr")


def test_country_supplies_active_jurisdiction() -> None:
    """Check that each country event activates its rules during its months."""
    view = _resolve(_country("first", 0, 12), _country("second", 12, None))
    run = SimpleNamespace(jurisdiction=None)
    timeline = Timeline(RunContext(view, 1, run), REGISTRY)

    first = run.jurisdiction
    assert isinstance(first, UKJurisdiction)

    timeline.step(Phase.HOME_VALUE, MonthContext(11))
    assert run.jurisdiction is first
    timeline.step(Phase.HOME_VALUE, MonthContext(12))
    assert isinstance(run.jurisdiction, UKJurisdiction)
    assert run.jurisdiction is not first


def test_unknown_jurisdiction_is_rejected() -> None:
    """Check that an unknown jurisdiction key names the event and key."""
    with pytest.raises(ConfigError, match="event 'home', config.jurisdiction"):
        _resolve(_country("home", 0, None, "fr"))


@pytest.mark.parametrize(
    ("events", "message"),
    [
        ((_country("a", 1, None),), "no country event covers month 0"),
        ((_country("a", 0, 6), _country("b", 8, None)), "no country event covers month 6"),
        ((_country("a", 0, 12),), "no country event covers month 12"),
        ((_country("a", 0, 12), _country("b", 30, None)), "no country event covers month 12"),
        ((_country("a", HORIZON, None),), "no country event covers month 0"),
        ((_country("a", 0, None), _country("b", 6, None)), "overlaps"),
    ],
)
def test_country_must_cover_each_month_once(events: tuple[EventConfig, ...], message: str) -> None:
    """Check that gaps and overlaps between country events are rejected."""
    with pytest.raises(ConfigError, match=message):
        _resolve(*events)


def test_country_may_end_at_the_horizon() -> None:
    """Check that a country event ending at the horizon covers it."""
    assert len(_resolve(_country("a", 0, HORIZON)).events) == 1


def test_country_gap_after_the_horizon_is_allowed() -> None:
    """Check that a gap after the simulated months is accepted."""
    view = _resolve(_country("a", 0, HORIZON), _country("b", HORIZON + 6, HORIZON + 12))

    assert [event.id for event in view.events] == ["a", "b"]


def test_country_after_the_horizon_is_still_validated() -> None:
    """Check that a later country event still needs a known jurisdiction."""
    with pytest.raises(ConfigError, match="event 'b', config.jurisdiction"):
        _resolve(_country("a", 0, HORIZON), _country("b", HORIZON + 6, None, "fr"))
