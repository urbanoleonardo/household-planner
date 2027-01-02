"""Links between inputs and driver pages, and the Links and checks tab."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields, is_dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Any

import numpy as np
from nicegui import ui

from app.edits import Path, value_at
from app.inputs import growth
from app.inputs.fields import MODELED_FIELDS, field_def
from app.inputs.household import FORMS, EditableForm
from app.models import catalog, page
from app.models.driver import Driver, Fitted, InputLink, Range, number, rate, summarize
from app.models.investments import investment_users
from app.style import box, text
from household_planner import correlations
from household_planner.config import (
    BOND_INDEX,
    EQUITY_INDICES,
    ConfigSet,
    CurrentJob,
    EstateChargeSettings,
    GrowthSetting,
)
from household_planner.events.job import JobConfig
from household_planner.fits import SavedFit, ValidationResult
from household_planner.house_prices import HOUSE_PRICES
from household_planner.investments import DEFAULT_INDEX, EQUITY_CORRELATION, USD_GBP
from household_planner.macro import CPI
from household_planner.rates import BANK_RATE, MORTGAGE_SPREAD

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
    owner = value_at(form.value, path[:-1])
    label = _name(owner, str(path[-1]))
    name = getattr(owner, "name", None) or getattr(form.value, "name", None)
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
    from app.inputs.job import open_job

    shell.show("inputs")
    shell.state.selected = target.scope
    if target.form.startswith("job."):
        open_job(shell, target.form.removeprefix("job."))
    else:
        if target.scope is None:
            from app.inputs import EVENTS, SETUP, show_shared_tab

            show_shared_tab(shell, EVENTS if target.event_id else SETUP)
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
        elif isinstance(value, CurrentJob):
            continue
        elif is_dataclass(value):
            found += _walk(value, here, scope, event, form)
        elif isinstance(value, tuple):
            for i, item in enumerate(value):
                if is_dataclass(item):
                    label_event = item if getattr(item, "name", None) else event
                    found += _walk(item, (*here, i), scope, label_event, form)
    return found


def _current_job_users(config: ConfigSet, driver: str) -> list[InputLink]:
    """Return current-job inputs that follow a driver."""
    found: list[InputLink] = []
    for member in config.household.household.members:
        job = member.current_job
        if job is None:
            continue
        form = f"job.{member.id}"
        settings = job.config
        salary = model_of(settings, "base_salary_gbp")
        if salary == driver:
            found.append(
                InputLink(
                    f"{member.name}'s current job: Base salary",
                    driver,
                    None,
                    None,
                    form,
                    ("config", "base_salary_gbp"),
                )
            )
        if not isinstance(settings, JobConfig):
            continue
        if settings.pay_rules != "full" or not settings.rsu_total_usd:
            continue
        index = settings.rsu_index or DEFAULT_INDEX
        if driver not in (index, USD_GBP):
            continue
        field = "rsu_index" if driver == index and settings.rsu_index else "rsu_total_usd"
        found.append(
            InputLink(
                f"{member.name}'s current job: Share awards (RSUs)",
                driver,
                None,
                None,
                form,
                ("config", field),
            )
        )
    return found


def users_of(config: ConfigSet, driver: str) -> list[InputLink]:
    """Return the inputs of a config set that follow a driver."""
    household = config.household
    found = _walk(household.household, (), None, None, "household")
    found += _current_job_users(config, driver)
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


TAB = "links"
LABEL = "Links and checks"

SHOCKS: Mapping[str, tuple[str, str]] = {
    CPI: ("cpi", "CPI"),
    BANK_RATE: ("policy", "Bank Rate"),
    MORTGAGE_SPREAD: ("mortgage", "Mortgage spread"),
    HOUSE_PRICES: ("housing", "House prices"),
    DEFAULT_INDEX: (DEFAULT_INDEX, "Equity"),
    BOND_INDEX: (BOND_INDEX, "Gilt yield"),
    USD_GBP: (USD_GBP, "Exchange rate"),
}
"""The driver page and short name of each correlated shock."""

CSS = """
.hp-lgrid { border-collapse: separate; border-spacing: 2px; width: 100%; font-size: 12.5px; font-variant-numeric: tabular-nums; }
.hp-lgrid th { padding: 4px; font-weight: 600; color: var(--muted); text-align: center; }
.hp-lgrid th[scope=row] { text-align: left; white-space: nowrap; }
.hp-lgrid td { padding: 7px 4px; text-align: center; border-radius: 4px; }
.hp-lpairs { display: none; }
.hp-lrow { display: flex; flex-direction: column; gap: 6px; border-bottom: 1px solid var(--line); padding-bottom: 10px; min-width: 0; }
.hp-lrow:last-child { border-bottom: 0; padding-bottom: 0; }
.hp button.hp-ldriver { font-size: 15px; }
.hp-linputs { display: flex; flex-wrap: wrap; gap: 2px 14px; }
.hp-linputs button.hp-model-link { font-weight: 500; }
.hp-lscore summary { cursor: pointer; display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; min-height: 40px; }
.hp-lscore summary::before { content: "›"; color: var(--muted); font-weight: 700; }
.hp-lscore[open] summary::before { content: "⌄"; }
.hp-lscore summary { list-style: none; }
.hp-lscore summary::-webkit-details-marker { display: none; }
.hp-lscore .hp-mlist { margin: 8px 0; }
.hp-lcounts { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 4px; }
.hp-lscore .hp-mbadge { align-self: center; padding: 2px 8px; border-radius: 99px; font-size: 12px; }
.hp-lscore summary strong { min-width: 220px; }
@media (max-width: 860px) {
  .hp-lgrid, .hp-lranges { display: none; }
  .hp-lpairs { display: flex; }
  .hp-lscore summary strong { min-width: 0; }
  .hp-linputs { flex-direction: column; gap: 0; }
}
"""


@dataclass(frozen=True)
class Pair:
    """How strongly the shocks of two drivers move together."""

    first: str
    second: str
    values: Range


def pairs(fit: SavedFit) -> list[Pair]:
    """Return every pair of correlated shocks, strongest first."""
    matrix = fit.draws["correlation"]
    names = [SHOCKS[driver][1] for driver in correlations.DRIVERS]
    found = [
        Pair(names[i], names[j], summarize(matrix[:, i, j]))
        for i in range(len(names))
        for j in range(i + 1, len(names))
    ]
    return sorted(found, key=lambda pair: -abs(pair.values.typical))


def together_title(found: list[Pair]) -> str:
    """Describe the strongest link between drivers."""
    top = found[0]
    way = "together" if top.values.typical >= 0 else "in opposite directions"
    return f"{top.first} and {top.second} move {way} most strongly ({number(top.values.typical)})"


def built_in(fits: Mapping[str, SavedFit], pages: Mapping[str, Fitted]) -> list[str]:
    """Describe the links that the fitted models build in directly."""
    found = []
    if "rpi" in pages:
        found.append("RPI inflation is CPI plus a gap.")
    if "policy" in pages:
        found.append("Bank Rate tends to rise when CPI inflation is above its target.")
    if "mortgage" in pages:
        found.append("Mortgage rates are Bank Rate plus a spread.")
    if "savings" in pages:
        found.append("The cash savings rate is Bank Rate minus a spread.")
    if "housing" in pages:
        found.append("House prices add CPI back to their growth after inflation.")
    equity = fits.get(EQUITY_CORRELATION)
    if equity is not None and len(EQUITY_INDICES) == 2:
        value = number(summarize(equity.draws["correlation"][:, 0, 1]).typical)
        found.append(
            f"US large-cap and developed-market equity move together (correlation {value})."
        )
    link = fits.get(correlations.DRIVER)
    if link is not None:
        share = rate(summarize(link.draws["yield_pass_through"]).typical)
        found.append(f"The gilt yield follows Bank Rate, passing on {share} of its changes.")
    return found


def counts(fitted: Fitted) -> dict[str, int]:
    """Count a driver's checks by result."""
    return {s: sum(check.status == s for check in fitted.checks) for s in ("pass", "warn", "fail")}


