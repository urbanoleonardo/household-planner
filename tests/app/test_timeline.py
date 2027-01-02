"""Tests for the life-event timeline."""

import asyncio
from dataclasses import replace
from typing import Any

import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user_simulation import user_simulation

from app.adapter import load_inputs
from app.inputs.timeline import (
    CHANGED,
    OWN,
    SHARED,
    axis_labels,
    dates,
    milestones,
    summary,
    timeline_rows,
)
from app.layout import Shell
from app.state import AppState
from household_planner.calendar import Calendar, CalendarMonth
from household_planner.config import ConfigSet
from household_planner.events.base import EventConfig, Timing, TimingReference

CONFIG: ConfigSet = load_inputs()
HOUSEHOLD = CONFIG.household
FIRST = HOUSEHOLD.scenarios[0]
CALENDAR = Calendar(CalendarMonth(2030, 1))


def _shared(event_id: str) -> EventConfig[Any]:
    return next(event for event in HOUSEHOLD.shared_events if event.id == event_id)


def _with_scenario(**changes: object) -> ConfigSet:
    scenario = replace(FIRST, **changes)
    return replace(CONFIG, household=replace(HOUSEHOLD, scenarios=(scenario,)))


def _see(config: ConfigSet, expected: str, selected: str | None = FIRST.name) -> None:
    """Check that the app shows some text."""
    state = AppState(config, "Example", n_paths=5)

    async def visit() -> None:
        async with user_simulation(lambda: Shell(state)) as user:
            await user.open("/")
            if selected is None:
                user.find(marker="Shared setup").click()
                user.find(marker="setup-tab:events").click()
            await user.should_see(expected)

    asyncio.run(visit())


def test_scenario_events_come_first() -> None:
    """Check the order and badges of a scenario's timeline."""
    changed = replace(_shared("child_1"), name="Later child")
    config = _with_scenario(events=(*FIRST.events, changed))

    rows = timeline_rows(config.household, FIRST.name)

    assert [(row.event.id, row.badge) for row in rows[:2]] == [
        ("primary_job", OWN),
        ("child_1", CHANGED),
    ]
    shared = rows[2:]
    assert all(row.badge == SHARED for row in shared)
    starts = [row.event.timing.start for row in shared]
    assert starts == sorted(starts)


def test_shared_setup_lists_shared_events() -> None:
    """Check that Shared setup shows only the shared events."""
    rows = timeline_rows(HOUSEHOLD, None)

    assert {row.event.id for row in rows} == {event.id for event in HOUSEHOLD.shared_events}


def test_dates_and_milestones_come_from_timing_resolution() -> None:
    """Check that linked timing and milestones are resolved by the engine."""
    link = TimingReference("child_1", "childcare_end", 2)
    linked = replace(_shared("home"), timing=Timing(link, None))
    config = _with_scenario(events=(*FIRST.events, linked))

    rows = {row.event.id: row.event for row in timeline_rows(config.household, FIRST.name)}

    assert milestones(rows["child_1"], 120)["childcare_end"] == 72
    assert rows["home"].timing.start == 74
    assert dates(rows["home"], CALENDAR) == "Mar 2036 onwards"
    assert dates(rows["child_1"], CALENDAR) == "Jan 2031 onwards"


def test_every_example_event_has_a_summary() -> None:
    """Check that each example event has a summary."""
    members = {member.id: member.name for member in HOUSEHOLD.household.members}
    rows = timeline_rows(HOUSEHOLD, FIRST.name)

    assert all(summary(row.event, members) for row in rows)
    assert summary(rows[0].event, members).startswith("Primary earner · £40,911 a year")
    offer = replace(rows[0].event, config=replace(rows[0].event.config, sign_on_bonus_gbp=10_000.0))
    assert "£10,000 sign-on" in summary(offer, members)
    child = next(row.event for row in rows if row.event.id == "child_1")
    assert "income cap £70,000" in summary(child, members)
    home = next(row.event for row in rows if row.event.id == "home")
    assert summary(home, members).startswith("Buys at £335,551 in today's money")


@pytest.mark.slow
def test_app_shows_both_timelines() -> None:
    """Check that a scenario and Shared setup show their timelines."""
    _see(CONFIG, "This scenario")
    _see(CONFIG, "New job")
    _see(CONFIG, "Each event changes the situation from its start month.")
    _see(CONFIG, "Shared life events", selected=None)
    _see(CONFIG, "income cap £70,000", selected=None)


def test_new_job_bar_stops_at_the_next_job() -> None:
    """Check that a New job ends on the timeline when the same person starts the next job."""
    later = replace(
        FIRST.events[0],
        id="later_job",
        name="Later job",
        timing=replace(FIRST.events[0].timing, start=48),
        config=replace(FIRST.events[0].config, member="primary"),
    )
    config = _with_scenario(events=(*FIRST.events, later))

    rows = {row.event.id: row.event for row in timeline_rows(config.household, FIRST.name)}

    assert rows["primary_job"].timing.end == 48
    assert dates(rows["primary_job"], CALENDAR) == "Jan 2030 to Dec 2033"
    assert rows["later_job"].timing.end is None


def test_empty_timeline_says_what_to_do() -> None:
    """Check the empty timeline."""
    empty = replace(HOUSEHOLD, shared_events=(), scenarios=(replace(FIRST, events=()),))

    _see(replace(CONFIG, household=empty), "No life events yet. Add one to describe a change.")


def test_invalid_timing_is_reported() -> None:
    """Check that timing the engine cannot resolve is reported."""
    broken = replace(_shared("child_1"), timing=Timing(5, 3))

    _see(_with_scenario(events=(*FIRST.events, broken)), "The timeline cannot be shown")


def test_axis_fits_short_and_long_periods() -> None:
    """Check the axis labels for periods from one month to fifty years."""
    assert axis_labels(CALENDAR, 1) == [(0, "Jan 2030")]
    assert axis_labels(CALENDAR, 12) == [(0, "Jan 2030"), (11, "Dec 2030")]
    assert [label for _, label in axis_labels(CALENDAR, 120)] == [
        "2030",
        "2032",
        "2034",
        "2036",
        "2038",
    ]
    assert [label for _, label in axis_labels(CALENDAR, 600)] == [
        "2030",
        "2040",
        "2050",
        "2060",
        "2070",
    ]


def test_events_after_the_end_are_marked() -> None:
    """Check that an event after a short period stays on the timeline with a mark."""
    short = replace(CONFIG, household=replace(HOUSEHOLD, simulation_months=6))
    _see(short, "After the simulation")
