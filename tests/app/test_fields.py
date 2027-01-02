"""Tests for the field definitions and form controls."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, fields, replace
from typing import Any

import numpy as np
import pytest

pytest.importorskip("nicegui")

from nicegui.testing.user_simulation import user_simulation

from app.inputs.fields import FIELDS, UNUSED_MARKET_FIELDS, Kind, field_def, field_names, readable
from app.inputs.form import Form
from household_planner.calendar import Calendar, CalendarMonth
from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    PROPERTY_TYPES,
    GrowthSetting,
    Holding,
    load_market_priors,
)
from household_planner.engine import run_simulation
from household_planner.events.scenario import ResolvedScenario, load_scenarios
from household_planner.market_paths import REFERENCE_MORTGAGE_RATE

SCENARIOS = load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")
MARKET = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
HOUSEHOLD = SCENARIOS[0].household
CALENDAR = Calendar(CalendarMonth(2030, 3))


def _event(kind: str) -> Any:
    """Return the config of the first example event of a type."""
    return next(event.config for event in SCENARIOS[0].events if event.type == kind)


@pytest.mark.parametrize("cls", list(FIELDS))
def test_every_config_field_is_defined(cls: type) -> None:
    """Check that each known config dataclass has a definition for every field."""
    assert set(FIELDS[cls]) == {f.name for f in fields(cls)}
    for definition in FIELDS[cls].values():
        assert definition.label
        assert definition.unit or definition.kind is Kind.SECTION


@dataclass(frozen=True)
class _New:
    travel_cost_gbp: float = 100.0
    isa_bonus_pct: float = 0.05
    enabled: bool = True


@dataclass(frozen=True)
class _Empty:
    pass


def test_undefined_fields_get_readable_definitions() -> None:
    """Check that a field without a definition gets a label and unit."""
    owner = _New()

    cost = field_def(owner, "travel_cost_gbp")
    assert (cost.label, cost.unit) == ("Travel cost", "£")
    rate = field_def(owner, "isa_bonus_pct")
    assert (rate.label, rate.kind) == ("ISA bonus", Kind.RATE)
    assert field_def(owner, "enabled").kind is Kind.SWITCH
    assert readable("some_value") == "Some value"


def _form(value: Any, check: Callable[[Any, Any], None], **kwargs: Any) -> None:
    """Render a form in a simulated browser and run a check on it."""
    forms: list[Form] = []

    async def visit() -> None:
        def page() -> None:
            forms.append(Form(value, CALENDAR, **kwargs))

        async with user_simulation(page) as user:
            await user.open("/")
            with user:
                check(user, forms[-1])

    asyncio.run(visit())


def _widget(user: Any, path: str) -> Any:
    """Return the control of a field."""
    return next(iter(user.find(marker=path).elements))


def test_form_renders_every_example_config() -> None:
    """Check that the example configs render without problems."""

    def check(user: Any, form: Any) -> None:
        assert form.problems == {}

    for value in (HOUSEHOLD, MARKET, *(event.config for event in SCENARIOS[0].events)):
        _form(value, check, members=HOUSEHOLD.members)


def test_rates_are_entered_as_percentages() -> None:
    """Check that rates show and accept percentages with two decimals."""
    changes: list[Any] = []

    def check(user: Any, form: Any) -> None:
        widget = _widget(user, "initial_rate")
        assert widget.value == "4.04"
        widget.set_value("5.126")
        assert form.value.initial_rate == 0.0513
        assert changes[-1] is form.value

    _form(HOUSEHOLD.mortgage, check, on_change=changes.append)


def test_months_use_the_calendar() -> None:
    """Check calendar months and the month of each simulation year."""

    def household(user: Any, form: Any) -> None:
        widget = _widget(user, "emergency_fund.switch_month")
        assert widget.value == "2035-03"
        widget.set_value("2031-01")
        assert form.value.emergency_fund.switch_month == 10
        reset = _widget(user, "estate_charge.annual_reset_month")
        assert reset.options[0] == "March"
        assert reset.options[reset.value] == "July"

    def job(user: Any, form: Any) -> None:
        bonus = _widget(user, "bonus_month_of_year")
        assert bonus.options[bonus.value] == "June"

    def housing(user: Any, form: Any) -> None:
        widget = _widget(user, "mortgage_term_months")
        widget.set_value("240")
        assert form.value.mortgage_term_months == 240

    _form(HOUSEHOLD, household)
    _form(_event("job"), job)
    _form(_event("new_home"), housing, event_start=108)


def test_out_of_limit_values_are_flagged() -> None:
    """Check that invalid entries are flagged beside their field."""

    def check(user: Any, form: Any) -> None:
        widget = _widget(user, "cash_gbp")
        widget.set_value("-5")
        assert form.problems == {("cash_gbp",): "Must be at least 0."}
        widget.set_value("abc")
        assert form.problems == {("cash_gbp",): "Enter a number."}
        assert form.value.cash_gbp == -5
        widget.set_value("100")
        assert form.problems == {}
        assert form.value.cash_gbp == 100.0

    _form(HOUSEHOLD.starting_balances, check)


def test_visibility_follows_the_values() -> None:
    """Check that fields that do not apply are hidden."""
    remortgage = HOUSEHOLD.mortgage.remortgage
    assert remortgage is not None

    def check(user: Any, form: Any) -> None:
        limit = form._controls[("lump_trigger_gbp",)]
        assert limit.element.visible
        _widget(user, "ltv_mode").set_value("lump_always")
        assert not form._controls[("lump_trigger_gbp",)].element.visible

    _form(remortgage, check)


def test_tuples_and_undefined_fields_render() -> None:
    """Check that tuple entries and undefined fields get controls."""

    def market(user: Any, form: Any) -> None:
        _widget(user, "mortgage_rate_bounds.1").set_value("9")
        assert form.value.mortgage_rate_bounds[1] == 0.09

    def new(user: Any, form: Any) -> None:
        assert user.find("Travel cost")
        _widget(user, "travel_cost_gbp").set_value("50")
        assert form.value.travel_cost_gbp == 50.0

    _form(MARKET, market)
    _form(_New(), new)
    _form(_Empty(), lambda user, form: user.find("There are no settings to edit here."))


def test_growth_settings_render_only_when_set() -> None:
    """Check that optional growth settings appear only when a config sets them."""

    def unset(user: Any, form: Any) -> None:
        assert not any(path[0] == "living_growth" for path in form._controls)

    def present(user: Any, form: Any) -> None:
        assert form.problems == {}
        assert _widget(user, "living_growth.rate").value == "1.00"

    _form(HOUSEHOLD.spending, unset)
    _form(replace(HOUSEHOLD.spending, living_growth=GrowthSetting("linked", 0.01)), present)


def test_investment_mixes_render_only_when_set() -> None:
    """Check that optional investment mixes appear only when a config sets them."""

    def unset(user: Any, form: Any) -> None:
        assert not any(path[0] == "isa_mix" for path in form._controls)

    def present(user: Any, form: Any) -> None:
        assert form.problems == {}
        _widget(user, "isa_mix.0.annual_fee").set_value("0.2")
        assert form.value.isa_mix[0].annual_fee == 0.002

    def job(user: Any, form: Any) -> None:
        assert form.problems == {}
        assert _widget(user, "rsu_company_std").value == "20.00"

    balances = HOUSEHOLD.starting_balances
    _form(balances, unset)
    _form(replace(balances, isa_mix=(Holding("equity_developed", 1.0),)), present)
    full = replace(_event("job"), pay_rules="full", rsu_total_usd=1_000.0)
    _form(replace(full, rsu_index="equity_developed", rsu_company_std=0.2), job)


def test_house_price_settings_render_only_when_set() -> None:
    """Check that the area and property type appear only when a config sets them."""

    def unset(user: Any, form: Any) -> None:
        assert ("area",) not in form._controls and ("property_type",) not in form._controls

    def present(user: Any, form: Any) -> None:
        assert form.problems == {}
        assert user.find("House price area")
        _widget(user, "area").set_value("X00000002")
        kind = _widget(user, "property_type")
        assert tuple(kind.options) == PROPERTY_TYPES
        kind.set_value("terraced")
        assert (form.value.area, form.value.property_type) == ("X00000002", "terraced")

    _form(HOUSEHOLD.mortgage, unset)
    _form(replace(HOUSEHOLD.mortgage, area="X00000001", property_type="flat"), present)


def test_end_fields_are_not_marked_optional() -> None:
    """Check that event and income-cap ends keep Until the end, without an optional mark."""
    child = next(event for event in SCENARIOS[0].events if event.type == "child")
    assert not field_def(child.timing, "end").optional
    assert not field_def(child.config.income_caps[0], "end").optional


def test_optional_job_fields_can_be_cleared_and_reveal_dependents() -> None:
    """Check that optional job fields store null and show their dependents once filled."""
    job = replace(_event("job"), bonus_target_pct=None, bonus_std=None, bonus_max_pct=None)
    job = replace(job, bonus_month_of_year=None)

    def check(user: Any, form: Any) -> None:
        assert field_def(job, "bonus_target_pct").optional
        assert field_def(job, "bonus_month_of_year").optional
        assert ("bonus_month_of_year",) in form._controls
        assert not form._controls[("bonus_month_of_year",)].element.visible
        _widget(user, "bonus_target_pct").set_value("5")
        assert form.value.bonus_target_pct == 0.05
        assert form.value.bonus_month_of_year == 0
        assert form._controls[("bonus_month_of_year",)].element.visible
        user.find(marker="clear:bonus_target_pct").click()
        assert form.value.bonus_target_pct is None
        assert form.value.bonus_month_of_year is None
        assert not form._controls[("bonus_month_of_year",)].element.visible

    _form(job, check)


_SHOWN_CHANGES: dict[str, Any] = {
    "rpi_wedge_pre_reform": 0.05,
    "rpi_wedge_post_reform": 0.05,
    "rpi_reform_month_offset": 0,
    "mortgage_rate_bounds": (0.08, 0.088),
    "min_remaining_term_months": 600,
    "ltv_report_threshold": 0.1,
    "spillover_tax_rate": 0.2,
    "usd_to_gbp": 1.2,
    "fixed_bills_cpi_multiplier": 3.0,
    "weeks_per_month": 2.0,
}


def _busy_scenario() -> ResolvedScenario:
    """Return an example scenario that uses every market input still shown."""
    scenario = SCENARIOS[0]
    household = replace(
        scenario.household, estate_charge=replace(HOUSEHOLD.estate_charge, enabled=True)
    )
    events = tuple(
        replace(
            event,
            timing=replace(event.timing, start=30),
            config=replace(event.config, earlier_checks=(26,), max_monthly_mortgage_gbp=3_000.0),
        )
        if event.type == "new_home"
        else event
        for event in scenario.events
    )
    return replace(scenario, household=household, events=events)


def _outcome(market: Any, fits: dict[str, Any], supplied: bool = False) -> Any:
    paths = {REFERENCE_MORTGAGE_RATE: np.full((36, 4), 0.05)} if supplied else None
    return run_simulation(
        _busy_scenario(), market, n_paths=4, months=36, fits=fits, supplied_paths=paths
    )


def test_market_form_shows_only_inputs_that_change_results(fits: dict[str, Any]) -> None:
    """Check that each market input shown changes a result and hidden ones do not."""
    assert set(field_names(MARKET)) == set(_SHOWN_CHANGES)
    base = _outcome(MARKET, fits)
    stressed = _outcome(MARKET, fits, supplied=True)
    for name, value in _SHOWN_CHANGES.items():
        supplied = name == "mortgage_rate_bounds"
        changed = _outcome(replace(MARKET, **{name: value}), fits, supplied)
        assert changed != (stressed if supplied else base), name

    def nudge(value: Any) -> Any:
        if isinstance(value, tuple):
            return tuple(nudge(item) for item in value)
        return value + 1 if isinstance(value, int) else value * 0.9

    moved = replace(MARKET, **{n: nudge(getattr(MARKET, n)) for n in UNUSED_MARKET_FIELDS})
    assert _outcome(moved, fits) == base
    assert _outcome(moved, fits, supplied=True) == stressed