def totals(fits: Mapping[str, SavedFit], pages: Mapping[str, Fitted]) -> dict[str, int]:
    """Count the checks of every page once, leaving out repeats of the shared equity checks."""
    found = {"pass": 0, "warn": 0, "fail": 0}
    for fitted in pages.values():
        for status, count in counts(fitted).items():
            found[status] += count
    shared = fits.get(EQUITY_CORRELATION)
    shown = sum(index in pages for index in EQUITY_INDICES)
    if shared is not None and shown > 1:
        for check in shared.validation:
            found[check.status] -= shown - 1
    return found


_PAIR = "Correlation of "
_LEVELS = "Correlations between the drivers themselves"
_LEVEL_NAMES: Mapping[str, str] = {
    **{driver: name for driver, (_, name) in SHOCKS.items()},
    "mortgage_rate": "Mortgage rate",
    BOND_INDEX: "Bond returns",
}


def _pair_name(pair: str, names: Mapping[str, str]) -> str:
    return " and ".join(names.get(part, part) for part in pair.split(" and "))


def _plain_check(check: ValidationResult) -> ValidationResult:
    """Name the drivers of a correlations check in plain words."""
    if check.name.startswith(_PAIR):
        names = {driver: name for driver, (_, name) in SHOCKS.items()}
        return replace(check, name=_PAIR + _pair_name(check.name.removeprefix(_PAIR), names))
    if check.name == _LEVELS and "Missed: " in check.detail:
        head, _, rest = check.detail.partition("Missed: ")
        missed, dot, tail = rest.partition(".")
        shown = "; ".join(_pair_name(pair, _LEVEL_NAMES) for pair in missed.split("; "))
        return replace(check, detail=f"{head}Missed: {shown}{dot}{tail}")
    return check


