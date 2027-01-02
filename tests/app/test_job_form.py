"""Tests for the shared current-job and New job form."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app.adapter import load_inputs, run_scenarios
from app.inputs.events import new_event
from app.inputs.job import form_key, job_note, pension_empty, template_job
from app.inputs.validation import JOB, check
from app.layout import Shell
from app.models import links
from app.state import AppState
from app.storage import Store
from household_planner.calendar import Calendar, CalendarMonth
from household_planner.config import ConfigSet, GrowthSetting, Override

CONFIG: ConfigSet = load_inputs()
FIRST = CONFIG.household.scenarios[0].name


def _visit(check: Callable[[User, AppState], Awaitable[None]], config: ConfigSet = CONFIG) -> None:
    state = AppState(config, "Example", n_paths=5)

    async def visit() -> None:
        async with user_simulation(lambda: Shell(state)) as user:
            await user.open("/")
            await check(user, state)

    asyncio.run(visit())


def _find(user: User, marker: str) -> Any:
    return next(iter(user.find(marker=marker).elements))


def _set(user: User, marker: str, value: Any) -> None:
    widget = _find(user, marker)
    with user:
        widget.set_value(value)


def _member(state: AppState, member_id: str) -> Any:
    return next(m for m in state.config.household.household.members if m.id == member_id)


def test_people_show_current_jobs_and_empty_state() -> None:
    """Check current job rows, the empty state, and adding a job."""

    async def visit(user: User, state: AppState) -> None:
        user.find(marker="Shared setup").click()
        await user.should_see("No current job. A New job event can start one.")
        await user.should_see(marker="add-job:primary")
        await user.should_see(marker="edit-job:partner")
        await user.should_see("£40,911 a year")
        user.find(marker="add-job:primary").click()
        await user.should_see("Primary earner's current job")
        job = _member(state, "primary").current_job
        assert job is not None
        assert job.config.member == "primary"
        await user.should_see("Base salary")
        await user.should_not_see(marker="config.member")
        user.find(marker="close-job").click()
        await user.should_see(marker="edit-job:primary")

    _visit(visit)


def test_current_job_and_new_job_share_the_form() -> None:
    """Check the shared groups, Person on a New job, and current-job notes."""

    async def visit(user: User, state: AppState) -> None:
        user.find(marker="Shared setup").click()
        user.find(marker="edit-job:partner").click()
        for group in ("Job", "Annual bonus", "More details"):
            await user.should_see(group)
        await user.should_see("raises and vesting count from")
        await user.should_see("Leaves this job")
        await user.should_see("Flat salary ignores yearly growth and RSUs.")
        await user.should_not_see(marker="config.member")
        user.find(marker="close-job").click()
        user.find(marker=FIRST).click()
        user.find(marker="event:primary_job").click()
        await user.should_see("Share awards (RSUs)")
        await user.should_see(marker="config.member")
        await user.should_see("When a job ends, unvested RSUs and any unpaid bonus are lost.")
        await user.should_see("Converted at")
        await user.should_see(marker="job-market")
        await user.should_see("Sign-on bonus")
        await user.should_see(marker="job-sign-on")
        await user.should_see("yearly pension allowance")
        user.find(marker="close-editor").click()
        user.find(marker="Shared setup").click()
        user.find(marker="edit-job:partner").click()
        await user.should_not_see("Sign-on bonus")
        await user.should_not_see(marker="job-sign-on")

    _visit(visit)


def test_empty_pension_and_growth_controls() -> None:
    """Check the empty-pension warning and yearly growth controls."""
    partner = next(m for m in CONFIG.household.household.members if m.id == "partner")
    assert partner.current_job is not None
    empty = replace(
        partner.current_job,
        config=replace(
            partner.current_job.config,
            employee_pension_pct=None,
            employer_pension_pct=None,
            pay_rules="full",
            rsu_total_usd=None,
            rsu_vest_years=None,
            rsu_cliff_months=None,
        ),
    )
    members = tuple(
        replace(m, current_job=empty) if m.id == "partner" else m
        for m in CONFIG.household.household.members
    )
    household = replace(
        CONFIG.household, household=replace(CONFIG.household.household, members=members)
    )
    config = replace(CONFIG, household=household)
    assert pension_empty(empty.config)

    async def visit(user: User, state: AppState) -> None:
        user.find(marker="Shared setup").click()
        user.find(marker="edit-job:partner").click()
        await user.should_see("No pension contributions.")
        user.find("Add pension contributions").click()
        await user.should_see(marker="config.employee_pension_pct")
        _set(user, "config.growth", True)
        job = _member(state, "partner").current_job
        assert job is not None
        assert job.config.growth == GrowthSetting("fixed", 0.0) or job.config.growth is not None
        user.find(marker="linked:config.growth.mode").click()
        assert _member(state, "partner").current_job.config.growth.mode == "linked"

    _visit(visit, config)


@pytest.mark.slow
def test_current_job_edits_reset_save_and_run(tmp_path: Path) -> None:
    """Check edits, Reset, saved sets, and a later run."""

    async def visit(user: User, state: AppState) -> None:
        user.find(marker="Shared setup").click()
        user.find(marker="edit-job:partner").click()
        _set(user, "config.base_salary_gbp", "56000")
        assert _member(state, "partner").current_job.config.base_salary_gbp == 56000.0
        await user.should_see("1 edit")
        user.find(marker="reset:config.base_salary_gbp").click()
        assert state.config == CONFIG
        _set(user, "config.base_salary_gbp", "57000")
        user.find("Run simulation").click()
        await user.should_see("Side by side", retries=100)
        for _ in range(500):
            if not state.running:
                break
            await asyncio.sleep(0.02)
        expected = tuple(run_scenarios(state.config, n_paths=5, fits=state.fits.used))
        assert state.results == expected
        store = Store(tmp_path)
        store.save("Jobs", state.config, {})
        assert store.load("Jobs")[0] == state.config
        _set(user, "config.base_salary_gbp", "58000")
        await user.should_see("Results are out of date.")

    _visit(visit)


def test_current_job_problem_names_the_field() -> None:
    """Check that a current job problem names the field and opens it."""
    partner = next(m for m in CONFIG.household.household.members if m.id == "partner")
    assert partner.current_job is not None
    broken = replace(
        partner.current_job, config=replace(partner.current_job.config, base_salary_gbp=-1.0)
    )
    members = tuple(
        replace(m, current_job=broken) if m.id == "partner" else m
        for m in CONFIG.household.household.members
    )
    config = replace(
        CONFIG,
        household=replace(
            CONFIG.household, household=replace(CONFIG.household.household, members=members)
        ),
    )
    problems = check(config, (FIRST,), CONFIG)
    match = next(p for p in problems if p.area == JOB)
    assert "Base salary" in match.where
    assert match.path == ("config", "base_salary_gbp")

    async def visit(user: User, state: AppState) -> None:
        user.find("Run simulation").click()
        await user.should_see("before running:")
        user.find(marker="problem:0").click()
        await user.should_see("Partner's current job")
        await user.should_see(marker="config.base_salary_gbp")

    _visit(visit, config)


def test_current_job_override_problem_names_the_field() -> None:
    """Check that a bad current job override names the field."""
    first = CONFIG.household.scenarios[0]
    broken = replace(
        first, overrides=(Override("members.partner.current_job.base_salary_gbp", -5.0),)
    )
    config = replace(
        CONFIG,
        household=replace(CONFIG.household, scenarios=(broken, *CONFIG.household.scenarios[1:])),
    )
    problems = check(config, (FIRST,), CONFIG)
    match = next(p for p in problems if p.area == "override")
    assert "overrides" in match.where
    assert "Base salary" in match.where


def test_second_current_job_override_names_the_failed_field() -> None:
    """Check that the second of two current-job overrides names the field that failed."""
    first = CONFIG.household.scenarios[0]
    broken = replace(
        first,
        overrides=(
            Override("members.partner.current_job.bonus_target_pct", 0.1),
            Override("members.partner.current_job.base_salary_gbp", "bad"),
        ),
    )
    config = replace(
        CONFIG,
        household=replace(CONFIG.household, scenarios=(broken, *CONFIG.household.scenarios[1:])),
    )
    problems = check(config, (FIRST,), CONFIG)
    match = next(p for p in problems if p.area == JOB)
    assert "override" in match.where
    assert "Base salary" in match.where
    assert "Share of salary" not in match.where
    assert match.path == ("config", "base_salary_gbp")


def test_income_cap_conflict_shows_on_the_job() -> None:
    """Check that a flat-salary job shows a conflict with that person's income cap."""
    child = next(e for e in CONFIG.household.shared_events if e.id == "child_1")
    cap = replace(child.config.income_caps[0], member="partner")
    capped = replace(child, config=replace(child.config, income_caps=(cap,)))
    events = tuple(capped if e.id == "child_1" else e for e in CONFIG.household.shared_events)
    config = replace(CONFIG, household=replace(CONFIG.household, shared_events=events))

    async def visit(user: User, state: AppState) -> None:
        user.find(marker="Shared setup").click()
        user.find(marker="edit-job:partner").click()
        await user.should_see("income cap")
        await user.should_see(marker="job-cap")

    _visit(visit, config)


