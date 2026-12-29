"""Controls for investment mixes and the house price series a home follows."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import replace
from functools import cache, partial
from typing import TYPE_CHECKING, Any, cast
from weakref import WeakKeyDictionary

import yaml
from nicegui import ui

from app.edits import Path, value_at
from app.fits import FitSet
from app.inputs.fields import FIELDS, OTHER_GROUP, FieldDef, Kind, field_def, readable
from app.inputs.growth import GrowthForm, _key, _with_sync
from app.style import box, button, text
from household_planner.config import (
    INVESTMENT_INDICES,
    PROPERTY_TYPES,
    Holding,
    LiquidBalances,
    LoanConfig,
    MemberConfig,
    RemortgageConfig,
    StartingHousehold,
)
from household_planner.config_io import REPOSITORY_ROOT
from household_planner.house_prices import (
    DEFAULT_AREA,
    DEFAULT_PROPERTY_TYPE,
    HousePriceProcess,
    driver_id,
)
from household_planner.investments import (
    DEFAULT_ISA_MIX,
    DEFAULT_PENSION_MIX,
    HOME_CURRENCY,
    INDEX_CURRENCIES,
    InvestmentProcess,
    Mix,
)

if TYPE_CHECKING:
    from app.inputs.household import EditableForm

CSS = """
.hp-mix-body { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.hp-mix-body:empty { display: none; }
.hp-holding {
  display: flex; flex-direction: column; gap: 8px; min-width: 0;
  border: 1px solid var(--line); border-radius: 8px; padding: 8px 10px 10px;
}
.hp-holding-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.hp-holding-head .hp-btn { padding: 4px 10px; font-size: 13px; }
.hp-mix-fields { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.hp-mix-foot { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; }
.hp-mix-total { font-size: 13px; font-weight: 600; font-variant-numeric: tabular-nums; }
.hp-mix-total:empty { display: none; }
.hp-area { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.hp-mix-note:empty { display: none; }
"""

MIXES: Mapping[tuple[type, str], Mix] = {
    (LiquidBalances, "isa_mix"): DEFAULT_ISA_MIX,
    (MemberConfig, "pension_mix"): DEFAULT_PENSION_MIX,
}
"""The default mix of every config field that holds an optional investment mix."""

HOME_FIELDS = ("area", "property_type")
HOLDING_PARTS = ("index", "weight", "annual_fee", "hedged")
NEW_SHARE = 0.1
"""The share a newly added holding takes from the largest one."""
HIGHEST_FEE = 0.9999
"""The highest fund fee the form accepts, below the engine's limit of 100%."""
UNSET = ""
"""The choice that leaves a house price setting to its default."""
OTHER_AREA = ".other"
"""The choice for typing an area code. Dots are not allowed in area codes."""
REMORTGAGE_NOTE = "Remortgaging runs whether or not a move is planned."
PAYDOWN_FIELDS = (
    "ltv_pot_monthly_gbp",
    "target_ltv",
    "ltv_mode",
    "lump_trigger_gbp",
)
_PAYDOWN: WeakKeyDictionary[Any, RemortgageConfig] = WeakKeyDictionary()
"""Paydown settings kept while the paydown switch is off."""
_REMORTGAGE: WeakKeyDictionary[Any, RemortgageConfig] = WeakKeyDictionary()
"""Remortgage settings kept while remortgaging is switched off."""

NO_INVESTMENT_FITS = (
    "No saved investment fits are loaded, so results use the fixed returns in "
    "Market assumptions (advanced)."
)
NO_HOUSE_FITS = (
    "No saved house price fits are loaded, so results use the fixed home value assumptions "
    "in Market assumptions (advanced)."
)
UNREADABLE_FITS = "The saved fits could not be read."
AREA_DOTS = "Enter an area code without dots."
FEE_LIMIT = "Must be below 100.00%."


def _percent(share: float) -> str:
    return f"{share * 100:.2f}%"


def index_label(index: str) -> str:
    """Return the display name of an investment index."""
    return dict(FIELDS[Holding]["index"].choices).get(index) or readable(index)


def describe_mix(mix: Mix) -> str:
    """Describe a mix in one sentence."""
    parts = [f"{_percent(h.weight)} {index_label(h.index)}" for h in mix]
    listed = parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"
    if any(h.annual_fee or h.hedged for h in mix):
        return f"{listed}."
    return f"{listed}, with no fund fee and no currency hedging."


def mix_total(mix: Mix) -> float:
    """Return the sum of a mix's shares."""
    return sum(holding.weight for holding in mix)


def mix_problem(mix: Mix | None) -> str | None:
    """Return why a mix's shares do not make a whole account, or `None`."""
    if mix is None:
        return None
    if not mix:
        return "Add a holding."
    total = mix_total(mix)
    if math.isclose(total, 1.0, abs_tol=1e-9):
        return None
    return f"Shares add up to {_percent(total)}. Make them add up to 100.00%."


def area_problem(area: str | None) -> str | None:
    """Return why an area code cannot be used, or `None`."""
    if area is None:
        return None
    if not area.strip():
        return "Enter a value."
    return AREA_DOTS if "." in area else None


def problems(household: StartingHousehold) -> Iterable[tuple[Path, str]]:
    """Yield the problems of a household's mixes and house price area."""
    mixes: list[tuple[Path, Mix | None]] = [
        (("starting_balances", "isa_mix"), household.starting_balances.isa_mix)
    ]
    mixes += [
        (("members", i, "pension_mix"), m.pension_mix) for i, m in enumerate(household.members)
    ]
    for path, mix in mixes:
        if mix is None:
            continue
        for i, holding in enumerate(mix):
            if holding.annual_fee >= 1:
                yield (*path, i, "annual_fee"), FEE_LIMIT
        problem = mix_problem(mix)
        if problem is not None:
            yield path, problem
    mortgage = household.mortgage
    if mortgage is not None:
        problem = area_problem(mortgage.area)
        if problem is not None:
            yield ("mortgage", "area"), problem


def add_holding(mix: Mix) -> Mix:
    """Return a mix with one more holding, taking its share from the largest holding."""
    used = {holding.index for holding in mix}
    index = next((i for i in INVESTMENT_INDICES if i not in used), INVESTMENT_INDICES[0])
    if not mix:
        return (Holding(index, 1.0),)
    largest = max(range(len(mix)), key=lambda i: mix[i].weight)
    source = mix[largest]
    share = min(NEW_SHARE, round(source.weight / 2, 4))
    if share <= 0:
        return (*mix, Holding(index, NEW_SHARE))
    items = list(mix)
    items[largest] = replace(source, weight=round(source.weight - share, 4))
    return (*items, Holding(index, share))


def remove_holding(mix: Mix, index: int) -> Mix:
    """Return a mix without one holding, giving its share to the largest remaining one."""
    rest = [holding for i, holding in enumerate(mix) if i != index]
    if not rest:
        return mix
    largest = max(range(len(rest)), key=lambda i: rest[i].weight)
    target = rest[largest]
    rest[largest] = replace(target, weight=round(target.weight + mix[index].weight, 4))
    return tuple(rest)


@cache
def known_areas() -> Mapping[str, str]:
    """Return the names of the house price areas stored with the repository's data."""
    metadata = REPOSITORY_ROOT / "data" / "house_prices" / "metadata.yaml"
    if not metadata.is_file():
        return {}
    datasets = yaml.safe_load(metadata.read_text(encoding="utf-8")).get("datasets", {})
    return {
        code: info["name"]
        for entry in datasets.values()
        for code, info in (entry.get("areas") or {}).items()
    }


def area_label(area: str) -> str:
    """Return the display name of a house price area."""
    name = known_areas().get(area)
    return f"{name} ({area})" if name else area


def property_label(kind: str) -> str:
    """Return the display name of a property type."""
    return dict(FIELDS[LoanConfig]["property_type"].choices).get(kind) or readable(kind)


def house_series(fits: FitSet) -> tuple[tuple[str, str], ...]:
    """Return the area and property type of each loaded house price fit."""
    prefix = HousePriceProcess.driver_prefix
    found = []
    for driver in fits.used:
        if driver.startswith(prefix):
            area, _, kind = driver.removeprefix(prefix).partition(".")
            found.append((area, kind))
    return tuple(found)


def _series_name(home: LoanConfig) -> str:
    area = home.area or DEFAULT_AREA
    kind = home.property_type or DEFAULT_PROPERTY_TYPE
    return f"{known_areas().get(area, area)}, {property_label(kind)}"


def missing_series(home: LoanConfig, fits: FitSet) -> str | None:
    """Return why the home's house price series cannot run, or `None`."""
    series = house_series(fits)
    if not series or area_problem(home.area) is not None:
        return None
    driver = driver_id(home.area or DEFAULT_AREA, home.property_type or DEFAULT_PROPERTY_TYPE)
    if driver in fits.used:
        return None
    return f"No saved house price fit covers {_series_name(home)}. Choose one that has a fit."


def house_note(home: LoanConfig, fits: FitSet) -> str:
    """Describe how the home's value is modeled with the loaded fits."""
    if fits.error:
        return UNREADABLE_FITS
    if not house_series(fits):
        return NO_HOUSE_FITS
    if area_problem(home.area) is not None or missing_series(home, fits) is not None:
        return ""
    return f"The home's value follows the saved house price fit for {_series_name(home)}."


def investment_note(fits: FitSet) -> str:
    """Describe whether investment mixes affect results with the loaded fits."""
    if fits.error:
        return UNREADABLE_FITS
    if all(driver in fits.used for driver in InvestmentProcess.drivers):
        return ""
    return NO_INVESTMENT_FITS


def can_hedge(index: str) -> bool:
    """Return whether currency hedging changes an index's return."""
    return INDEX_CURRENCIES.get(index, HOME_CURRENCY) != HOME_CURRENCY


def _holding_def(holding: Holding, name: str) -> FieldDef:
    definition = field_def(holding, name)
    if name == "index":
        choices = tuple((index, index_label(index)) for index in INVESTMENT_INDICES)
        return replace(definition, choices=choices)
    if name == "annual_fee":
        return replace(definition, high=HIGHEST_FEE)
    return definition


class _MixPanel:
    """The controls of one investment mix."""

    fits: ui.label
    off: ui.label

    def __init__(self, form: EditableForm, path: Path, default: Mix, body: ui.element) -> None:
        self.form, self.path, self.default, self.body = form, path, default, body
        self.built: int | None = None
        self.controls: list[Any] = []
        self.foot: ui.element | None = None

    @property
    def mix(self) -> Mix | None:
        return value_at(self.form.value, self.path)

    def build(self) -> list[Any]:
        """Draw the holdings of a chosen mix."""
        mix = self.mix
        assert mix is not None
        form, key = self.form, _key(self.path)
        controls: list[Any] = []
        with self.body:
            note = "Shares are rebalanced each month."
            if self.path[-1] == "isa_mix":
                note += " Child savings follow the ISA mix."
            text(note, "hp-muted")
            for i, holding in enumerate(mix):
                with box("hp-holding"):
                    with box("hp-holding-head"):
                        text(f"Holding {i + 1}", tag="h3")
                        if len(mix) > 1:
                            remove = button("Remove", partial(self.remove, i))
                            remove.props["aria-label"] = f"Remove holding {i + 1}"
                            remove.mark(f"remove:{key}.{i}")
                    with box("hp-mix-fields"):
                        for name in HOLDING_PARTS:
                            definition = _holding_def(holding, name)
                            part = (*self.path, i, name)
                            controls.append(form._render_field(part, definition, definition.label))
            self.slot = box("hp-mix-problem")
            with self.slot:
                self.total = text("", "hp-mix-total").mark(f"total:{key}")
            self.foot = box("hp-mix-foot")
            with self.foot:
                button("+ Add holding", self.add).mark(f"add:{key}")
        self.controls = controls
        self.built = len(mix)
        return controls

    def focus_target(self) -> ui.element | None:
        """Return the control to focus when the mix's shares need fixing."""
        share = self.form._controls.get((*self.path, (self.built or 0) - 1, "weight"))
        return share.element if share is not None else self.foot

    def attach_problem(self, problem: ui.label) -> None:
        """Show the mix's problem beside its total."""
        problem.move(self.slot)

    def clear(self, head: Any) -> None:
        """Remove the holdings' controls."""
        form = self.form
        head.problem.move(head.element, list(head.element).index(form._resets[self.path]))
        groups = [c for _, c in form._group_elements.values() if head in c]
        for control in self.controls:
            if form.on_display is not None:
                form.on_display(control.path, None)
            form._controls.pop(control.path)
            form._resets.pop(control.path)
            form.problems.pop(control.path, None)
            for group in groups:
                group.remove(control)
        self.body.clear()
        self.controls, self.built, self.foot = [], None, None

    def refresh(self) -> None:
        """Update the total shown."""
        mix = self.mix
        if self.built is None or mix is None:
            return
        balanced = mix_problem(mix) is None
        self.total.set_text(f"Total {_percent(mix_total(mix))}" if balanced else "")

    def add(self) -> None:
        """Add a holding to the mix."""
        if self.mix is not None:
            self.form.edit(self.path, add_holding(self.mix))

    def remove(self, index: int) -> None:
        """Remove one holding from the mix."""
        if self.mix is not None:
            self.form.edit(self.path, remove_holding(self.mix, index))


class _HomePanel:
    """The area and property type controls of the home."""

    def __init__(self, form: EditableForm, path: Path) -> None:
        self.form, self.path = form, path
        self.custom = False
        self.area_choice: ui.select | None = None
        self.area_code: ui.input | None = None
        self.kind_choice: ui.select | None = None
        self.note: ui.label | None = None

    @property
    def home(self) -> LoanConfig:
        return value_at(self.form.value, self.path)

    def part(self, name: str) -> Path:
        return (*self.path, name)

    def area_options(self) -> dict[str, str]:
        """Return the area choices."""
        fitted = [area for area, _ in house_series(self.form.shell.state.fits)]
        options = {UNSET: f"Default: {area_label(DEFAULT_AREA)}"}
        loaded = value_at(self.form._baseline, self.part("area"))
        for area in dict.fromkeys((*fitted, *known_areas())):
            if area == DEFAULT_AREA and DEFAULT_AREA not in (loaded, self.home.area):
                continue
            label = area_label(area)
            options[area] = f"{label} · saved fit" if area in fitted else label
        options[OTHER_AREA] = "Other area code"
        return options

    def kind_options(self) -> dict[str, str]:
        """Return the property type choices."""
        options = {UNSET: f"Default: {property_label(DEFAULT_PROPERTY_TYPE)}"}
        loaded = value_at(self.form._baseline, self.part("property_type"))
        area = self.home.area or DEFAULT_AREA
        fitted = {kind for a, kind in house_series(self.form.shell.state.fits) if a == area}
        for kind in PROPERTY_TYPES:
            if kind == DEFAULT_PROPERTY_TYPE and kind not in (loaded, self.home.property_type):
                continue
            label = property_label(kind)
            options[kind] = f"{label} · saved fit" if kind in fitted else label
        current = self.home.property_type
        if current is not None and current not in options:
            options[current] = current
        return options

    def _area_value(self, options: Mapping[str, str]) -> str:
        area = self.home.area
        if self.custom:
            return OTHER_AREA
        if area is None:
            return UNSET
        return area if area in options and area != UNSET else OTHER_AREA

    def area_widget(self) -> ui.element:
        """Create the area choice and the code entry."""
        key = _key(self.part("area"))
        options = self.area_options()
        holder = box("hp-area")
        with holder:
            self.area_choice = ui.select(
                options, value=self._area_value(options), on_change=self._choose_area
            ).props("outlined dense options-dense")
            self.area_choice.props["aria-label"] = "House price area"
            self.area_choice.mark(f"area:{key}")
            self.area_code = ui.input(value=self.home.area or "", placeholder="Area code").props(
                "outlined dense"
            )
            self.area_code.props["aria-label"] = "House price area code"
            self.area_code.mark(f"code:{key}")
            self.area_code.on_value_change(self._type_area)
            self.area_code.set_visibility(self.area_choice.value == OTHER_AREA)
        return holder

    def kind_widget(self) -> ui.select:
        """Create the property type choice."""
        self.kind_choice = ui.select(
            self.kind_options(),
            value=self.home.property_type or UNSET,
            on_change=self._choose_kind,
        ).props("outlined dense options-dense")
        return self.kind_choice

    def _choose_area(self, event: Any) -> None:
        if self.form._growth_syncing:
            return
        path = self.part("area")
        choice = event.value
        self.custom = choice == OTHER_AREA
        if self.custom:
            self.form.edit(path, self.home.area or DEFAULT_AREA)
        else:
            self.form.edit(path, choice or None)
        self.refresh()

    def _type_area(self, event: Any) -> None:
        if self.form._growth_syncing:
            return
        self.custom = True
        self.form.edit(self.part("area"), (event.value or "").strip())

    def _choose_kind(self, event: Any) -> None:
        if not self.form._growth_syncing:
            self.form.edit(self.part("property_type"), event.value or None)

    def refresh(self) -> None:
        """Show the home's current series and whether a fit covers it."""
        assert self.area_choice is not None and self.area_code is not None
        assert self.kind_choice is not None and self.note is not None
        options = self.area_options()
        choice = self._area_value(options)
        self.custom = choice == OTHER_AREA
        _sync_select(self.form, self.area_choice, options, choice)
        self.area_code.set_visibility(self.custom)
        area = self.home.area or ""
        if (self.area_code.value or "").strip() != area:
            _with_sync(self.form, self.area_code.set_value, area)
        _sync_select(
            self.form, self.kind_choice, self.kind_options(), self.home.property_type or UNSET
        )
        self.note.set_text(house_note(self.home, self.form.shell.state.fits))


def _sync_select(form: Any, widget: ui.select, options: dict[str, str], value: str) -> None:
    """Show options and a value in a select without treating it as an edit."""
    if dict(widget.options) == options and widget.value == value:
        return
    _with_sync(form, lambda v: widget.set_options(options, value=v), value)


class MixForm(GrowthForm):
    """A form that also offers investment mixes and the home's house price series."""

    def _start_growth(self, shell: Any) -> None:
        super()._start_growth(shell)
        self._mixes: dict[Path, _MixPanel] = {}
        self._homes: dict[Path, _HomePanel] = {}
        ui.add_css(CSS)

    def _collect(self, owner: Any, path: Path, group: str, heading: str) -> None:
        if isinstance(owner, Holding) and len(path) >= 2:
            mix_path = path[:-1]
            parent = value_at(self.value, mix_path[:-1])
            if (type(parent), mix_path[-1]) in MIXES:
                if path[-1] == 0:
                    definition = field_def(parent, str(mix_path[-1]))
                    title = getattr(parent, "name", "")
                    self._add(group, mix_path, definition, definition.label, title)
                return
        super()._collect(owner, path, group, heading)
        names = list(FIELDS.get(type(owner), {}))
        for index, name in enumerate(names):
            if (type(owner), name) not in MIXES or getattr(owner, name) is not None:
                continue
            definition = field_def(owner, name)
            entries = self._groups.setdefault(definition.group or group or OTHER_GROUP, [])
            earlier = {(*path, other) for other in names[:index]}
            at = 0
            for position, entry in enumerate(entries):
                if entry[0][: len(path) + 1] in earlier:
                    at = position + 1
            entries.insert(at, ((*path, name), definition, definition.label, heading))
        if isinstance(owner, LoanConfig):
            entries = self._groups[group or OTHER_GROUP]
            entries[:] = [e for e in entries if e[0] not in {(*path, n) for n in HOME_FIELDS}]
            definition = field_def(owner, "area")
            entries.append(((*path, "area"), definition, definition.label, heading))

    def _mix_default(self, path: Path) -> Mix | None:
        if not isinstance(path[-1], str):
            return None
        return MIXES.get((type(value_at(self.value, path[:-1])), path[-1]))

    def _mix_of(self, path: Path) -> _MixPanel | None:
        return self._mixes.get(path[:-2]) if len(path) >= 3 else None

    def _home_of(self, path: Path) -> _HomePanel | None:
        return self._homes.get(path[:-1]) if path[-1] in HOME_FIELDS else None

    def _is_area(self, path: Path) -> bool:
        return path[-1] == "area" and isinstance(value_at(self.value, path[:-1]), LoanConfig)

    def _widget(self, path: Path, definition: FieldDef, kind: Kind, value: Any) -> ui.element:
        if self._mix_default(path) is not None:
            return ui.checkbox(
                "Choose a mix",
                value=value is not None,
                on_change=lambda e: self._toggle_mix(path, bool(e.value)),
            )
        home = self._home_of(path)
        if home is not None:
            return home.area_widget() if path[-1] == "area" else home.kind_widget()
        return super()._widget(path, definition, kind, value)

    def _toggle_mix(self, path: Path, on: bool) -> None:
        if self._growth_syncing:
            return
        if not on:
            self.edit(path, None)
            return
        loaded = value_at(self._baseline, path)
        self.edit(path, loaded if loaded else self._mixes[path].default)

    def _render_mix(self, path: Path, definition: FieldDef, label: str) -> Any:
        default = self._mix_default(path)
        assert default is not None
        with box("hp-growth"):
            control = self._plain_field(path, replace(definition, unit="on or off"), label)
            body = box("hp-mix-body")
            fits = text("", "hp-muted hp-mix-note").mark(f"fits:{_key(path)}")
        panel = self._mixes[path] = _MixPanel(cast("EditableForm", self), path, default, body)
        panel.fits = fits
        with control.element:
            panel.off = text(f"Default mix: {describe_mix(default)}", "hp-muted")
        panel.off.mark(f"default:{_key(path)}").move(control.element, 2)
        if panel.mix is not None:
            self._pending.extend(panel.build())
            panel.attach_problem(control.problem)
            panel.refresh()
        panel.off.set_visibility(panel.mix is None)
        fits.set_text(investment_note(self.shell.state.fits))
        return control

    def _render_home(self, path: Path, definition: FieldDef) -> Any:
        panel = self._homes[path[:-1]] = _HomePanel(cast("EditableForm", self), path[:-1])
        kind = field_def(panel.home, "property_type")
        with box("hp-growth"):
            text("House prices", tag="h3")
            with box("hp-mix-fields"):
                control = self._plain_field(path, definition, definition.label)
                other = self._plain_field(panel.part("property_type"), kind, kind.label)
                panel.note = text("", "hp-muted hp-mix-note").mark(f"fits:{_key(path)}")
        self._pending.append(other)
        panel.refresh()
        return control

    def edit(self, path: Path, value: Any) -> None:
        """Set a field's value, dropping the controls of holdings a new mix removes."""
        panel = self._mixes.get(path)
        if (
            panel is not None
            and panel.built is not None
            and (value is None or len(value) != panel.built)
        ):
            panel.clear(self._controls[path])
        super().edit(path, value)

    def _refresh_visibility(self) -> None:
        """Hide fields that do not apply, then keep remortgage and paydown switches in charge."""
        super()._refresh_visibility()
        none = self._controls.get(("mortgage", "remortgage"))
        if none is not None and value_at(self.value, ("mortgage", "remortgage")) is None:
            none.element.set_visibility(False)
        hide_paydown(self)

    def _sync_mixes(self) -> None:
        """Add, remove, or update the controls of mixes and the house price series."""
        if not self._mixes and not self._homes:
            return
        for path, panel in self._mixes.items():
            head = self._controls[path]
            mix = panel.mix
            _with_sync(self, cast(ui.checkbox, list(head.element)[1]).set_value, mix is not None)
            panel.off.set_visibility(mix is None)
            size = None if mix is None else len(mix)
            if size != panel.built:
                if panel.built is not None:
                    panel.clear(head)
                if mix is not None:
                    groups = [c for _, c in self._group_elements.values() if head in c]
                    for control in panel.build():
                        self._controls[control.path] = control
                        for group in groups:
                            group.append(control)
                        for element in control.element.descendants():
                            if isinstance(element, ui.input):
                                element.on_value_change(self.shell.runner.validation._entered)
                    panel.attach_problem(head.problem)
            self._check(head, mix)
            panel.refresh()
        self._refresh_visibility()
        hide_paydown(self)
        self._sync_fits()

    def _sync_fits(self) -> None:
        """Update what the controls say about the loaded saved fits."""
        fits = self.shell.state.fits
        for panel in self._mixes.values():
            note = investment_note(fits)
            if panel.fits.text != note:
                panel.fits.set_text(note)
        for home in self._homes.values():
            home.refresh()

    def _check(self, control: Any, value: Any) -> None:
        path = control.path
        if self._mix_default(path) is not None:
            self._flag(control, mix_problem(value))
            return
        if self._is_area(path):
            self._flag(control, area_problem(value))
            return
        if (
            path[-1] == "annual_fee"
            and isinstance(value, int | float)
            and value >= 1
            and self._mix_of(path) is not None
        ):
            self._flag(control, FEE_LIMIT)
            return
        super()._check(control, value)

    def _show_mix(self, path: Path) -> bool:
        """Show a mix or house price value in its own control, if it has one."""
        if path in self._mixes:
            self._sync_mixes()
            return True
        home = self._home_of(path)
        if home is None:
            return False
        if path[-1] == "area":
            home.custom = False
        home.refresh()
        return True


def paydown_on(remortgage: RemortgageConfig | None) -> bool:
    """Return whether remortgaging currently pays the loan down."""
    return remortgage is not None and (
        remortgage.ltv_pot_monthly_gbp > 0 or remortgage.target_ltv < 1
    )


def _example_remortgage() -> RemortgageConfig:
    from app.adapter import load_inputs

    mortgage = load_inputs().household.household.mortgage
    remortgage = None if mortgage is None else mortgage.remortgage
    if remortgage is None:
        return RemortgageConfig(24, 0.0, 1.0, 36, "lump_always", 0.0)
    return remortgage


def _set_mortgage(shell: Any, mortgage: LoanConfig) -> None:
    state = shell.state
    assert state.config is not None
    household = replace(state.config.household.household, mortgage=mortgage)
    state.config = replace(
        state.config, household=replace(state.config.household, household=household)
    )
    state.error = None
    shell.refresh_inputs()
    shell.refresh_banner()


def _toggle_remortgage(shell: Any, on: bool) -> None:
    state = shell.state
    assert state.config is not None and state.baseline is not None
    mortgage = state.config.household.household.mortgage
    if mortgage is None or on == (mortgage.remortgage is not None):
        return
    if on:
        remortgage = _REMORTGAGE.pop(shell, None)
        if remortgage is None:
            loaded_home = state.baseline.household.household.mortgage
            loaded = None if loaded_home is None else loaded_home.remortgage
            remortgage = loaded if loaded is not None else _example_remortgage()
    else:
        if mortgage.remortgage is not None:
            _REMORTGAGE[shell] = mortgage.remortgage
        remortgage = None
    _set_mortgage(shell, replace(mortgage, remortgage=remortgage))


def clear_home_switches(shell: Any) -> None:
    """Forget remortgage and paydown values kept while those switches were off."""
    _REMORTGAGE.pop(shell, None)
    _PAYDOWN.pop(shell, None)


def _toggle_paydown(shell: Any, form: Any, on: bool) -> None:
    state = shell.state
    assert state.config is not None
    mortgage = state.config.household.household.mortgage
    if mortgage is None:
        return
    remortgage = mortgage.remortgage
    if remortgage is None or on == paydown_on(remortgage):
        return
    if on:
        restored = _PAYDOWN.pop(shell, None) or _example_remortgage()
        remortgage = replace(
            remortgage,
            ltv_pot_monthly_gbp=restored.ltv_pot_monthly_gbp,
            target_ltv=restored.target_ltv,
            ltv_mode=restored.ltv_mode,
            lump_trigger_gbp=restored.lump_trigger_gbp,
        )
    else:
        _PAYDOWN[shell] = remortgage
        remortgage = replace(remortgage, ltv_pot_monthly_gbp=0.0, target_ltv=1.0)
    form._paydown_off = not on
    _set_mortgage(shell, replace(mortgage, remortgage=remortgage))


def _home_body(form: Any) -> ui.element | None:
    group = form._group_elements.get("Current home and mortgage")
    if group is None:
        return None
    return next((child for child in group[0] if "hp-fields" in child.classes), None)


def hide_paydown(form: Any) -> None:
    """Hide paydown fields while the paydown switch is off."""
    hidden = bool(getattr(form, "_paydown_off", False))
    heading = getattr(form, "_paydown_heading", None)
    if heading is not None:
        heading.set_visibility(not hidden)
    if not hidden:
        return
    for name in PAYDOWN_FIELDS:
        control = form._controls.get(("mortgage", "remortgage", name))
        if control is not None:
            control.element.set_visibility(False)


def attach_home(shell: Any, form: Any) -> None:
    """Add remortgaging, the remortgage note, and the optional paydown switch."""
    body = _home_body(form)
    if body is None:
        return
    mortgage = form.value.mortgage
    if mortgage is None:
        return
    remortgage = mortgage.remortgage
    form._paydown_off = remortgage is not None and not paydown_on(remortgage)
    none = form._controls.get(("mortgage", "remortgage"))
    if none is not None:
        none.element.set_visibility(False)
    payment = form._controls.get(("mortgage", "monthly_payment_gbp"))
    with body:
        remortgage_box = box("hp-field hp-wide")
        with remortgage_box:
            remortgage_switch = ui.checkbox(
                "Remortgage this home",
                value=remortgage is not None,
                on_change=lambda e: _toggle_remortgage(shell, bool(e.value)),
            )
            remortgage_switch.mark("remortgage-on")
            remortgage_switch.props["aria-label"] = "Remortgage this home"
        note = text(REMORTGAGE_NOTE, "hp-note")
        paydown_box = box("hp-field hp-wide")
        with paydown_box:
            paydown_switch = ui.checkbox(
                "Pay down the mortgage at the next remortgage",
                value=paydown_on(remortgage),
                on_change=lambda e: _toggle_paydown(shell, form, bool(e.value)),
            )
            paydown_switch.mark("paydown-on")
            paydown_switch.props["aria-label"] = "Pay down the mortgage at the next remortgage"

    def place(element: ui.element, after: ui.element) -> ui.element:
        element.move(body, list(body).index(after) + 1)
        return element

    cursor = payment.element if payment is not None else remortgage_box
    if payment is not None:
        cursor = place(remortgage_box, payment.element)
    first = form._controls.get(("mortgage", "remortgage", "fixed_until"))
    if first is not None:
        with body:
            heading = text("Remortgaging", "hp-sub")
        cursor = place(heading, cursor)
        for name in ("fixed_until", "interval_months"):
            control = form._controls.get(("mortgage", "remortgage", name))
            if control is not None:
                cursor = place(control.element, cursor)
        cursor = place(note, cursor)
        cursor = place(paydown_box, cursor)
        with body:
            paydown_heading = text("Paydown", "hp-sub")
        form._paydown_heading = paydown_heading
        cursor = place(paydown_heading, cursor)
        for name in PAYDOWN_FIELDS:
            control = form._controls.get(("mortgage", "remortgage", name))
            if control is not None:
                cursor = place(control.element, cursor)
    else:
        place(note, cursor)
        paydown_box.set_visibility(False)
    paydown_box.set_visibility(remortgage is not None)
    hide_paydown(form)
