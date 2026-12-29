"""Today's-money tags, illustrative start-month figures, and fixed-amount notes."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np
from nicegui import ui

from app.edits import value_at
from app.fits import engine_fits
from app.inputs.fields import field_def
from app.inputs.form import month_label
from app.inputs.growth import DRIVER_PAGES
from app.style import text
from household_planner.calendar import MONTHS_PER_YEAR, Calendar
from household_planner.config import MarketPriors
from household_planner.fits import SavedFit
from household_planner.growth import carry_forward
from household_planner.macro import Inflation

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
BASIS_NOTE = "One basis covers every amount this event enters in today's money."


def _monthly(annual: np.ndarray | float) -> np.ndarray | float:
    """Return the monthly rate that compounds to `annual`."""
    return (1.0 + annual) ** (1.0 / MONTHS_PER_YEAR) - 1.0


def _compound(annual: np.ndarray, months: int) -> np.ndarray | None:
    """Return the CPI index after `months`, or `None` if a rate cannot compound."""
    if months <= 0:
        return np.ones(annual.shape[1] if annual.ndim == 2 else 1)
    if annual.shape[0] < months or np.any(annual[:months] <= -1.0):
        return None
    monthly = _monthly(annual[:months])
    return np.prod(1.0 + monthly, axis=0)


def _fixed_annual(market: MarketPriors, months: int) -> np.ndarray:
    """Return the clipped fixed CPI path for each of `months`."""
    rates = []
    last = len(market.cpi_path) - 1
    for month in range(months):
        year = min(month // MONTHS_PER_YEAR, last)
        rates.append(float(np.clip(market.cpi_path[year], *market.cpi_bounds)))
    return np.asarray(rates, dtype=float)[:, None]


def _fitted_annual(fit: SavedFit, months: int) -> np.ndarray | None:
    """Return each draw's expected yearly CPI, held across the months of that year."""
    try:
        mean = np.asarray(fit.draws["mean"], dtype=float)
        persistence = np.asarray(fit.draws["persistence"], dtype=float)
        current = np.full(mean.shape, float(fit.initial_state["cpi"]))
    except (KeyError, TypeError, ValueError):
        return None
    years = max(1, -(-months // MONTHS_PER_YEAR)) if months else 0
    yearly = np.empty((years, mean.size))
    for year in range(years):
        current = mean + persistence * (current - mean)
        yearly[year] = current
    if months == 0:
        return np.empty((0, mean.size))
    index = np.minimum(np.arange(months) // MONTHS_PER_YEAR, years - 1)
    return yearly[index]


def typical_factor(market: MarketPriors, start: int, fit: SavedFit | None = None) -> float | None:
    """Return the typical CPI factor that carries today's money to `start`.

    With fixed assumptions the factor compounds the clipped CPI path. With a saved CPI fit
    it is the median of each draw's expected path, without shocks. The factor is 1 at month 0.
    """
    if start <= 0:
        return 1.0
    annual = _fixed_annual(market, start) if fit is None else _fitted_annual(fit, start)
    if annual is None:
        return None
    factors = _compound(np.asarray(annual, dtype=float), start)
    if factors is None or factors.size == 0 or not np.all(np.isfinite(factors)):
        return None
    return float(np.median(factors))


def illustrative_amount(amount: float, factor: float) -> float:
    """Scale an amount in today's money by a typical carry-forward factor."""
    inflation = Inflation(
        annual=np.array([0.0]),
        monthly=np.array([0.0]),
        cumulative=np.array([factor]),
    )
    return float(carry_forward(amount, inflation)[0])


def run_cpi_fit(shell: Shell) -> SavedFit | None:
    """Return the CPI fit of the current app state, if the run will use saved inflation."""
    state = shell.state
    used = engine_fits(state.fits.used)
    if "cpi" not in used:
        return None
    return used["cpi"]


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
    factor = None
    month = ""
    if today and start is not None:
        month = month_label(calendar.month_at(start))
        factor = typical_factor(state.config.market, start, run_cpi_fit(shell))
    for path, control in form._controls.items():
        try:
            owner = value_at(form.value, path[:-1]) if path[:-1] else form.value
            definition = field_def(owner, str(path[-1]))
        except (AttributeError, IndexError, KeyError, TypeError):
            definition = control.definition
        if definition.fixed_figure:
            _add_note(control, FIXED_NOTE, f"fixed:{'.'.join(map(str, path))}")
            continue
        if not today or not definition.today or not control.element.visible:
            continue
        label = next(iter(control.element))
        with label:
            tag = text(TODAY_TAG, "hp-today-tag", "span")
        tag.mark(f"today:{'.'.join(map(str, path))}")
        amount = _shown_amount(value_at(form.value, path))
        if factor is None or start is None or start <= 0 or amount is None:
            continue
        figure = illustrative_amount(amount, factor)
        _add_note(
            control,
            f"About {_money(figure, definition.unit)} in {month} with typical inflation.",
            f"figure:{'.'.join(map(str, path))}",
        )
    basis = form._controls.get(("config", "amount_basis"))
    if basis is not None and basis.element.visible:
        _add_note(basis, BASIS_NOTE, "amount-basis-note")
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
