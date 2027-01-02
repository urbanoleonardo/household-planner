"""Tests for the app's growth controls."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip("nicegui")

from nicegui import ui
from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from app import layout
from app.adapter import load_inputs, run_scenarios
from app.fits import FitSet, LoadedFit, engine_fits
from app.inputs import growth
from app.inputs.editor import replace_event
from app.inputs.fields import FLAT_WITH_GROWTH
from app.inputs.household import FORMS
from app.inputs.validation import check
from app.layout import Shell
from app.models.investments import investment_users
from app.state import AppState
from app.storage import Store
from household_planner.config import ConfigSet, GrowthSetting
from household_planner.events.job import _EMPTY
from household_planner.events.scenario import current_jobs
from household_planner.growth import typical_carry_forward_factor

CONFIG: ConfigSet = load_inputs()
LIVING = "spending.living_growth"
PAY = "config.growth"


def _visit(state: AppState, check_: Callable[[User, Shell], Awaitable[None]]) -> None:
    shells: list[Shell] = []

    async def visit() -> None:
        async with user_simulation(lambda: shells.append(Shell(state))) as user:
            await user.open("/")
            await check_(user, shells[-1])

    asyncio.run(visit())


def _with_partner_job(config: ConfigSet = CONFIG) -> ConfigSet:
    """Return a config whose partner's current job is a shared event."""
    household = config.household
    (job,) = current_jobs(household.household)
    members = tuple(replace(m, current_job=None) for m in household.household.members)
    return replace(
        config,
        household=replace(
            household,
            household=replace(household.household, members=members),
            shared_events=(replace(job, id="partner_job"), *household.shared_events),
        ),
    )


WITH_PARTNER_JOB = _with_partner_job()


def _state(config: ConfigSet = CONFIG) -> AppState:
    return AppState(config, "Example", n_paths=5)


def _find(user: User, marker: str, kind: type = ui.element) -> Any:
    return next(iter(user.find(kind=kind, marker=marker).elements))


def _set(user: User, marker: str, value: Any, kind: type = ui.element) -> None:
    widget = _find(user, marker, kind)
    with user:
        widget.set_value(value)


def _click(user: User, marker: str) -> None:
    user.find(marker=marker).click()


def _spending(state: AppState) -> Any:
    return state.config.household.household.spending


def _job(state: AppState) -> Any:
    return state.config.household.scenarios[0].events[0].config


def _with_living(setting: GrowthSetting) -> ConfigSet:
    household = CONFIG.household.household
    spending = replace(household.spending, living_growth=setting)
    inner = replace(CONFIG.household, household=replace(household, spending=spending))
    return replace(CONFIG, household=inner)


def _form(shell: Shell, key: str) -> Any:
    return next(form for form in reversed(FORMS[shell]) if form.key == key)


def test_spending_growth_is_opt_in_and_starts_from_defaults() -> None:
    """Check that growth stays off until chosen and then follows CPI."""
    state = _state()

    async def visit(user: User, shell: Shell) -> None:
        _click(user, "Shared setup")
        assert _spending(state).living_growth is None
        await user.should_not_see(marker=f"{LIVING}.rate")
        for name in ("living_growth", "fixed_bills_growth", "discretionary_growth", "shock_growth"):
            _set(user, f"spending.{name}", True)
            assert getattr(_spending(state), name) == GrowthSetting("linked", 0.0)
        form = _form(shell, "household")
        assert not form._controls[("spending", "living_noise_std_gbp")].element.visible
        market = _form(shell, "market")
        assert not market._controls[("fixed_bills_cpi_multiplier",)].element.visible
        await user.should_see("4 edits")

        _click(user, f"reset:{LIVING}")
        assert _spending(state).living_growth is None
        assert not _find(user, LIVING).value
        assert form._controls[("spending", "living_noise_std_gbp")].element.visible

    _visit(state, visit)


def test_pay_growth_starts_fixed_and_switches_modes() -> None:
    """Check the pay default, mode switching, and the bonus choice."""
    state = _state()

    async def visit(user: User, shell: Shell) -> None:
        _click(user, "event:primary_job")
        _set(user, PAY, True)
        job = _job(state)
        assert job.growth == GrowthSetting("fixed", job.salary_growth_mean)
        form = next(f for f in reversed(FORMS[shell]) if f.key.startswith("event."))
        assert not form._controls[("config", "salary_growth_mean")].element.visible
        assert not _find(user, "config.bonus_variation").value

        _click(user, f"linked:{PAY}.mode")
        assert _job(state).growth == GrowthSetting("linked", 0.0)
        await user.should_see("Plus or minus")
        _set(user, f"{PAY}.rate", "1")
        _click(user, f"fixed:{PAY}.mode")
        assert _job(state).growth.rate == job.salary_growth_mean
        _click(user, f"linked:{PAY}.mode")
        assert _job(state).growth.rate == 0.01

        _set(user, "config.bonus_variation", True)
        assert _job(state).bonus_variation is True
        _set(user, "config.bonus_variation", False)
        assert _job(state).bonus_variation is None

        _click(user, "editor-reset-all")
        assert state.config == CONFIG

    _visit(state, visit)