def correlation_page(fit: SavedFit) -> Fitted:
    """Return the checks of the correlations fit."""
    checks = tuple(_plain_check(check) for check in fit.validation)
    return Fitted(fit.data, fit.evidence_strength, checks, (), None, None)


def _section(title: str) -> ui.element:
    card = box("hp-card", "section").mark(f"section:{title}")
    with card:
        text(title, "hp-topic", "h3")
    return card


def _shade(value: float) -> str:
    alpha = min(0.35, abs(value) * 0.7)
    rgb = "31,78,121" if value >= 0 else "179,38,30"
    return f"background: rgba({rgb},{alpha:.2f})"


def _grid(fit: SavedFit) -> None:
    low, median, high = np.percentile(fit.draws["correlation"], [10, 50, 90], axis=0)
    names = [SHOCKS[driver][1] for driver in correlations.DRIVERS]
    with box("hp-lgrid", "table").props('aria-label="Correlations between drivers"'):
        with box(tag="thead"), box(tag="tr"):
            box(tag="td")
            for name in names:
                text(name, tag="th").props("scope=col")
        with box(tag="tbody"):
            for i, name in enumerate(names):
                with box(tag="tr"):
                    text(name, tag="th").props("scope=row")
                    for j, other in enumerate(names):
                        value = float(median[i, j]) + 0.0
                        cell = text(number(value), tag="td").style(_shade(value))
                        cell.props["title"] = (
                            f"{name} and {other}: {number(low[i, j])} to {number(high[i, j])}"
                        )


def _pairs(found: list[Pair], kind: str) -> None:
    with box(f"hp-mlist {kind}", "ul").props('aria-label="Correlations between pairs"'):
        for pair in found:
            values = pair.values
            with box("hp-mused", "li"):
                text(f"{pair.first} and {pair.second}", tag="span")
                text(
                    f"{number(values.typical)} ({number(values.low or 0.0)} to "
                    f"{number(values.high or 0.0)})",
                    "hp-mnum",
                    "span",
                )


def _together(
    fits: Mapping[str, SavedFit], pages: Mapping[str, Fitted], drivers: tuple[Driver, ...]
) -> None:
    with _section("How drivers move together"):
        fit = fits.get(correlations.DRIVER)
        if fit is None:
            text(
                "No saved correlations between drivers are loaded, so each fitted model draws "
                "its own shocks. Save a correlations fit to see how strongly each pair moves "
                "together.",
                "hp-muted",
            )
        else:
            found = pairs(fit)
            text(together_title(found), tag="h3")
            text(
                "Each value is the correlation between two drivers' unexpected yearly moves, "
                "from -1.00 (opposite) to 1.00 (together). Correlations are uncertain, stay constant over time, and only link "
                "moves in the same year.",
                "hp-muted",
            )
            text("Blue moves together and red moves apart.", "hp-muted hp-lranges")
            _grid(fit)
            _pairs(found, "hp-lpairs")
            with box("hp-lscore hp-lranges", "details"):
                text("Show the range of each pair", tag="summary")
                _pairs(found, "")
            text(
                "Values are medians, and each pair's range runs from the 10th to the 90th "
                "percentile. Equity is developed-market equity in US dollars, and the exchange "
                "rate is the change in the dollar against the pound.",
                "hp-muted",
            )
            page.attribution(fit.data)
        direct = built_in(fits, pages)
        if direct:
            text("Built-in links", tag="h3")
            with box("hp-mlist", "ul"):
                for line in direct:
                    text(line, tag="li")
        fixed = [driver.name for driver in drivers if driver.id not in pages]
        if fixed:
            text(f"Left out because they have no saved fit: {', '.join(fixed)}.", "hp-mnote")


