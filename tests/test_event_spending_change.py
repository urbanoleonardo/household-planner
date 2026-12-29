"""Tests for the Spending change event."""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    EventSchema,
    GrowthSetting,
    Override,
    SpendingItem,
    load_event_household,
)
from household_planner.config_io import event_household_from_mapping, event_household_to_mapping
from household_planner.draws import DrawSource
from household_planner.events import REGISTRY
from household_planner.events.base import EventConfig, MonthContext, Phase, RunContext, Timing
from household_planner.events.scenario import load_scenarios, resolve_scenarios
from household_planner.events.spending_change import SpendingChangeConfig
from household_planner.events.timeline import Timeline, resolve_scenario
from household_planner.ledger import HouseholdState, Ledger, Mortgage, Outflow, channel_total
from household_planner.macro import Inflation

HORIZON = 120
N_PATHS = 2
FLAT = GrowthSetting("fixed", 0.0)
CPI = GrowthSetting("linked", 0.0)
CPI_PLUS = GrowthSetting("linked", 0.01)
FIXED_5 = GrowthSetting("fixed", 0.05)
FIXED_6 = GrowthSetting("fixed", 0.06)
SCHEMA = EventSchema(EventConfig, Timing, REGISTRY.config_types())
EXAMPLE = load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")
HOUSEHOLD = load_event_household(DEFAULT_CONFIG_FOLDER / "example_household.yaml", SCHEMA)


def _inflation(month: int, yearly: float = 0.03) -> Inflation:
    """Return constant yearly inflation for `month`."""
    annual = np.full(N_PATHS, yearly)
    monthly = (1.0 + annual) ** (1.0 / 12.0) - 1.0
    return Inflation(annual, monthly, (1.0 + annual) ** ((month + 1) / 12.0))


def _piecewise(month: int) -> Inflation:
    """Return CPI that rises 10% over months 0 to 11 and 2% over months 12 to 23."""
    if month < 12:
        yearly, cumulative = 0.10, 1.10 ** ((month + 1) / 12.0)
    else:
        yearly, cumulative = 0.02, 1.10 * 1.02 ** ((month - 11) / 12.0)
    annual = np.full(N_PATHS, yearly)
    monthly = (1.0 + annual) ** (1.0 / 12.0) - 1.0
    return Inflation(annual, monthly, np.full(N_PATHS, cumulative))


def _item(
    item_id: str, monthly: float, growth: GrowthSetting = FLAT, end: int | None = None
) -> SpendingItem:
    """Return a spending item."""
    return SpendingItem(item_id, item_id.title(), monthly, growth, end)


def _change(
    event_id: str,
    action: str,
    item: str,
    start: int,
    *,
    item_name: str | None = None,
    monthly_gbp: float | None = None,
    growth: GrowthSetting | None = None,
    item_end: int | None = None,
    amount_basis: str | None = "today",
    end: int | None = None,
) -> EventConfig[SpendingChangeConfig]:
    """Return a Spending change event."""
    if action == "stop":
        amount_basis = None
    return EventConfig(
        event_id,
        "spending_change",
        event_id,
        Timing(start, end),
        SpendingChangeConfig(action, item, item_name, monthly_gbp, growth, item_end, amount_basis),
    )


def _add(
    event_id: str, item: str, start: int, monthly: float, growth: GrowthSetting, **kwargs: Any
):
    """Return an add event."""
    return _change(
        event_id,
        "add",
        item,
        start,
        item_name=item.title(),
        monthly_gbp=monthly,
        growth=growth,
        **kwargs,
    )


def _household(*items: SpendingItem):
    """Return the example household with only the given spending items."""
    household = EXAMPLE[0].household
    spending = dataclasses.replace(household.spending, items=items)
    mortgage = dataclasses.replace(household.mortgage, remortgage=None)
    return dataclasses.replace(household, spending=spending, savings_pots=(), mortgage=mortgage)


def _view(events: tuple[EventConfig[Any], ...], items: tuple[SpendingItem, ...]):
    """Resolve events against the given spending items."""
    return resolve_scenario(
        events, HORIZON, "Example", ("primary",), REGISTRY, spending_items=items
    )


def _spent(
    events: tuple[EventConfig[Any], ...],
    items: tuple[SpendingItem, ...] = (),
    *,
    months: int,
    inflation=_inflation,
    draws: DrawSource | None = None,
) -> list[float]:
    """Return each month's named spending under the given inflation."""
    draws = DrawSource(1, N_PATHS) if draws is None else draws
    zero = np.zeros(N_PATHS)
    state = HouseholdState(N_PATHS, 0.0, {"primary": 0.0}, Mortgage(zero, zero, zero, zero), 0.0)
    run = SimpleNamespace(household=state, draws=draws)
    view = _view(events, items)
    timeline = Timeline(RunContext(view, N_PATHS, run), REGISTRY, _household(*items))
    spent = []
    for month in range(months):
        draws.set_month(month)
        ledger = Ledger()
        context = MonthContext(month, SimpleNamespace(ledger=ledger, inflation=inflation(month)))
        timeline.step(Phase.SPENDING, context)
        amount = channel_total(ledger.outflow, Outflow.OUTFLOW_GOALS)
        spent.append(float(amount) if np.ndim(amount) == 0 else float(np.asarray(amount)[0]))
    return spent