@pytest.mark.parametrize("event_id", ["child_1"])
def test_other_events_offer_growth(event_id: str) -> None:
    """Check that children offer linked growth."""
    state = _state()

    async def visit(user: User, shell: Shell) -> None:
        _click(user, "Shared setup")
        _click(user, "setup-tab:events")
        _click(user, f"event:{event_id}")
        _set(user, PAY, True)
        event = next(e for e in state.config.household.shared_events if e.id == event_id)
        assert event.config.growth == GrowthSetting("linked", 0.0)

    _visit(state, visit)


def test_estimate_follows_driver_and_margin(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that the linked estimate updates with the margin, driver, and CPI."""
    other = growth.Driver("Other", "Other driver", lambda market, months, fits: 0.05)
    monkeypatch.setattr(growth, "DRIVERS", {**growth.DRIVERS, "other": other})
    state = _state()

    async def visit(user: User, shell: Shell) -> None:
        _click(user, "Shared setup")
        _set(user, LIVING, True)
        shown = _find(user, f"estimate:{LIVING}")
        before = shown.text
        _set(user, f"{LIVING}.rate", "2")
        assert shown.text != before
        market = state.config.market
        fits = engine_fits(state.fits.used)
        months = state.period.months
        expected = growth.estimate(_spending(state).living_growth, market, months, fits)
        assert shown.text == expected
        assert "typical fitted CPI" in expected

        driver = _find(user, f"{LIVING}.driver")
        with user:
            driver.set_options({**driver.options, "other": "Other driver"}, value="other")
        assert shown.text.startswith("About 7.00% per year")

    _visit(state, visit)


def test_personal_variation_switches_on_and_off() -> None:
    """Check the variation switch and its explanation."""
    state = _state()

    async def visit(user: User, shell: Shell) -> None:
        _click(user, "Shared setup")
        _set(user, LIVING, True)
        await user.should_see(growth._SPEND_VARIATION)
        entry = _form(shell, "household")._panels[("spending", "living_growth")].spread_entry
        assert not entry.visible
        _set(user, f"vary:{LIVING}.variation_std", True)
        assert _spending(state).living_growth.variation_std > 0
        assert entry.visible
        _set(user, f"{LIVING}.variation_std", "3", ui.input)
        assert _spending(state).living_growth.variation_std == 0.03
        _set(user, f"vary:{LIVING}.variation_std", False)
        assert _spending(state).living_growth.variation_std == 0.0

        _set(user, "spending.shock_growth", True)
        _set(user, "vary:spending.shock_growth.variation_std", True)
        assert _spending(state).shock_growth.variation_std > 0

    _visit(state, visit)


def test_loaded_setting_edits_and_resets_each_part() -> None:
    """Check that a loaded setting highlights and resets each edited part."""
    loaded = _with_living(GrowthSetting("linked", 0.01))
    state = _state(loaded)

    async def visit(user: User, shell: Shell) -> None:
        _click(user, "Shared setup")
        _set(user, f"{LIVING}.rate", "2")
        control = _form(shell, "household")._controls[("spending", "living_growth", "rate")]
        assert "hp-edited" in control.element.classes
        _click(user, f"reset:{LIVING}.rate")
        assert state.config == loaded

        _click(user, f"fixed:{LIVING}.mode")
        _click(user, f"reset:{LIVING}.mode")
        assert state.config == loaded

        _set(user, LIVING, False)
        assert _spending(state).living_growth is None
        _click(user, f"reset:{LIVING}")
        assert state.config == loaded
        assert _find(user, f"{LIVING}.rate").value == "1.00"

    _visit(state, visit)


def test_invalid_growth_is_flagged_and_cleared() -> None:
    """Check that invalid growth blocks a run and turning it off clears the problem."""
    state = _state()

    async def visit(user: User, shell: Shell) -> None:
        _click(user, "Shared setup")
        _set(user, LIVING, True)
        _set(user, f"{LIVING}.rate", "-100")
        (problem,) = check(state.config, state.scenario_names, CONFIG)
        assert problem.path == ("spending", "living_growth", "rate")
        assert "Fix the margin" in _find(user, f"estimate:{LIVING}").text
        _set(user, f"{LIVING}.rate", "abc")
        shell.refresh_banner()
        _set(user, LIVING, False)
        assert shell.runner.validation.collect(state.scenario_names) == []

    _visit(state, visit)


def test_driver_link_appears_once_the_page_exists(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that How this is modeled opens the matching driver page."""
    opened: list[Shell] = []
    state = _state(_with_living(GrowthSetting("linked", 0.0)))

    async def missing(user: User, shell: Shell) -> None:
        _click(user, "Shared setup")
        await user.should_not_see(marker=f"modeled:{LIVING}")

    async def present(user: User, shell: Shell) -> None:
        _click(user, "Shared setup")
        _click(user, f"modeled:{LIVING}")
        assert opened == [shell]

    monkeypatch.setattr(layout, "register_pages", lambda: None)
    monkeypatch.delitem(growth.DRIVER_PAGES, "cpi", raising=False)
    _visit(state, missing)
    monkeypatch.setitem(growth.DRIVER_PAGES, "cpi", opened.append)
    _visit(state, present)


def test_results_note_stale_state_and_saved_sets(tmp_path: Path) -> None:
    """Check the results note, out-of-date results, and saving growth settings."""
    state = _state()

    async def visit(user: User, shell: Shell) -> None:
        _click(user, "Shared setup")
        _set(user, LIVING, True)
        _set(user, f"{LIVING}.rate", "1.5")
        user.find("Run simulation").click()
        await user.should_see(growth.RANGE_NOTE, retries=100)
        await user.should_see(growth.PERSONAL_NOTE)
        assert _find(user, "range-note") in _find(user, "chart:wealth").descendants()
        for _ in range(500):
            if not state.running:
                break
            await asyncio.sleep(0.02)
        _set(user, f"{LIVING}.rate", "2")
        await user.should_see("Results are out of date.")

        store = Store(tmp_path)
        store.save("Growth", state.config, {})
        assert store.load("Growth")[0] == state.config

    _visit(state, visit)


def test_shared_event_growth_is_read_only() -> None:
    """Check that a shared event's growth cannot be changed from a scenario."""
    events = CONFIG.household.shared_events
    child = next(e for e in events if e.id == "child_1")
    grown = replace(child, config=replace(child.config, growth=GrowthSetting("linked", 0.0)))
    household = replace(
        CONFIG.household, shared_events=tuple(grown if e is child else e for e in events)
    )
    state = _state(replace(CONFIG, household=household))

    async def visit(user: User, shell: Shell) -> None:
        _click(user, "event:child_1")
        assert "disabled" in _find(user, f"fixed:{PAY}.mode").props
        assert not _find(user, PAY).enabled

    _visit(state, visit)


def test_rate_reset_does_not_cross_modes() -> None:
    """Check that after a mode switch only the Growth choice resets the rate."""
    loaded = _with_living(GrowthSetting("linked", 0.02))
    state = _state(loaded)

    async def visit(user: User, shell: Shell) -> None:
        _click(user, "Shared setup")
        _click(user, f"fixed:{LIVING}.mode")
        await user.should_not_see(marker=f"reset:{LIVING}.rate")
        form = _form(shell, "household")
        assert form.edit_count == 1
        with user:
            form.reset(("spending", "living_growth", "rate"))
        assert state.config == loaded

    _visit(state, visit)


def test_flat_salary_wording_follows_growth() -> None:
    """Check that a flat-salary job is described accurately with and without growth."""
    state = _state(WITH_PARTNER_JOB)

    async def visit(user: User, shell: Shell) -> None:
        _click(user, "Shared setup")
        _click(user, "setup-tab:events")
        _click(user, "event:partner_job")
        await user.should_see("The salary stays flat.")
        rules = _find(user, "config.pay_rules")
        assert "no growth" in rules.options["flat_salary"]
        _set(user, PAY, True)
        assert rules.options["flat_salary"] == FLAT_WITH_GROWTH
        _set(user, PAY, False)
        assert "no growth" in rules.options["flat_salary"]
        _set(user, "config.pay_rules", "full")
        await user.should_see("Follows the salary growth above.")

    _visit(state, visit)


def test_flat_salary_label_holds_when_the_editor_opens() -> None:
    """Check the pay rules label of a job that opens with growth, editable or read-only."""
    events = WITH_PARTNER_JOB.household.shared_events
    job = next(e for e in events if e.id == "partner_job")
    grown = replace(job, config=replace(job.config, growth=GrowthSetting("fixed", 0.02)))
    household = replace(
        WITH_PARTNER_JOB.household, shared_events=tuple(grown if e is job else e for e in events)
    )
    state = _state(replace(CONFIG, household=household))

    async def visit(user: User, shell: Shell) -> None:
        _click(user, "event:partner_job")
        rules = _find(user, "config.pay_rules")
        assert not rules.enabled
        assert rules.options["flat_salary"] == FLAT_WITH_GROWTH

        _click(user, "Shared setup")
        _click(user, "setup-tab:events")
        _click(user, "event:partner_job")
        _click(user, "close-editor")
        _click(user, "event:partner_job")
        rules = _find(user, "config.pay_rules")
        assert rules.enabled
        assert rules.options["flat_salary"] == FLAT_WITH_GROWTH
        _set(user, PAY, False)
        assert "no growth" in rules.options["flat_salary"]

    _visit(state, visit)


@pytest.mark.parametrize("event_id", ["primary_job", "partner_job"])
def test_empty_job_settings_stay_empty_while_editing(event_id: str) -> None:
    """Check that editing a job keeps its empty settings empty and the config runnable."""
    household = WITH_PARTNER_JOB.household
    first = household.scenarios[0]
    scope = first.name if event_id == "primary_job" else None
    events = first.events if scope else household.shared_events
    event = next(e for e in events if e.id == event_id)
    empty = replace(event, config=replace(event.config, **dict.fromkeys(_EMPTY)))
    child = next(e for e in household.shared_events if e.type == "child")
    uncapped = replace(child, config=replace(child.config, income_caps=()))
    household = replace_event(replace_event(household, None, uncapped), scope, empty)
    config = replace(CONFIG, household=household)
    state = _state(config)
    assert not any(
        u.scope == scope and u.event_id == event_id for u in investment_users(config, "usd_gbp")
    )

    def edited() -> Any:
        now = state.config.household
        pool = now.scenarios[0].events if scope else now.shared_events
        job = next(e for e in pool if e.id == event_id).config
        assert all(getattr(job, name) is None for name in _EMPTY)
        assert not check(state.config, state.scenario_names, config)
        (run,) = run_scenarios(state.config, [first.name], n_paths=2, months=13)
        assert run.result.name == first.name
        return job

    async def visit(user: User, shell: Shell) -> None:
        if scope is None:
            _click(user, "Shared setup")
            _click(user, "setup-tab:events")
        _click(user, f"event:{event_id}")
        _set(user, "config.base_salary_gbp", "60000")
        assert edited().base_salary_gbp == 60_000.0
        _set(user, PAY, True)
        assert edited().growth == GrowthSetting("fixed", 0.0)
        _set(user, "config.bonus_variation", True)
        edited()
        _set(user, "config.bonus_variation", False)
        edited()
        for rules in ("flat_salary", "full", "flat_salary"):
            _set(user, "config.pay_rules", rules)
            assert edited().pay_rules == rules
        _set(user, PAY, False)
        edited()

    _visit(state, visit)


def _flat_cpi(rate: float) -> dict[str, Any]:
    """Return a CPI fit whose expected rate stays at `rate`."""
    fit = engine_fits(_state().fits.used)["cpi"]
    draws = {
        **fit.draws,
        "mean": np.full_like(fit.draws["mean"], rate),
        "persistence": np.zeros_like(fit.draws["persistence"]),
    }
    return {"cpi": replace(fit, draws=draws)}


def test_estimate_comes_from_the_saved_fit() -> None:
    """Check that the estimate follows the CPI fit and ignores the fixed CPI path."""
    setting = GrowthSetting("linked", 0.01)
    fits = _flat_cpi(0.04)
    shown = growth.estimate(setting, CONFIG.market, 60, fits)
    assert shown.startswith("About 5.00% per year, from typical fitted CPI of 4.00%.")
    other = replace(CONFIG.market, cpi_path=(0.07,))
    assert growth.estimate(setting, other, 60, fits) == shown
    assert growth.estimate(setting, other, 60, {}) == "It varies with each simulated future's CPI."


@pytest.mark.parametrize("fitted", [True, False])
def test_switching_to_fixed_starts_from_the_fitted_rate(fitted: bool) -> None:
    """Check the fixed rate offered after linked growth, with and without a fit."""
    state = _state(_with_living(GrowthSetting("linked", 0.01)))
    expected = 0.0
    if fitted:
        fits = engine_fits(state.fits.used)
        months = state.period.months
        factor = typical_carry_forward_factor(CONFIG.market, months, fits["cpi"])
        expected = round(factor ** (12 / months) - 1.0 + 0.01, 4)
        state.fits = FitSet(used={"cpi": LoadedFit("cpi.json", fits["cpi"])})
    else:
        state.fits = FitSet()

    async def visit(user: User, shell: Shell) -> None:
        _click(user, "Shared setup")
        _click(user, f"fixed:{LIVING}.mode")
        assert _spending(state).living_growth == GrowthSetting("fixed", expected)

    _visit(state, visit)
