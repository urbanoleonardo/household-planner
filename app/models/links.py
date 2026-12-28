"""Links between inputs and the driver pages that model them."""

from __future__ import annotations

from dataclasses import fields, is_dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Any

from app.edits import Path, value_at
from app.inputs import growth
from app.inputs.fields import MODELED_FIELDS, field_def
from app.inputs.household import FORMS, EditableForm
from app.models import catalog
from app.models.driver import InputLink
from app.models.investments import investment_users
from app.style import text
from household_planner.config import ConfigSet, EstateChargeSettings, GrowthSetting

if TYPE_CHECKING:
    from app.layout import Shell

LINK = "How this is modeled"
THROUGH = {"policy": {"mortgage": "mortgage rates", "savings": "the cash savings rate"}}
"""Drivers that inputs follow through another driver."""

_FOCUS = """
(() => {
  let tries = 0;
  const focus = () => {
    const field = document.getElementById('ng-%d');
    if (!field || !field.closest('.hp-inputs')?.offsetParent) {
      if (++tries < 40) setTimeout(focus, 50);
      return;
    }
    for (let d = field.closest('details'); d; d = d.parentElement.closest('details')) d.open = true;
    field.scrollIntoView({block: 'center'});
    const link = field.querySelector('.hp-model-link:not(.hidden)')
      || field.nextElementSibling?.querySelector('.hp-driver-link')
      || field.querySelector('input, [role=checkbox]');
    link?.focus({preventScroll: true});
  };
  setTimeout(focus, 150);
})()
"""


def forms(shell: Shell) -> list[EditableForm]:
    """Return the input forms currently drawn."""
    return [
        form
        for form in FORMS.get(shell, [])
        if form._controls and not next(iter(form._controls.values())).element.is_deleted
    ]


def model_of(owner: Any, name: str) -> str:
    """Return the id of the economic driver an input follows, or an empty string."""
    entry = MODELED_FIELDS.get((type(owner), name))
    if entry is None:
        return ""
    default, setting, _ = entry
    if isinstance(owner, EstateChargeSettings):
        return owner.index_type if owner.index_type in ("cpi", "rpi") else ""
    growth: GrowthSetting | None = getattr(owner, setting) if setting else None
    if growth is None:
        return default
    return growth.driver if growth.mode == "linked" else ""


def _name(owner: Any, name: str) -> str:
    return MODELED_FIELDS[(type(owner), name)][2] or field_def(owner, name).label


def _label(form: EditableForm, path: Path) -> str:
    label = _name(value_at(form.value, path[:-1]), str(path[-1]))
    name = getattr(form.value, "name", None)
    return f"{name}: {label}" if isinstance(name, str) else label


def register_pages() -> None:
    """Let growth settings open the driver pages of the Models area."""
    for tab in catalog.TABS:
        for driver in tab.drivers:
            growth.DRIVER_PAGES.setdefault(driver.id, partial(_open_page, driver.id))


def _open_page(driver: str, shell: Shell) -> None:
    shell.models.open_driver(driver)


def _own_link(owner: Any, name: str) -> bool:
    """Return whether a growth setting that is on shows its own link for this input."""
    setting = MODELED_FIELDS.get((type(owner), name), ("", "", ""))[1]
    return bool(setting) and getattr(owner, setting) is not None


def add_links(shell: Shell) -> None:
    """Add or update How this is modeled on each drawn input that follows a driver."""
    for form in forms(shell):
        for path, control in form._controls.items():
            driver = _driver(form, path)
            if driver and _own_link(value_at(form.value, path[:-1]), str(path[-1])):
                driver = ""
            link = next((e for e in control.element if "hp-model-link" in e.classes), None)
            if link is None:
                if not driver:
                    continue
                with control.element:
                    link = text(LINK, "hp-model-link", "button")
                link.props["aria-label"] = f"{LINK}: {_label(form, path)}"
                link.mark(f"model:{'.'.join(map(str, path))}")
                link.on("click", partial(_open, shell, form, path))
            link.set_visibility(bool(driver))


def _driver(form: EditableForm, path: Path) -> str:
    name = path[-1]
    return model_of(value_at(form.value, path[:-1]), name) if isinstance(name, str) else ""


def _open(shell: Shell, form: EditableForm, path: Path) -> None:
    driver = _driver(form, path)
    if not driver:
        return
    event_id = getattr(form.value, "id", None) if form.key.startswith("event.") else None
    target = InputLink(_label(form, path), driver, shell.state.selected, event_id, form.key, path)
    shell.models.open_driver(driver, target)


def return_to(shell: Shell, target: InputLink) -> None:
    """Show an input again and focus its link."""
    from app.inputs.editor import open_event

    shell.show("inputs")
    shell.state.selected = target.scope
    open_event(shell, target.event_id)
    for form in forms(shell):
        control = form._controls.get(target.path) if form.key == target.form else None
        if control is not None:
            shell.root.client.run_javascript(_FOCUS % control.element.id)
            return


def _walk(owner: Any, path: Path, scope: str | None, event: Any, form: str) -> list[InputLink]:
    found: list[InputLink] = []
    for entry in fields(owner):
        value = getattr(owner, entry.name)
        here = (*path, entry.name)
        driver = model_of(owner, entry.name)
        if driver:
            label = _name(owner, entry.name)
            label = label if event is None else f"{event.name}: {label}"
            event_id = None if event is None else event.id
            found.append(InputLink(label, driver, scope, event_id, form, here))
        elif is_dataclass(value):
            found += _walk(value, here, scope, event, form)
    return found


def users_of(config: ConfigSet, driver: str) -> list[InputLink]:
    """Return the inputs of a config set that follow a driver."""
    household = config.household
    found = _walk(household.household, (), None, None, "household")
    scopes = [(None, household.shared_events), *((s.name, s.events) for s in household.scenarios)]
    for scope, events in scopes:
        for event in events:
            found += _walk(event, (), scope, event, f"event.{scope}.{event.id}")
    found += investment_users(config, driver)
    through = THROUGH.get(driver, {})
    return [
        replace(link, label=f"{link.label} (through {through[link.driver]})", driver=driver)
        if link.driver in through
        else link
        for link in found
        if link.driver == driver or link.driver in through
    ]