def _round(values: list[float]) -> list[float]:
    """Round monthly amounts to the note's two decimals."""
    return [round(value, 2) for value in values]


def test_example_does_not_use_the_event() -> None:
    """Check that the synthetic example has no Spending change."""
    for scenario in EXAMPLE:
        assert all(event.type != "spending_change" for event in scenario.events)
    assert "spending_change" in REGISTRY


def test_add_worked_examples() -> None:
    """Check the note's add, linked-margin, month-0, and start-month examples."""
    fixed = _add("car", "car", 12, 200.0, FIXED_6)
    spent = _spent((fixed,), months=24)
    assert _round(spent)[12] == 207.00
    assert _round(spent)[23] == 218.36
    assert all(amount == 0.0 for amount in spent[:12])

    linked = _add("car", "car", 12, 200.0, CPI)
    assert _round(_spent((linked,), months=13))[12] == 206.51

    margin = _add("car", "car", 12, 200.0, CPI_PLUS)
    assert _round(_spent((margin,), months=24))[23] == 214.24

    month0 = _add("car", "car", 0, 200.0, CPI)
    starting = _item("car", 200.0, CPI)
    assert _round(_spent((month0,), months=1))[0] == 200.49
    assert _round(_spent((), (starting,), months=1))[0] == 200.49

    start_month = _add("car", "car", 12, 200.0, CPI, amount_basis="start_month")
    assert _round(_spent((start_month,), months=13))[12] == 200.49


def test_growth_counts_from_the_start_month() -> None:
    """Check that earlier inflation is not counted twice in later growth."""
    event = _add("car", "car", 12, 100.0, CPI_PLUS)
    spent = _spent((event,), months=24, inflation=_piecewise)
    assert _round(spent)[23] == 113.30


def test_change_stop_end_and_restart() -> None:
    """Check change, stop, item end, restart, and a stop of a stopped item."""
    item = _item("gifts", 100.0)
    change = _change("raise", "change", "gifts", 24, monthly_gbp=300.0, growth=FIXED_5)
    spent = _spent((change,), (item,), months=36)
    assert _round(spent)[23] == 100.00
    assert _round(spent)[24] == 319.57
    assert _round(spent)[35] == 334.18

    stop = _change("halt", "stop", "gifts", 24)
    stopped = _spent((stop,), (item,), months=26)
    assert _round(stopped)[23] == 100.00
    assert all(amount == 0.0 for amount in stopped[24:])

    ended = _add("car", "car", 12, 200.0, FLAT, item_end=24, amount_basis="start_month")
    ending = _spent((ended,), months=25)
    assert all(amount == 200.0 for amount in ending[12:24])
    assert ending[24] == 0.0

    short = _item("gifts", 100.0, end=6)
    restart = _change("again", "change", "gifts", 24, monthly_gbp=120.0, growth=CPI)
    restarted = _spent((restart,), (short,), months=25)
    assert all(amount == 0.0 for amount in restarted[6:24])
    assert _round(restarted)[24] == 127.62

    idle = _change("halt", "stop", "gifts", 24)
    assert _spent((idle,), (short,), months=25) == _spent((), (short,), months=25)


def test_later_change_replaces_the_earlier_one() -> None:
    """Check a later change and stop, including when the config lists them first."""
    add = _add("car", "car", 12, 200.0, CPI)
    change = _change("cut", "change", "car", 36, monthly_gbp=100.0, growth=CPI)
    stop = _change("halt", "stop", "car", 48)
    spent = _spent((stop, change, add), months=49)
    assert _round(spent)[36] == 109.54
    assert spent[47] > 0.0
    assert spent[48] == 0.0


def test_variation_uses_the_item_draw() -> None:
    """Check that a variation draw of +0.10 scales that month's level."""

    class _Draws(DrawSource):
        def normal(self, source: str, mean: float, std: float) -> np.ndarray:
            assert source == "spending_goal:car"
            return np.full(N_PATHS, 0.10)

    varied = GrowthSetting("linked", 0.0, variation_std=0.1)
    event = _add("car", "car", 12, 200.0, varied)
    spent = _spent((event,), months=13, draws=_Draws(1, N_PATHS))
    assert _round(spent)[12] == 227.16


