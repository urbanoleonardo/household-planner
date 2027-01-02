"""Controls for fixed or driver-linked growth and optional personal variation."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Any, cast

from nicegui import ui

from app import results
from app.edits import Path, replace_at, value_at
from app.fits import engine_fits
from app.inputs.fields import (
    FIELDS,
    FLAT_WITH_GROWTH,
    MARGIN_LABEL,
    OTHER_GROUP,
    VARIATION_NOTE,
    FieldDef,
    Kind,
    bonus_varies,
    field_def,
    limit_problem,
)
from app.inputs.form import Form
from app.style import box, button, text
from household_planner.calendar import MONTHS_PER_YEAR
from household_planner.config import (
    ConfigSet,
    GrowthSetting,
    MarketPriors,
    SavingsPot,
    SpendingConfig,
    SpendingItem,
)
from household_planner.events.child import ChildConfig
from household_planner.events.job import JobConfig
from household_planner.events.spending_change import SpendingChangeConfig
from household_planner.fits import SavedFit
from household_planner.growth import typical_carry_forward_factor

if TYPE_CHECKING:
    from app.inputs.household import EditableForm
    from app.layout import Shell

CSS = """
.hp-growth {
  grid-column: 1 / -1; display: flex; flex-direction: column; gap: 10px; min-width: 0;
  border-left: 3px solid var(--line); padding: 2px 0 2px 12px;
}
.hp-growth-body {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 150px), 1fr));
  gap: 12px; min-width: 0;
}
.hp-growth-body:empty { display: none; }
.hp-growth-body > .hp-muted { grid-column: 1 / -1; }
.hp-growth-body > .hp-field:not(.hp-wide) > .hp-label { flex: 1 0 auto; }
.hp-growth-body > .hp-driver-link { grid-column: 1 / -1; justify-self: start; }
.hp-modes { display: flex; gap: 6px; }
.hp-modes .hp-btn { flex: 1 1 0; min-width: 0; padding: 7px 10px; }
.hp-modes .hp-btn[aria-pressed=true] {
  background: var(--accent-soft); border-color: var(--accent); color: var(--accent);
}
.hp-vary { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.hp-estimate { font-variant-numeric: tabular-nums; }
.hp button.hp-driver-link {
  align-self: flex-start; border: 0; background: none; color: var(--accent); padding: 4px 0;
  font-size: 13px; font-weight: 600; text-decoration: underline; cursor: pointer; min-height: 32px;
}
@media (max-width: 860px) {
  .hp-growth-body { grid-template-columns: minmax(0, 1fr); }
  .hp button.hp-driver-link { min-height: 40px; }
}
"""

DRIVER_PAGES: dict[str, Callable[[Shell], None]] = {}
"""Openers of each driver's page in the Models area. The link shows once one is registered."""

RANGE_NOTE = "The outcome range reflects the economy and the links you chose."
RISK_NOTE = "To explore a personal risk, such as a lower bonus, compare scenarios."
PERSONAL_NOTE = f"Personal variation was off for the amounts whose growth you chose. {RISK_NOTE}"
VARIED_NOTE = (
    f"Personal variation was on for some of the amounts whose growth you chose. {RISK_NOTE}"
)
PARTS = ("mode", "driver", "rate", "variation_std")
_SPEND_VARIATION = "Each month's amount moves above and below its level without drifting."
_SWITCH_ON = 1.0


def _cpi(market: MarketPriors, months: int, fits: Mapping[str, SavedFit]) -> float | None:
    """Return the typical yearly CPI of the saved fit over the period, if there is a fit."""
    fit = fits.get("cpi")
    if fit is None:
        return None
    months = max(1, months)
    factor = typical_carry_forward_factor(market, months, fit)
    return factor ** (MONTHS_PER_YEAR / months) - 1.0


@dataclass(frozen=True)
class Driver:
    """How a growth driver is named and estimated in the app."""

    name: str
    label: str
    typical: Callable[[MarketPriors, int, Mapping[str, SavedFit]], float | None]


DRIVERS: Mapping[str, Driver] = {"cpi": Driver("CPI", "CPI inflation", _cpi)}
"""Estimates of growth drivers. Add later drivers here."""


def _pay_rate(job: JobConfig) -> float:
    if job.pay_rules != "full" or job.salary_growth_mean is None:
        return 0.0
    return round(job.salary_growth_mean, 4)


def _pay_variation(job: JobConfig) -> float:
    std = job.salary_growth_std or 0.0
    return round(std, 4) if std > 0 else 0.01


def _living_variation(spending: SpendingConfig) -> float:
    if spending.living_monthly_gbp > 0 and spending.living_noise_std_gbp > 0:
        share = round(spending.living_noise_std_gbp / spending.living_monthly_gbp, 4)
        if 0 < share < 1:
            return share
    return 0.05


@dataclass(frozen=True)
class Slot:
    """One input that can carry a growth setting."""

    off: str
    note: str
    variation: str = _SPEND_VARIATION
    unit: str = "% of the amount"
    spread: Callable[[Any], float] = lambda owner: 0.05
    fixed: Callable[[Any], float] | None = None
    switch_only: bool = False

    def off_note(self, owner: Any) -> str:
        """Return how the amount behaves without a growth setting."""
        if isinstance(owner, JobConfig) and owner.pay_rules != "full":
            return "The salary stays flat."
        return self.off

    def on_note(self, owner: Any) -> str:
        """Return what the growth setting changes."""
        return self.note

    def default(self, owner: Any) -> GrowthSetting:
        """Return the suggested setting when growth is turned on."""
        if self.fixed is not None:
            return GrowthSetting("fixed", self.fixed(owner))
        return GrowthSetting("linked", 0.0)


SLOTS: Mapping[tuple[type, str], Slot] = {
    (JobConfig, "growth"): Slot(
        "Follows the salary growth above.",
        "Pay rises once a year on the job's anniversary. The bonus is paid at target "
        "unless you vary it under More details.",
        "Each yearly raise can come out higher or lower, and that raise carries forward.",
        "% per year",
        _pay_variation,
        _pay_rate,
    ),
    (SpendingConfig, "living_growth"): Slot(
        "Follows CPI. Each month varies around that level, as set under Variation and surprises.",
        "Replaces the monthly variation in living costs under Variation and surprises.",
        spread=_living_variation,
    ),
    (SpendingConfig, "fixed_bills_growth"): Slot(
        "Follows CPI times the bill growth in Market assumptions (advanced).",
        "Replaces the bill growth in Market assumptions (advanced).",
    ),
    (SpendingConfig, "discretionary_growth"): Slot(
        "Follows CPI.", "Grows each month from the start of the simulation."
    ),
    (SpendingConfig, "shock_growth"): Slot(
        "Random one-off costs that stay at the amounts entered.",
        "Each month holds the expected cost from the chance and amounts above, unless "
        "personal variation is on.",
        "Uses random one-off costs from the chance and amounts above instead.",
        spread=lambda owner: _SWITCH_ON,
        switch_only=True,
    ),
    (ChildConfig, "growth"): Slot(
        "Follows CPI.",
        "Applies to childcare fees and costs after childcare. Childcare support stays as entered.",
    ),
    (SpendingItem, "growth"): Slot(
        "Stays at the amount entered.",
        "Grows from the start of the simulation.",
    ),
    (SpendingChangeConfig, "growth"): Slot(
        "Stays at the amount entered.",
        "Grows from this change's start month.",
    ),
    (SavingsPot, "growth"): Slot(
        "Stays at the amount entered.",
        "Grows from the start of the simulation. The target balance stays as entered.",
    ),
}
"""Every config field that holds an optional growth setting."""


def _growth_required(owner: Any) -> bool:
    """Return whether a growth setting must stay on."""
    if isinstance(owner, SpendingItem):
        return True
    return isinstance(owner, SpendingChangeConfig) and owner.action != "stop"


def _percent(rate: float) -> str:
    return f"{rate * 100:.2f}%"


def driver_name(driver: str) -> str:
    """Return the short name of a growth driver."""
    known = DRIVERS.get(driver)
    return known.name if known else driver.upper()


def estimate(
    setting: GrowthSetting, market: MarketPriors, months: int, fits: Mapping[str, SavedFit]
) -> str:
    """Describe the yearly growth a linked setting is likely to give."""
    if limit_problem(field_def(setting, "rate"), setting.rate) is not None:
        return "Fix the margin to see the estimated growth."
    driver = DRIVERS.get(setting.driver)
    if driver is None:
        return f"No estimate is available for {driver_name(setting.driver)} yet."
    typical = driver.typical(market, months, fits)
    if typical is None:
        return f"It varies with each simulated future's {driver.name}."
    return (
        f"About {_percent(typical + setting.rate)} per year, from typical fitted {driver.name} "
        f"of {_percent(typical)}. It varies with each simulated future's {driver.name}."
    )


def _key(path: Path) -> str:
    return ".".join(map(str, path))


class _Panel:
    """The controls of one growth setting."""

    modes: dict[str, ui.label]
    vary: ui.checkbox
    spread_entry: Any
    off: ui.label

    def __init__(self, form: EditableForm, path: Path, slot: Slot, body: ui.element) -> None:
        self.form, self.path, self.slot, self.body = form, path, slot, body
        self.rates: dict[str, float] = {}
        self.spread = 0.0
        self.varying = False
        self.built = False

    @property
    def setting(self) -> GrowthSetting | None:
        return value_at(self.form.value, self.path)

    @property
    def owner(self) -> Any:
        return value_at(self.form.value, self.path[:-1])

    def part(self, name: str) -> Path:
        return (*self.path, name)

    def build(self) -> list[Any]:
        """Draw the controls of a setting that is on."""
        setting = self.setting
        assert setting is not None
        form, key = self.form, _key(self.path)
        self.varying = setting.variation_std != 0
        controls = []
        with self.body:
            self.note = text("", "hp-muted")
            for name in PARTS:
                definition = field_def(setting, name)
                if name == "variation_std":
                    unit = "on or off" if self.slot.switch_only else self.slot.unit
                    definition = replace(definition, unit=unit, variation=False)
                if name == "driver":
                    choices = tuple(
                        (d, DRIVERS[d].label if d in DRIVERS else label)
                        for d, label in definition.choices
                    )
                    definition = replace(definition, choices=choices)
                controls.append(form._render_field(self.part(name), definition, definition.label))
                if name == "rate":
                    self.estimate = text("", "hp-muted hp-estimate").mark(f"estimate:{key}")
                    self.link = button("How this is modeled", self._open_driver)
                    self.link.classes(replace="hp-driver-link").mark(f"modeled:{key}")
        self.controls = {control.path[-1]: control for control in controls}
        list(self.controls["rate"].element)[1].props(remove="inputmode")
        if self.spread_entry is not None:
            self.spread_entry.mark(f"{key}.variation_std")
        self.built = True
        return controls

    def _open_driver(self) -> None:
        setting = self.setting
        if setting is not None and setting.driver in DRIVER_PAGES:
            DRIVER_PAGES[setting.driver](self.form.shell)

    def refresh(self) -> None:
        """Update the labels, estimate, and variation shown."""
        setting = self.setting
        if not self.built or setting is None:
            return
        form = self.form
        for mode, choice in self.modes.items():
            choice.props(f"aria-pressed={'true' if mode == setting.mode else 'false'}")
        linked = setting.mode == "linked"
        note = self.slot.on_note(self.owner)
        if linked and self.path[-1] == "fixed_bills_growth":
            note += (
                f" Use {MARGIN_LABEL} to grow faster or slower than {driver_name(setting.driver)}."
            )
        self.note.set_text(note)
        label = MARGIN_LABEL if linked else ("Yearly raise" if self.slot.fixed else "Yearly growth")
        rate = self.controls["rate"]
        head, entry, *_ = list(rate.element)
        next(iter(head)).set_text(label)
        entry.props["aria-label"] = f"{label} (% per year)"
        state = form.shell.state
        assert state.config is not None
        self.estimate.set_visibility(linked)
        driver = self.controls.get("driver")
        if driver is not None and linked and setting.driver not in DRIVERS:
            form._check(driver, setting.driver)
            driver.problem.set_text("Choose what this follows.")
            driver.element.classes("hp-invalid")
        if linked:
            fits = engine_fits(state.fits.used)
            self.estimate.set_text(
                estimate(setting, state.config.market, state.period.months, fits)
            )
        self.link.set_visibility(linked and setting.driver in DRIVER_PAGES)
        if setting.variation_std != 0:
            self.varying = True
        _with_sync(form, self.vary.set_value, self.varying)
        if self.spread_entry is not None:
            self.spread_entry.set_visibility(self.varying)
            head = next(iter(self.controls["variation_std"].element))
            list(head)[1].set_visibility(self.varying)

    def choose(self, mode: str) -> None:
        """Switch between fixed and linked growth, keeping each mode's own rate."""
        setting = self.setting
        if setting is None or setting.mode == mode:
            return
        self.rates[setting.mode] = setting.rate
        rate = self.rates.get(mode)
        if rate is None:
            rate = self._starting_rate(mode, setting)
        driver = setting.driver if setting.driver in DRIVERS else "cpi"
        self.form._apply(self.path, replace(setting, mode=mode, rate=rate, driver=driver))

    def _starting_rate(self, mode: str, setting: GrowthSetting) -> float:
        loaded = loaded_value(self.form, self.path)
        if loaded is not None and loaded.mode == mode:
            return loaded.rate
        if mode == "linked":
            return 0.0
        if self.slot.fixed is not None:
            return self.slot.fixed(self.owner)
        driver = DRIVERS.get(setting.driver)
        state = self.form.shell.state
        if driver is None or state.config is None:
            return 0.0
        fits = engine_fits(state.fits.used)
        typical = driver.typical(state.config.market, state.period.months, fits)
        return 0.0 if typical is None else round(typical + setting.rate, 4)

    def toggle_variation(self, on: bool) -> None:
        """Turn personal variation on or off."""
        setting = self.setting
        if setting is None:
            return
        self.varying = on
        if on:
            loaded = loaded_value(self.form, self.path)
            fallback = loaded.variation_std if loaded and loaded.variation_std else 0.0
            value = self.spread or fallback or self.slot.spread(self.owner)
        else:
            self.spread = setting.variation_std
            value = 0.0
        path = self.part("variation_std")
        self.form.edit(path, value)
        self.form._display(path, value)


def loaded_value(form: Any, path: Path) -> Any:
    """Return the loaded value of a field, matching item and pot entries by id."""
    baseline = form._baseline
    current = form.value
    for prefix in (("spending", "items"), ("savings_pots",)):
        if path[: len(prefix)] != prefix or len(path) <= len(prefix):
            continue
        index = path[len(prefix)]
        if not isinstance(index, int) or not hasattr(current, "spending"):
            continue
        entry = value_at(current, (*prefix, index))
        loaded = value_at(baseline, prefix)
        match = next((i for i, item in enumerate(loaded) if item.id == entry.id), None)
        if match is None:
            return None
        return value_at(baseline, (*prefix, match, *path[len(prefix) + 1 :]))
    try:
        return value_at(baseline, path)
    except (AttributeError, IndexError, KeyError, TypeError):
        return None


def _with_sync(form: Any, setter: Callable[[Any], object], value: Any) -> None:
    """Set a widget's value without treating it as an edit."""
    form._growth_syncing = True
    try:
        setter(value)
    finally:
        form._growth_syncing = False


class GrowthForm(Form):
    """A form that offers each optional growth setting."""

    shell: Shell
    # Provided by `EditableForm`.
    _baseline: Any
    _resets: dict[Path, ui.label]
    on_display: Callable[[Path, Any], None] | None

    if TYPE_CHECKING:

        def _display(self, path: Path, value: Any) -> None: ...
        def _changed(self, value: Any) -> None: ...
        def _plain_field(self, path: Path, definition: FieldDef, label: str) -> Any: ...

    def _start_growth(self, shell: Shell) -> None:
        self.shell = shell
        self._panels: dict[Path, _Panel] = {}
        self._pending: list[Any] = []
        self._growth_syncing = False
        self._bonuses: dict[Path, ui.checkbox] = {}
        ui.add_css(CSS)

    def _collect(self, owner: Any, path: Path, group: str, heading: str) -> None:
        if isinstance(owner, GrowthSetting) and path:
            definition = field_def(value_at(self.value, path[:-1]), str(path[-1]))
            self._add(group, path, definition, definition.label, heading)
            return
        super()._collect(owner, path, group, heading)
        names = list(FIELDS.get(type(owner), {}))
        for index, name in enumerate(names):
            offered = (type(owner), name) in SLOTS or (type(owner), name) == (
                JobConfig,
                "bonus_variation",
            )
            if not offered or getattr(owner, name) is not None:
                continue
            definition = field_def(owner, name)
            entries = self._groups.setdefault(definition.group or group or OTHER_GROUP, [])
            earlier = {(*path, other) for other in names[:index]}
            at = 0
            for position, entry in enumerate(entries):
                if entry[0][: len(path) + 1] in earlier:
                    at = position + 1
            entries.insert(at, ((*path, name), definition, definition.label, heading))

    def _render_group(self, name: str, entries: list[Any]) -> list[Any]:
        controls = super()._render_group(name, entries)
        controls.extend(self._pending)
        self._controls |= {control.path: control for control in self._pending}
        self._pending = []
        return controls

    def _slot(self, path: Path) -> Slot | None:
        if not isinstance(path[-1], str):
            return None
        return SLOTS.get((type(value_at(self.value, path[:-1])), path[-1]))

    def _panel_of(self, path: Path) -> _Panel | None:
        return self._panels.get(path[:-1])

    def _is_bonus(self, path: Path) -> bool:
        return path[-1] == "bonus_variation" and isinstance(
            value_at(self.value, path[:-1]), JobConfig
        )

    def _widget(self, path: Path, definition: FieldDef, kind: Kind, value: Any) -> ui.element:
        key = _key(path)
        if self._slot(path) is not None:
            return ui.checkbox(
                "Choose how this grows",
                value=value is not None,
                on_change=lambda e: self._toggle_growth(path, bool(e.value)),
            )
        if self._is_bonus(path):
            job = value_at(self.value, path[:-1])
            self._bonuses[path] = ui.checkbox(
                "On", value=bonus_varies(job), on_change=lambda e: self._bonus(path, e.value)
            )
            return self._bonuses[path]
        panel = self._panel_of(path)
        if panel is None:
            if path[-1] == "pay_rules":
                job = value_at(self.value, path[:-1])
                if isinstance(job, JobConfig) and job.growth is not None:
                    choices = dict(definition.choices) | {"flat_salary": FLAT_WITH_GROWTH}
                    definition = replace(definition, choices=tuple(choices.items()))
            return super()._widget(path, definition, kind, value)
        if path[-1] == "mode":
            holder = box("hp-modes").props("role=group")
            with holder:
                panel.modes = {
                    mode: button(label, partial(panel.choose, mode)).mark(f"{mode}:{key}")
                    for mode, label in definition.choices
                }
            return holder
        if path[-1] == "variation_std":
            holder = box("hp-vary")
            with holder:
                panel.vary = ui.checkbox(
                    "Add personal variation",
                    value=panel.varying,
                    on_change=lambda e: self._vary(panel, bool(e.value)),
                ).mark(f"vary:{key}")
                text(panel.slot.variation, "hp-muted")
                panel.spread_entry = None
                if not panel.slot.switch_only:
                    panel.spread_entry = super()._widget(path, definition, kind, value)
                    panel.spread_entry.props["aria-label"] = (
                        f"{definition.label} ({definition.unit})"
                    )
                    panel.spread_entry.props("inputmode=decimal")
                    text(VARIATION_NOTE, "hp-muted").bind_visibility_from(
                        panel.spread_entry, "visible"
                    )
            return holder
        return super()._widget(path, definition, kind, value)

    def _vary(self, panel: _Panel, on: bool) -> None:
        if not self._growth_syncing:
            panel.toggle_variation(on)

    def _toggle_growth(self, path: Path, on: bool) -> None:
        if self._growth_syncing:
            return
        owner = value_at(self.value, path[:-1])
        if _growth_required(owner) and not on:
            return
        if not on:
            self.edit(path, None)
            return
        panel = self._panels[path]
        loaded = loaded_value(self, path)
        self.edit(path, loaded if loaded is not None else panel.slot.default(panel.owner))

    def _bonus(self, path: Path, on: bool | None) -> None:
        if self._growth_syncing:
            return
        job = value_at(self.value, path[:-1])
        loaded = value_at(self._baseline, path)
        default = job.growth is None
        value: bool | None = bool(on)
        if value == default and loaded is None:
            value = None
        self.edit(path, value)

    def _apply(self, path: Path, setting: GrowthSetting) -> None:
        """Replace a whole growth setting and show it."""
        self.value = replace_at(self.value, path, setting)
        for name in ("mode", "rate"):
            part = (*path, name)
            value = getattr(setting, name)
            self._check(self._controls[part], value)
            self._display(part, value)
        self._refresh_visibility()
        self._changed(self.value)

    def _render_growth(self, path: Path, definition: FieldDef, label: str) -> Any:
        slot = self._slot(path)
        assert slot is not None
        with box("hp-growth"):
            control = self._plain_field(path, replace(definition, unit="on or off"), label)
            body = box("hp-growth-body")
        panel = self._panels[path] = _Panel(cast("EditableForm", self), path, slot, body)
        with control.element:
            off = panel.off = text(slot.off_note(panel.owner), "hp-muted")
        off.move(control.element, 2)
        if panel.setting is not None:
            self._pending.extend(panel.build())
            panel.refresh()
        required = _growth_required(panel.owner)
        if required:
            control.element.set_visibility(False)
        off.set_visibility(panel.setting is None and not required)
        return control

    def _refresh_visibility(self) -> None:
        """Hide fields that do not apply, then keep required item growth always on."""
        super()._refresh_visibility()
        for path, panel in getattr(self, "_panels", {}).items():
            if _growth_required(panel.owner) and path in self._controls:
                self._controls[path].element.set_visibility(False)

    def _sync_growth(self) -> None:
        """Add or remove the controls of settings turned on or off."""
        for path, panel in self._panels.items():
            on = panel.setting is not None
            head = self._controls[path]
            required = _growth_required(panel.owner)
            checkbox = list(head.element)[1]
            if required:
                head.element.set_visibility(False)
            else:
                _with_sync(self, cast(ui.checkbox, checkbox).set_value, on)
            panel.off.set_visibility(not on and not required)
            panel.off.set_text(panel.slot.off_note(panel.owner))
            if isinstance(panel.owner, JobConfig):
                self._label_pay_rules((*path[:-1], "pay_rules"), on)
            groups = [c for _, c in self._group_elements.values() if head in c]
            if on and not panel.built:
                controls = panel.build()
                for control in controls:
                    self._controls[control.path] = control
                    for group in groups:
                        group.append(control)
                    for element in control.element.descendants():
                        if isinstance(element, ui.input):
                            element.on_value_change(self.shell.runner.validation._entered)
                self._refresh_visibility()
            elif not on and panel.built:
                for name in PARTS:
                    part = panel.part(name)
                    if self.on_display is not None:
                        self.on_display(part, None)
                    control = self._controls.pop(part)
                    self._resets.pop(part)
                    self.problems.pop(part, None)
                    for group in groups:
                        group.remove(control)
                panel.body.clear()
                panel.built = False
                panel.rates.clear()
                panel.spread = 0.0
            panel.refresh()
        for path, widget in self._bonuses.items():
            _with_sync(self, widget.set_value, bonus_varies(value_at(self.value, path[:-1])))

    def _label_pay_rules(self, path: Path, grown: bool) -> None:
        """Describe the flat salary pay rules for a job with or without growth."""
        control = self._controls[path]
        widget = cast(ui.select, list(control.element)[1])
        options = dict(widget.options)
        label = FLAT_WITH_GROWTH if grown else dict(control.definition.choices)["flat_salary"]
        if options.get("flat_salary") != label:
            options["flat_salary"] = label
            widget.set_options(options, value=widget.value)

    def _follows_mode(self, path: Path) -> bool:
        """Return whether a rate belongs to another mode than the loaded setting's."""
        panel = self._panel_of(path)
        if panel is None or path[-1] != "rate" or panel.setting is None:
            return False
        loaded = loaded_value(self, panel.path)
        return loaded is not None and loaded.mode != panel.setting.mode

    def _show_growth(self, path: Path, value: Any) -> bool:
        """Show a growth value in its own control, if it has one."""
        panel = self._panel_of(path)
        if path in self._panels or path in self._bonuses:
            self._sync_growth()
            return True
        if panel is None or path[-1] not in ("mode", "variation_std"):
            return False
        if path[-1] == "variation_std":
            panel.varying = value != 0
            if panel.spread_entry is not None:
                control = self._controls[path]
                panel.spread_entry.set_value(self._show(control.definition, Kind.RATE, value))
        panel.refresh()
        return True


def _settings(config: ConfigSet) -> list[GrowthSetting]:
    """Return every growth setting of a config set."""
    household = config.household
    spending = household.household.spending
    found = [getattr(spending, name) for cls, name in SLOTS if cls is SpendingConfig]
    found += [item.growth for item in spending.items]
    found += [pot.growth for pot in household.household.savings_pots]
    found += [
        member.current_job.config.growth
        for member in household.household.members
        if member.current_job is not None
    ]
    events = [*household.shared_events, *(e for s in household.scenarios for e in s.events)]
    found += [getattr(event.config, "growth", None) for event in events]
    return [setting for setting in found if setting is not None]


def _bonus_varied(config: ConfigSet) -> bool:
    household = config.household
    jobs = [
        member.current_job.config
        for member in household.household.members
        if member.current_job is not None
    ]
    events = [*household.shared_events, *(e for s in household.scenarios for e in s.events)]
    jobs += [e.config for e in events if isinstance(e.config, JobConfig)]
    return any(job.growth is not None and bonus_varies(job) for job in jobs)


def render_range_note(shell: Shell) -> None:
    """Say what the outcome range of the results reflects, in the wealth chart's card."""
    state = shell.state
    config = cast(ConfigSet, state.ran_with or state.config)
    note = RANGE_NOTE
    settings = _settings(config)
    if settings:
        varied = any(s.variation_std > 0 for s in settings) or _bonus_varied(config)
        note = f"{note} {VARIED_NOTE if varied else PERSONAL_NOTE}"
    label = text(note, "hp-muted").mark("range-note")
    wealth = next(
        (e for e in shell.results.descendants() if "chart:wealth" in getattr(e, "_markers", ())),
        None,
    )
    if wealth is not None:
        label.move(wealth)


if render_range_note not in results.SECTIONS:
    results.SECTIONS.append(render_range_note)