def test_event_editor_uses_current_job_overrides() -> None:
    """Check that a scenario's current job override is applied when the editor checks."""
    first = CONFIG.household.scenarios[0]
    changed = replace(first, overrides=(Override("members.partner.current_job.pay_rules", "full"),))
    child = next(e for e in CONFIG.household.shared_events if e.id == "child_1")
    cap = replace(child.config.income_caps[0], member="partner")
    capped = replace(child, config=replace(child.config, income_caps=(cap,)))
    events = tuple(capped if e.id == "child_1" else e for e in CONFIG.household.shared_events)
    config = replace(
        CONFIG,
        household=replace(
            CONFIG.household,
            shared_events=events,
            scenarios=(changed, *CONFIG.household.scenarios[1:]),
        ),
    )

    async def visit(user: User, state: AppState) -> None:
        user.find(marker=FIRST).click()
        user.find(marker="event:child_1").click()
        await user.should_not_see("flat_salary")

    _visit(visit, config)


def test_links_and_range_note_include_current_jobs() -> None:
    """Check How this is modeled and the results range note for a current job."""
    partner = next(m for m in CONFIG.household.household.members if m.id == "partner")
    assert partner.current_job is not None
    grown = replace(
        partner.current_job,
        config=replace(partner.current_job.config, growth=GrowthSetting("linked", 0.0)),
    )
    members = tuple(
        replace(m, current_job=grown) if m.id == "partner" else m
        for m in CONFIG.household.household.members
    )
    config = replace(
        CONFIG,
        household=replace(
            CONFIG.household, household=replace(CONFIG.household.household, members=members)
        ),
    )
    users = links.users_of(config, "cpi")
    assert any(user.form == form_key("partner") for user in users)

    async def visit(user: User, state: AppState) -> None:
        user.find("Run simulation").click()
        await user.should_see("Personal variation was off", retries=100)

    _visit(visit, config)