def test_unknown_item_and_override_removal() -> None:
    """Check that a missing item is rejected, including one an override removes."""
    stop = _change("halt", "stop", "missing", 24)
    with pytest.raises(ConfigError, match="unknown spending item 'missing'"):
        _view((stop,), ())

    first = HOUSEHOLD.scenarios[0]
    scenario = dataclasses.replace(
        first,
        overrides=(*first.overrides, Override("spending.items.gifts", None)),
        events=(_change("halt", "stop", "gifts", 24),),
    )
    resolved = resolve_scenarios(dataclasses.replace(HOUSEHOLD, scenarios=(scenario,)))[0]
    with pytest.raises(ConfigError, match="unknown spending item 'gifts'"):
        resolved.view(HORIZON)


def test_add_rejects_a_savings_pot_id() -> None:
    """Check that an add cannot reuse a savings pot id after the scenario's overrides."""
    first = HOUSEHOLD.scenarios[0]
    scenario = dataclasses.replace(
        first,
        events=(_add("pot", "savings_pot", 12, 200.0, CPI),),
    )
    resolved = resolve_scenarios(dataclasses.replace(HOUSEHOLD, scenarios=(scenario,)))[0]
    with pytest.raises(ConfigError, match="already used by a savings pot"):
        resolved.view(HORIZON)

    removed = dataclasses.replace(
        first,
        overrides=(*first.overrides, Override("savings_pots.savings_pot", None)),
        events=(_add("pot", "savings_pot", 12, 200.0, CPI),),
    )
    resolve_scenarios(dataclasses.replace(HOUSEHOLD, scenarios=(removed,)))[0].view(HORIZON)


def test_rejected_changes() -> None:
    """Check the note's other validation rules."""
    item = _item("gifts", 100.0)
    add = _add("car", "gifts", 12, 200.0, CPI)
    with pytest.raises(ConfigError, match="already used"):
        _view((add,), (item,))

    early = _change("cut", "change", "car", 6, monthly_gbp=100.0, growth=CPI)
    later_add = _add("car", "car", 12, 200.0, CPI)
    with pytest.raises(ConfigError, match="starts before the add"):
        _view((early, later_add), ())

    first = _change("a", "stop", "gifts", 24)
    second = _change("b", "stop", "gifts", 24)
    with pytest.raises(ConfigError, match="same month"):
        _view((first, second), (item,))

    bad_end = _add("car", "car", 12, 200.0, CPI, item_end=12)
    with pytest.raises(ConfigError, match="must be after the start month"):
        _view((bad_end,), ())

    ended = _change("halt", "stop", "gifts", 24, end=36)
    with pytest.raises(ConfigError, match="timing.end"):
        _view((ended,), (item,))

    unused = _change("halt", "stop", "gifts", 24, monthly_gbp=10.0)
    with pytest.raises(ConfigError, match="config.monthly_gbp"):
        _view((unused,), (item,))


def test_amount_basis_load_and_export() -> None:
    """Check the omitted basis, a stop's unset basis, and export."""
    raw = event_household_to_mapping(HOUSEHOLD)
    raw["shared_events"].append(
        {
            "id": "car_costs",
            "type": "spending_change",
            "name": "Car costs",
            "timing": {"start": 36, "end": None},
            "config": {
                "action": "add",
                "item": "car",
                "item_name": "Car",
                "monthly_gbp": 200.0,
                "growth": {"mode": "linked", "driver": "cpi", "rate": 0.0},
            },
        }
    )
    raw["shared_events"].append(
        {
            "id": "stop_gifts",
            "type": "spending_change",
            "name": "Stop gifts",
            "timing": {"start": 24, "end": None},
            "config": {"action": "stop", "item": "gifts"},
        }
    )
    loaded = event_household_from_mapping(raw, SCHEMA)
    add = next(event for event in loaded.shared_events if event.id == "car_costs")
    stop = next(event for event in loaded.shared_events if event.id == "stop_gifts")
    assert add.config.amount_basis is None
    assert stop.config.amount_basis is None
    written = event_household_to_mapping(loaded)
    added = next(event for event in written["shared_events"] if event["id"] == "car_costs")
    stopped = next(event for event in written["shared_events"] if event["id"] == "stop_gifts")
    assert added["config"]["amount_basis"] == "start_month"
    assert "amount_basis" not in stopped["config"]
    resolve_scenarios(loaded)[0].view(HORIZON)


def test_start_after_the_horizon_has_no_effect() -> None:
    """Check that a Spending change after the simulation does not change spending."""
    item = _item("gifts", 80.0)
    plain = _spent((), (item,), months=12)
    later = _spent((_change("halt", "stop", "gifts", 36),), (item,), months=12)
    assert later == plain
