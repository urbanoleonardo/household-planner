"""Editing of the household and market inputs in Shared setup."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Any, cast
from weakref import WeakKeyDictionary

from nicegui import ui

from app.edits import Path, edited_paths, replace_at, value_at
from app.inputs.fields import ESTATE_RPI, HOUSING_MARKET, JOB_DEPENDENTS, FieldDef, Kind
from app.inputs.form import Form, month_label
from app.inputs.mixes import MixForm, can_hedge
from app.style import box, button, text
from household_planner.calendar import Calendar
from household_planner.config import (
    ConfigSet,
    MarketPriors,
    MemberConfig,
    SavingsPot,
    SpendingItem,
)
from household_planner.events.housing import NewHomeConfig
from household_planner.events.job import JobConfig

if TYPE_CHECKING:
    from app.layout import Shell

ESTATE_NOTE = "Turn the estate charge on to include it in ordinary spending."
ADVANCED = "Market assumptions (advanced)"
MARKET_NOTE = (
    "Settings used by every scenario. Inflation, investment returns, interest rates, and "
    "house prices come from the fitted models in Models."
)
MARKET_GROUP_NOTES = {
    ESTATE_RPI: "Used only when the estate charge is on and rises with RPI.",
    HOUSING_MARKET: (
        "The mortgage rate limits apply only to a New home in the stress cases that replay "
        "a market downturn or high inflation."
    ),
}

CSS = """
.hp-banner.hp-stale {
  background: #fff4dc; color: #8a5a00; flex-direction: row; align-items: center;
  justify-content: space-between; flex-wrap: wrap;
}
.hp-results.hp-dim > * { opacity: .55; }
.hp-inputs-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.hp-field.hp-edited { background: #fff4dc; box-shadow: 0 0 0 5px #fff4dc; border-radius: 4px; }
.hp button.hp-reset, .hp button.hp-clear {
  align-self: flex-start; border: 0; background: none; font-weight: 600;
  font-size: 13px; padding: 4px 6px; min-height: 32px; cursor: pointer; text-decoration: underline;
}
.hp button.hp-reset { color: #8a5a00; }
.hp button.hp-clear { color: var(--muted); }
.hp-count {
  margin-left: 8px; font-size: 12px; font-weight: 600; padding: 1px 8px; border-radius: 99px;
  background: #fff4dc; color: #8a5a00; white-space: nowrap;
}
.hp-count:empty { display: none; }
.hp-note {
  grid-column: 1 / -1; background: var(--soft); color: var(--muted); border-radius: 6px;
  padding: 8px 10px; font-size: 13px;
}
.hp-advanced > summary { display: list-item; list-style: disclosure-closed inside; padding: 10px 12px; font-weight: 650; cursor: pointer; min-height: 40px; }
.hp-advanced[open] > summary { list-style-type: disclosure-open; }
.hp-advanced { border: 1px solid var(--line); border-radius: 9px; }
.hp-advanced-body { display: flex; flex-direction: column; gap: 10px; padding: 0 10px 10px; }
.hp-form input { font-variant-numeric: tabular-nums; }
.hp-label { cursor: pointer; }
@media (max-width: 860px) {
  .hp-banner.hp-stale { flex-wrap: nowrap; padding: 6px 12px; font-size: 13px; line-height: 1.3; }
  .hp-banner.hp-stale .hp-btn { flex: none; padding: 6px 10px; }
  .hp button.hp-reset, .hp button.hp-clear { min-height: 40px; }
  .hp-form .q-field__native, .hp-form .q-field__input { font-size: 16px; }
  .q-menu .q-item { min-height: 40px; }
  html { scroll-padding-top: 140px; scroll-padding-bottom: 90px; }
}
"""

_FOCUS_INPUT = (
    "(e) => { const t = e.currentTarget.parentElement.querySelector('input, .q-checkbox');"
    " if (t) t.focus(); }"
)
_IS_OPEN = "(e) => emit(e.currentTarget.open)"
KEEP_IN_PLACE = """
(() => {
  const banner = document.querySelector('.hp-banner');
  if (!banner || banner.dataset.keep) return;
  banner.dataset.keep = '1';
  let field = null, top = 0;
  const remember = () => {
    field = document.activeElement?.closest('.hp-field') || null;
    if (field) top = field.getBoundingClientRect().top;
  };
  for (const type of ['focusin', 'input', 'scroll']) document.addEventListener(type, remember, true);
  new MutationObserver(() => {
    if (!field?.isConnected || !field.contains(document.activeElement)) return;
    const change = field.getBoundingClientRect().top - top;
    if (change) window.scrollBy(0, change);
    remember();
  }).observe(banner, {childList: true});
})()
"""


def _count_label(count: int) -> str:
    """Return the edit count shown in a section header."""
    if count == 0:
        return ""
    return f"{count} edit" if count == 1 else f"{count} edits"


def _toggle(element: ui.element, enabled: bool) -> None:
    """Enable or disable a button while keeping its place."""
    if enabled:
        element.props(remove="disabled")
    else:
        element.props("disabled")


def _remember(shell: Shell, key: str, details: ui.element, default: bool) -> None:
    """Keep a section open or closed across redraws."""
    sections = shell.state.open_sections
    if sections.get(key, default):
        details.props("open")
    else:
        details.props(remove="open")
    details.on("toggle", lambda e: sections.__setitem__(key, bool(e.args)), js_handler=_IS_OPEN)


FORMS: WeakKeyDictionary[Any, list[EditableForm]] = WeakKeyDictionary()
ON_RESET_ALL: WeakKeyDictionary[Any, Callable[[], None]] = WeakKeyDictionary()
"""Called for a shell before Reset all edits redraws the inputs."""
"""The edit forms drawn for each shell, including ones since removed."""


class EditableForm(MixForm):
    """A form that highlights edited fields and offers Reset for each."""

    def __init__(
        self,
        shell: Shell,
        key: str,
        baseline: Any,
        value: Any,
        calendar: Calendar,
        on_change: Callable[[Any], None],
        notes: dict[str, str] | None = None,
        summaries: dict[str, str] | None = None,
        **options: Any,
    ) -> None:
        self._baseline = baseline
        self._resets: dict[Path, ui.label] = {}
        self._counts: dict[str, ui.label] = {}
        self._notify = on_change
        self._start_growth(shell)
        super().__init__(value, calendar, on_change=self._changed, summaries=summaries, **options)
        for name, (details, _) in self._group_elements.items():
            summary, body = list(details)
            with summary:
                self._counts[name] = text("", "hp-count", "span")
            if notes and name in notes:
                with body:
                    text(notes[name], "hp-note").move(body, 0)
            _remember(shell, f"{key}.{name}", details, "open" in details.props)
        self.edit_count = 0
        self.key = key
        self.shell = shell
        self.on_display: Callable[[Path, Any], None] | None = None
        self._mark_edits()
        FORMS.setdefault(shell, []).append(self)

    def _render_field(self, path: Path, definition: FieldDef, label: str) -> Any:
        if self._slot(path) is not None:
            return self._render_growth(path, definition, label)
        if self._mix_default(path) is not None:
            return self._render_mix(path, definition, label)
        if self._is_area(path):
            return self._render_home(path, definition)
        control = self._plain_field(path, definition, label)
        if self._panel_of(path) is not None and path[-1] in ("mode", "variation_std"):
            control.element.classes("hp-wide")
        if self._is_bonus(path):
            with control.element:
                note = text("When off, the bonus is paid at its target each year.", "hp-muted")
            note.move(control.element, 2)
        return control

    def _plain_field(self, path: Path, definition: FieldDef, label: str) -> Any:
        control = Form._render_field(self, path, definition, label)
        head, widget, *_ = list(control.element)
        head.on("click", js_handler=_FOCUS_INPUT)
        unsigned = definition.above is not None or (
            definition.low is not None and definition.low >= 0
        )
        if (
            isinstance(widget, ui.input)
            and definition.kind in (Kind.NUMBER, Kind.RATE)
            and unsigned
        ):
            widget.props("inputmode=decimal")
        if isinstance(widget, ui.input) and definition.kind is Kind.MONTH:
            owner = value_at(self.value, path[:-1]) if path[:-1] else self.value
            if isinstance(owner, SpendingItem | SavingsPot) and path[-1] == "end":
                widget.props('placeholder="Until the end"')
            if isinstance(owner, SavingsPot) and path[-1] == "start":
                widget.props('placeholder="From the start"')
        if (
            isinstance(widget, ui.input)
            and path[-1] == "max_loan_to_income"
            and isinstance(value_at(self.value, path[:-1]), NewHomeConfig)
        ):
            widget.props('placeholder="No limit"')
        if definition.hint:
            with control.element:
                note = text(definition.hint, "hp-muted")
            note.mark(f"hint:{'.'.join(map(str, path))}")
            note.move(control.element, 2)
        if self._has_month_hint(path):
            hint = self._month_hint(path, value_at(self.value, path)) or ""
            with control.element:
                control.hint = text(hint, "hp-muted")
                control.hint.mark(f"hint:{'.'.join(map(str, path))}")
                control.hint.set_visibility(bool(hint))
        with control.element:
            reset = button("Reset", partial(self.reset, path)).classes(replace="hp-reset")
            reset.props["aria-label"] = f"Reset {label}"
            reset.mark(f"reset:{'.'.join(map(str, path))}")
        self._resets[path] = reset
        return control

    def _applies(self, path: Path) -> bool:
        owner = value_at(self.value, path[:-1])
        if owner is None:
            return False
        if path == ("fixed_bills_cpi_multiplier",) and isinstance(owner, MarketPriors):
            config = self.shell.state.config
            if config is not None and config.household.household.spending.fixed_bills_growth:
                return False
        if isinstance(owner, MemberConfig) and path[-1] == "id":
            return False
        if path[-1] == "hedged" and self._mix_of(path) is not None:
            return can_hedge(cast(Any, owner).index)
        return super()._applies(path)

    def _check(self, control: Any, value: Any) -> None:
        if (
            control.definition.kind is Kind.TEXT
            and not self._is_area(control.path)
            and not control.definition.optional
            and not str(value or "").strip()
        ):
            self._flag(control, "Enter a value.")
            return
        super()._check(control, value)

    def _settle(self, path: Path, value: Any) -> Any:
        """Return the value a field that no longer applies should hold."""
        if self._panel_of(path) is not None or self._mix_of(path) is not None:
            return value
        owner = value_at(self.value, path[:-1])
        if isinstance(owner, JobConfig):
            for main, names in JOB_DEPENDENTS.items():
                if path[-1] in names and getattr(owner, main) is None:
                    return None
        return value_at(self._baseline, path)

    def _changed(self, value: Any) -> None:
        self._sync_growth()
        self._sync_mixes()
        for path, control in self._controls.items():
            if self._applies(path):
                continue
            current = value_at(self.value, path)
            settled = self._settle(path, current)
            if settled != current:
                self.value = replace_at(self.value, path, settled)
                self._check(control, settled)
                self._display(path, settled)
        self._sync_growth()
        self._refresh_month_hints()
        self._mark_edits()
        self._notify(self.value)

    def _has_month_hint(self, path: Path) -> bool:
        """Return whether a Stops or Starts field shows a month hint."""
        if not path or path[-1] not in ("start", "end"):
            return False
        owner = value_at(self.value, path[:-1]) if path[:-1] else self.value
        if path[-1] == "end" and isinstance(owner, SpendingItem | SavingsPot):
            return True
        return path[-1] == "start" and isinstance(owner, SavingsPot)

    def _month_hint(self, path: Path, value: Any) -> str | None:
        """Return the visible empty-month or last-active-month hint, if this field has one."""
        if not self._has_month_hint(path):
            return None
        owner = value_at(self.value, path[:-1]) if path[:-1] else self.value
        if path[-1] == "end" and isinstance(owner, SpendingItem | SavingsPot):
            if value is None:
                return "Until the end"
            last = month_label(self._calendar.month_at(int(value) - 1))
            return f"Last active month: {last}."
        if path[-1] == "start" and isinstance(owner, SavingsPot) and value is None:
            return "From the start"
        return None

    def _refresh_month_hints(self) -> None:
        """Update Stops and Starts hints after an edit."""
        for path, control in self._controls.items():
            if not self._has_month_hint(path) or control.hint is None:
                continue
            hint = self._month_hint(path, value_at(self.value, path)) or ""
            control.hint.set_text(hint)
            control.hint.set_visibility(bool(hint))

    def _mark_edits(self) -> None:
        """Highlight edited fields and update the section counts."""
        edited = {
            path
            for path in edited_paths(self._baseline, self.value)
            if self._applies(path) and not self._follows_mode(path)
        }
        if hasattr(self.value, "spending"):
            edited |= _entry_field_edits(self._baseline, self.value, ("spending", "items"))
            edited |= _entry_field_edits(self._baseline, self.value, ("savings_pots",))
        self.edit_count = len(edited)
        for path, control in self._controls.items():
            is_edited = path in edited
            self._resets[path].set_visibility(is_edited)
            if is_edited:
                control.element.classes("hp-edited")
            else:
                control.element.classes(remove="hp-edited")
        for name, (_, controls) in self._group_elements.items():
            count = sum(control.path in edited for control in controls)
            if name == "Monthly spending":
                count += _list_changed(self._baseline, self.value, ("spending", "items"))
            if name == "Emergency fund and savings pots":
                count += _list_changed(self._baseline, self.value, ("savings_pots",))
            self._counts[name].set_text(_count_label(count))

    def reset(self, path: Path) -> None:
        """Restore one field to its loaded value."""
        loaded = _loaded_path(self._baseline, self.value, path)
        value = value_at(self._baseline, loaded)
        panel = self._panel_of(path)
        if panel is not None and (path[-1] == "mode" or self._follows_mode(path)):
            panel.choose(value_at(self._baseline, (*loaded[:-1], "mode")))
            self.shell.refresh_banner()
            return
        if self.on_display is not None:
            self.on_display(path, value)
        self.edit(path, value)
        self._display(path, value)
        self.shell.refresh_banner()

    def _display(self, path: Path, value: Any) -> None:
        """Show a value in a field's control."""
        control = self._controls[path]
        if self.on_display is not None:
            self.on_display(path, value)
        if self._show_growth(path, value) or self._show_mix(path):
            return
        widget = list(control.element)[1]
        if isinstance(widget, ui.input):
            kind = self._kind(control.definition)
            shown = "" if value is None else self._show(control.definition, kind, value)
            widget.set_value(shown)
        elif isinstance(widget, ui.select | ui.checkbox):
            widget.set_value(value)


def _set_household(config: ConfigSet, household: Any) -> ConfigSet:
    return replace(config, household=replace(config.household, household=household))


def _set_market(config: ConfigSet, market: Any) -> ConfigSet:
    return replace(config, market=market)


def _money(value: float) -> str:
    return f"£{value:,.0f}"


def _list_changed(baseline: Any, current: Any, path: Path) -> int:
    """Return 1 when a list of entries was added to, removed from, or replaced."""
    loaded = tuple(entry.id for entry in value_at(baseline, path))
    now = tuple(entry.id for entry in value_at(current, path))
    return int(loaded != now)


def _loaded_path(baseline: Any, current: Any, path: Path) -> Path:
    """Map an item or pot field back to its loaded index, matching by id."""
    if not hasattr(current, "spending"):
        return path
    for prefix in (("spending", "items"), ("savings_pots",)):
        if path[: len(prefix)] != prefix or len(path) <= len(prefix):
            continue
        index = path[len(prefix)]
        if not isinstance(index, int):
            continue
        entry = value_at(current, (*prefix, index))
        loaded = value_at(baseline, prefix)
        match = next((i for i, item in enumerate(loaded) if item.id == entry.id), None)
        if match is None:
            return path
        return (*prefix, match, *path[len(prefix) + 1 :])
    return path


def _entry_field_edits(baseline: Any, current: Any, path: Path) -> set[Path]:
    """Return edited fields of entries that still exist after the list changed."""
    loaded = {entry.id: entry for entry in value_at(baseline, path)}
    found: set[Path] = set()
    for index, entry in enumerate(value_at(current, path)):
        previous = loaded.get(entry.id)
        if previous is None:
            continue
        for item in edited_paths(previous, entry):
            found.add((*path, index, *item))
    return found


def setup_summaries(household: Any, calendar: Calendar) -> dict[str, str]:
    """Return the one-line summary of each Starting setup section."""
    from household_planner.jurisdictions import COUNTRY_NAMES

    people = len(household.members)
    jobs = sum(member.current_job is not None for member in household.members)
    home = household.mortgage
    remortgage = None if home is None else home.remortgage
    until = (
        f" · fixed until {month_label(calendar.month_at(remortgage.fixed_until))}"
        if remortgage is not None
        else ""
    )
    if household.rent is not None:
        housing = {"Rent": f"{_money(household.rent.monthly_gbp)} a month"}
    elif home is not None:
        housing = {
            "Current home and mortgage": (
                f"{_money(home.current_balance_gbp)} mortgage at {home.initial_rate * 100:.2f}%"
                f"{until}"
            )
        }
    else:
        housing = {}
    monthly = (
        household.spending.living_monthly_gbp
        + household.spending.fixed_bills_monthly_gbp
        + household.spending.discretionary_monthly_gbp
        + sum(item.monthly_gbp for item in household.spending.items)
    )
    items = len(household.spending.items)
    pots = len(household.savings_pots)
    return {
        "Country": COUNTRY_NAMES.get(household.country, household.country),
        "People and current jobs": (
            f"{people} {'person' if people == 1 else 'people'} · "
            f"{jobs} current job{'s' if jobs != 1 else ''}"
        ),
        **housing,
        "Monthly spending": (
            f"{_money(monthly)} a month · {items} spending item{'s' if items != 1 else ''}"
        ),
        "Emergency fund and savings pots": (
            f"{_money(household.emergency_fund.initial_target_gbp)} target · "
            f"{pots} savings pot{'s' if pots != 1 else ''}"
        ),
        "Starting balances": (
            f"{_money(household.starting_balances.cash_gbp)} cash · "
            f"{_money(household.starting_balances.isa_gbp)} ISA"
        ),
        "Estate charge": (
            f"{_money(household.estate_charge.initial_monthly_gbp)} a month"
            if household.estate_charge.enabled
            else "Off"
        ),
    }


def market_summary(market: Any) -> str:
    """Return the Market assumptions header summary."""
    return f"£{market.usd_to_gbp:.2f} per US$"


def render(shell: Shell) -> None:
    """Draw the household and market inputs of Shared setup."""
    state = shell.state
    config, baseline = state.config, state.baseline
    if config is None or baseline is None:
        return

    def reset_all() -> None:
        ON_RESET_ALL.get(shell, lambda: None)()
        from app.inputs.mixes import clear_home_switches

        clear_home_switches(shell)
        state.reset_edits()
        state.error = None
        shell.refresh_inputs()
        shell.refresh_banner()

    from app.inputs import job

    if state.selected is None and job.render_open(shell):
        return

    with box("hp-inputs-head") as head:
        text("Starting setup" if state.selected is None else "Inputs edited", tag="h3")
        reset = button("Reset all edits", reset_all).mark("reset-all")
    _toggle(reset, state.edited)
    if state.selected is not None:
        head.set_visibility(state.edited)
        return

    calendar = Calendar(state.period.start)
    text(
        "Describe the household as it is today. Use life events for what changes later.", "hp-muted"
    )

    def update(value: Any) -> None:
        if state.config is None:
            return
        state.config = _set_household(state.config, value)
        state.error = None
        household_form = next(form for form in reversed(FORMS[shell]) if form.key == "household")
        market_form = next((form for form in reversed(FORMS[shell]) if form.key == "market"), None)
        if market_form is not None:
            market_form._refresh_visibility()
            multiplier = ("fixed_bills_cpi_multiplier",)
            loaded = value_at(market_form._baseline, multiplier)
            if (
                not market_form._applies(multiplier)
                and value_at(market_form.value, multiplier) != loaded
            ):
                market_form.reset(multiplier)
        for name, summary in setup_summaries(
            state.config.household.household, Calendar(state.period.start)
        ).items():
            label = household_form._summary_labels.get(name)
            if label is not None:
                label.set_text(summary)
        from app.inputs.entries import refresh

        refresh(
            household_form,
            state.config.household.household,
            Calendar(state.period.start),
        )
        _toggle(reset, state.edited)
        shell.refresh_banner()

    form = EditableForm(
        shell,
        "household",
        baseline.household.household,
        config.household.household,
        calendar,
        update,
        notes={
            "Estate charge": ESTATE_NOTE,
            **(
                {
                    "Rent": "Rent follows inflation. It stops in the month the household buys a new home."
                }
                if config.household.household.rent is not None
                else {}
            ),
        },
        summaries=setup_summaries(config.household.household, calendar),
    )
    job.attach_rows(shell, form)
    from app.inputs import entries
    from app.inputs.mixes import attach_home

    attach_home(shell, form)
    entries.attach(shell, form)
    ui.run_javascript(KEEP_IN_PLACE)


def render_market(shell: Shell) -> None:
    """Draw Market assumptions after the simulation period."""
    state = shell.state
    config, baseline = state.config, state.baseline
    if config is None or baseline is None or state.selected is not None:
        return
    calendar = Calendar(state.period.start)

    def update(value: Any) -> None:
        if state.config is None:
            return
        state.config = _set_market(state.config, value)
        state.error = None
        advanced_count.set_text(_count_label(market.edit_count))
        market_note.set_text(market_summary(state.config.market))
        reset = next(
            (
                element
                for element in shell.inputs.descendants()
                if "reset-all" in getattr(element, "_markers", ())
            ),
            None,
        )
        if reset is not None:
            _toggle(reset, state.edited)
        shell.refresh_banner()

    with box("hp-advanced", "details") as advanced:
        with text(ADVANCED, tag="summary"):
            market_note = text(market_summary(config.market), "hp-summary", "span")
            advanced_count = text("", "hp-count", "span")
        with box("hp-advanced-body"):
            text(MARKET_NOTE, "hp-muted")
            market = EditableForm(
                shell,
                "market",
                baseline.market,
                config.market,
                calendar,
                update,
                notes=MARKET_GROUP_NOTES,
            )
    advanced_count.set_text(_count_label(market.edit_count))
    _remember(shell, "advanced", advanced, False)