def _driver_link(driver: Driver, open_driver: Callable[[str], None], where: str) -> None:
    link = text(driver.name, "hp-model-link hp-ldriver", "button")
    link.props["aria-label"] = f"Open {driver.name}"
    link.on("click", partial(open_driver, driver.id)).mark(f"{where}:{driver.id}")


def _inputs(
    config: ConfigSet,
    pages: Mapping[str, Fitted],
    drivers: tuple[Driver, ...],
    open_driver: Callable[[str], None],
    open_input: Callable[[InputLink], None],
) -> None:
    with _section("Inputs that follow each driver"):
        text(
            "Choose a driver to see its model, or an input below it to edit that input.", "hp-muted"
        )
        with box("hp-mlist", "ul"):
            for driver in drivers:
                users = users_of(config, driver.id)
                with box("hp-lrow", "li").mark(f"users:{driver.id}"):
                    with box("hp-mbadges"):
                        _driver_link(driver, open_driver, "open")
                        if driver.id not in pages:
                            page.status(None)
                    if not users:
                        text("No inputs follow this driver.", "hp-muted")
                        continue
                    if driver.id not in pages and driver.needs_fit:
                        text("Would follow once a saved fit is available:", "hp-muted")
                    with box("hp-linputs"):
                        for user in users:
                            where = "" if user.scope is None else f" ({user.scope})"
                            link = text(f"{user.label}{where}", "hp-model-link", "button")
                            link.props["aria-label"] = f"Edit {user.label}{where} in Inputs"
                            link.on("click", partial(open_input, user))


def _score(name: str, fitted: Fitted, key: str, opener: Callable[[], None] | None = None) -> None:
    tally = counts(fitted)
    with box("hp-lrow hp-lscore", "details").mark(f"score:{key}"):
        with box(tag="summary"):
            text(name, tag="strong")
            page.status(fitted)
            with box("hp-lcounts", "span"):
                for status, label in (("pass", "passed"), ("warn", "warning"), ("fail", "failed")):
                    count = tally[status]
                    word = "warnings" if status == "warn" and count != 1 else label
                    kind = f"hp-{status}" if count else "hp-none"
                    text(f"{count} {word}", f"hp-mbadge {kind}", "span")
        if not fitted.checks:
            text("No checks have run for this driver.", "hp-muted")
        with box("hp-mlist", "ul"):
            order = {"fail": 0, "warn": 1, "pass": 2}
            for check in sorted(fitted.checks, key=lambda c: order[c.status]):
                with box("hp-mcheck", "li"):
                    text(page.CHECK[check.status], f"hp-mbadge hp-{check.status}", "span")
                    with box():
                        text(check.name, tag="strong")
                        text(check.detail, "hp-muted")
        if opener is not None:
            link = text(f"Open {name}", "hp-model-link", "button")
            link.on("click", opener).mark(f"scored:{key}")


def _scorecard(
    fits: Mapping[str, SavedFit],
    pages: Mapping[str, Fitted],
    drivers: tuple[Driver, ...],
    open_driver: Callable[[str], None],
) -> None:
    with _section("Validation scorecard"):
        rows: list[tuple[str, Fitted, str, Callable[[], None] | None]] = [
            (d.name, pages[d.id], d.id, partial(open_driver, d.id))
            for d in drivers
            if d.id in pages
        ]
        link = fits.get(correlations.DRIVER)
        if link is not None:
            rows.append(("Correlations between drivers", correlation_page(link), link.driver, None))
        if not rows:
            text(
                "No fitted drivers to check yet. Checks appear once saved fits are loaded.",
                "hp-muted",
            )
            return
        total = totals(fits, {key: fitted for _, fitted, key, _ in rows})
        text(
            f"{total['pass']} checks passed, {total['warn']} warned, and {total['fail']} failed",
            tag="h3",
        )
        text("Open a row to see each check.", "hp-muted")
        with box("hp-mlist"):
            for name, fitted, key, opener in rows:
                _score(name, fitted, key, opener)


def render(
    config: ConfigSet,
    fits: Mapping[str, SavedFit],
    pages: Mapping[str, Fitted],
    drivers: tuple[Driver, ...],
    open_driver: Callable[[str], None],
    open_input: Callable[[InputLink], None],
) -> None:
    """Draw the Links and checks tab."""
    _together(fits, pages, drivers)
    _inputs(config, pages, drivers, open_driver, open_input)
    _scorecard(fits, pages, drivers, open_driver)