def _with_primary_job(config: ConfigSet = CONFIG) -> ConfigSet:
    job = template_job(config.household.household, "primary")
    members = tuple(
        replace(member, current_job=job) if member.id == "primary" else member
        for member in config.household.household.members
    )
    household = replace(
        config.household, household=replace(config.household.household, members=members)
    )
    return replace(config, household=household)


def test_month_zero_new_job_replaces_the_current_job() -> None:
    """Check that a month-0 New job says it replaces the current job."""
    config = _with_primary_job()
    calendar = Calendar(CalendarMonth(2030, 1))
    offer = next(
        event for event in config.household.scenarios[0].events if event.id == "primary_job"
    )
    note = job_note(config.household, FIRST, "primary", event=offer, calendar=calendar)
    assert "Replaces Primary earner's current job from Jan 2030." in note
    assert "current job replaces it" not in note

    partner_offer = replace(offer, config=replace(offer.config, member="partner"))
    first = config.household.scenarios[0]
    moved = replace(
        config,
        household=replace(
            config.household,
            scenarios=(
                replace(
                    first,
                    events=tuple(
                        partner_offer if event.id == "primary_job" else event
                        for event in first.events
                    ),
                ),
                *config.household.scenarios[1:],
            ),
        ),
    )
    partner_note = job_note(
        moved.household, FIRST, "partner", event=partner_offer, calendar=calendar
    )
    assert "Replaces Partner's current job from Jan 2030." in partner_note

    async def visit(user: User, state: AppState) -> None:
        user.find(marker=FIRST).click()
        user.find(marker="event:primary_job").click()
        await user.should_see("Replaces Primary earner's current job from Jan 2030.")
        user.find(marker="close-editor").click()
        user.find(marker="Shared setup").click()
        user.find(marker="edit-job:partner").click()
        await user.should_not_see("Simulation period")

    _visit(visit, config)


def test_template_job_copies_an_existing_job() -> None:
    """Check that a new current job starts from an existing job."""
    job = template_job(CONFIG.household.household, "primary")
    assert job.config.member == "primary"
    assert job.config.base_salary_gbp == 40911.0
    assert job.end is None
    assert job.config.sign_on_bonus_gbp is None


def test_new_job_starts_without_a_copied_sign_on_bonus() -> None:
    """Check that a newly added New job does not copy another job's sign-on bonus."""
    first = CONFIG.household.scenarios[0]
    offer = replace(
        first.events[0], config=replace(first.events[0].config, sign_on_bonus_gbp=5000.0)
    )
    household = replace(
        CONFIG.household,
        scenarios=(
            replace(first, events=(offer, *first.events[1:])),
            *CONFIG.household.scenarios[1:],
        ),
    )
    added = new_event(household, FIRST, "job")
    assert added.config.sign_on_bonus_gbp is None
    assert added.config.base_salary_gbp == offer.config.base_salary_gbp


def test_flat_salary_new_job_shows_the_bonus_share_with_only_a_sign_on_bonus() -> None:
    """Check that a flat-salary New job with only a sign-on bonus shows the bonus share kept."""
    first = CONFIG.household.scenarios[0]
    offer = replace(
        first.events[0],
        config=replace(
            first.events[0].config,
            pay_rules="flat_salary",
            rsu_total_usd=None,
            rsu_vest_years=None,
            rsu_cliff_months=None,
            bonus_target_pct=None,
            bonus_std=None,
            bonus_max_pct=None,
            bonus_month_of_year=None,
            sign_on_bonus_gbp=10_000.0,
            bonus_net_share=0.6,
        ),
    )
    config = replace(
        CONFIG,
        household=replace(
            CONFIG.household,
            scenarios=(
                replace(first, events=(offer, *first.events[1:])),
                *CONFIG.household.scenarios[1:],
            ),
        ),
    )

    async def visit(user: User, state: AppState) -> None:
        user.find(marker=FIRST).click()
        user.find(marker="event:primary_job").click()
        await user.should_see("Bonus kept after tax")
        await user.should_see(marker="config.bonus_net_share")

    _visit(visit, config)
