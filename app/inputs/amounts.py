"""Today's-money tags, illustrative start-month figures, and fixed-amount notes."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from nicegui import ui

from app.edits import value_at
from app.fits import engine_fits
from app.inputs.fields import field_def
from app.inputs.form import month_label
from app.inputs.growth import DRIVER_PAGES
from app.style import text
from household_planner.calendar import Calendar
from household_planner.events.housing import NewHomeConfig
from household_planner.fits import SavedFit
from household_planner.growth import typical_carry_forward_factor
from household_planner.house_prices import (
    DEFAULT_AREA,
    DEFAULT_PROPERTY_TYPE,
    driver_id,
    typical_house_price_index,
)
from household_planner.jurisdictions import JURISDICTIONS, load_jurisdiction

if TYPE_CHECKING:
    from app.inputs.household import EditableForm
    from app.layout import Shell

CSS = """
.hp-today-tag {
  margin-left: 6px; font-size: 11px; font-weight: 600; color: var(--accent);
  background: var(--accent-soft); border-radius: 99px; padding: 0 7px; white-space: nowrap;
}
.hp-amount-note { color: var(--muted); font-size: 13px; overflow-wrap: anywhere; }
.hp-amount-note button {
  border: 0; background: none; color: var(--accent); font: inherit; font-weight: 600;
  text-decoration: underline; cursor: pointer; padding: 0; min-height: 32px;
}
.hp-future-note {
  background: var(--accent-soft); color: var(--accent); border-radius: 8px;
  padding: 9px 12px; font-size: 13px;
}
.hp-future-note button {
  border: 0; background: none; color: inherit; font: inherit; font-weight: 650;
  text-decoration: underline; cursor: pointer; padding: 0; min-height: 32px;
}
@media (max-width: 860px) {
  .hp-amount-note button, .hp-future-note button { min-height: 40px; }
}
"""

TODAY_TAG = "today's money"
FIXED_NOTE = "Stays at the figure entered and is not raised with inflation."
TODAY_BASIS_NOTE = (
    "These amounts are in today's money. One basis covers every amount this event enters."
)
START_BASIS_NOTE = (
    "These amounts are in the money of the start month. "
    "One basis covers every amount this event enters."
)


def run_cpi_fit(shell: Shell) -> SavedFit | None:
    """Return the CPI fit of the current app state, if the run will use saved inflation."""
    state = shell.state
    used = engine_fits(state.fits.used)
    if "cpi" not in used:
        return None
    return used["cpi"]


def _house_price_index(shell: Shell, cpi: SavedFit, month: int) -> float | None:
    """Return the typical house price index the current home's series gives in `month`."""
    state = shell.state
    assert state.config is not None
    home = state.config.household.household.mortgage
    area = getattr(home, "area", None) or DEFAULT_AREA
    kind = getattr(home, "property_type", None) or DEFAULT_PROPERTY_TYPE
    houses = engine_fits(state.fits.used).get(driver_id(area, kind))
    return None if houses is None else typical_house_price_index(cpi, houses, month)


def _shown_amount(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if value < 0:
        return None
    return float(value)


def _money(value: float, unit: str) -> str:
    rounded = f"{round(value):,}"
    return f"US${rounded}" if unit.startswith("US$") else f"£{rounded}"


def future_note(month: str) -> str:
    """Return the note that explains amounts entered in today's money."""
    return (
        f"Amounts marked {TODAY_TAG} are entered at today's prices. "
        f"Inflation carries them forward to {month}, and from there they follow their own growth."
    )


def support_note(country: str) -> str:
    """Return when childcare support is paid under a country's rules."""
    limit = "the country's income limit"
    if country in JURISDICTIONS:
        limit = f"£{load_jurisdiction(country).childcare_income_limit:,.0f}"
    return (
        "Taken off the fee in months when every adult has a job, including on parental leave, "
        f"and each adult's income is at most {limit} a year. Income is salary after pension "
        "contributions, plus bonuses and share awards so far that year. Enter fees before "
        "this support is taken off."
    )


def _clear(form: EditableForm) -> None:
    for control in form._controls.values():
        label = next(iter(control.element), None)
        if label is not None:
            for child in list(label):
                if "hp-today-tag" in getattr(child, "classes", ()):
                    child.delete()
        for child in list(control.element):
            if "hp-amount-note" in getattr(child, "classes", ()):
                child.delete()
    group = form._group_elements.get("Job")
    slot = None if group is None else group[0].parent_slot
    holder = None if slot is None else slot.parent
    if holder is not None:
        for child in list(holder):
            if "hp-future-note" in getattr(child, "classes", ()):
                child.delete()


def _add_note(control: Any, message: str, marker: str) -> None:
    with control.element:
        note = text(message, "hp-amount-note")
    note.mark(marker)
    problem = control.problem
    note.move(control.element, list(control.element).index(problem))


def decorate(
    shell: Shell,
    form: EditableForm,
    *,
    start: int | None,
    calendar: Calendar,
    today: bool,
) -> None:
    """Add today's-money tags, illustrative figures, and fixed-amount notes to a form."""
    ui.add_css(CSS)
    _clear(form)
    state = shell.state
    if state.config is None:
        return
    factor = 1.0
    month = ""
    fit = run_cpi_fit(shell)
    if today and start is not None and fit is not None:
        month = month_label(calendar.month_at(start))
        factor = typical_carry_forward_factor(state.config.market, start, fit)
    for path, control in form._controls.items():
        try:
            owner = value_at(form.value, path[:-1]) if path[:-1] else form.value
            definition = field_def(owner, str(path[-1]))
        except (AttributeError, IndexError, KeyError, TypeError):
            definition = control.definition
        if definition.fixed_figure:
            if path == ("config", "childcare_support_monthly_gbp"):
                country = state.config.household.household.country
                _add_note(control, support_note(country), "support-note")
            _add_note(control, FIXED_NOTE, f"fixed:{'.'.join(map(str, path))}")
            continue
        if not today or not definition.today or not control.element.visible:
            continue
        label = next(iter(control.element))
        with label:
            tag = text(TODAY_TAG, "hp-today-tag", "span")
        tag.mark(f"today:{'.'.join(map(str, path))}")
        amount = _shown_amount(value_at(form.value, path))
        if start is None or start <= 0 or amount is None:
            continue
        figure, driver = amount * factor, "inflation"
        if path == ("config", "price_gbp") and isinstance(form.value.config, NewHomeConfig):
            index = None if fit is None else _house_price_index(shell, fit, start)
            if index is None:
                continue
            figure, driver = amount * index, "house price growth"
        _add_note(
            control,
            f"About {_money(figure, definition.unit)} in {month} with typical {driver}.",
            f"figure:{'.'.join(map(str, path))}",
        )
    basis = form._controls.get(("config", "amount_basis"))
    if basis is not None and basis.element.visible:
        chosen = value_at(form.value, ("config", "amount_basis"))
        note = TODAY_BASIS_NOTE if chosen == "today" else START_BASIS_NOTE
        _add_note(basis, note, "amount-basis-note")
    if today and start is not None and form._group_elements.get("Job") is not None:
        group = form._group_elements["Job"][0]
        slot = group.parent_slot
        parent = slot.parent if slot is not None else None
        if parent is None:
            return
        with parent:
            note = text("", "hp-future-note")
            note.mark("future-note")
            with note:
                text(future_note(month or month_label(calendar.month_at(0))))
                if "cpi" in DRIVER_PAGES:
                    link = text("How this is modeled", tag="button")
                    link.on("click", lambda: DRIVER_PAGES["cpi"](shell)).mark("future-modeled")
        note.move(parent, list(parent).index(group))
