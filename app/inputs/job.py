"""The shared form for a current job and a New job."""

from __future__ import annotations

from dataclasses import replace
from functools import cache, partial
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

from nicegui import ui

from app.adapter import load_inputs
from app.edits import Path, value_at
from app.inputs.fields import HIDDEN_VALUES
from app.inputs.form import month_label
from app.inputs.household import KEEP_IN_PLACE, ON_RESET_ALL, EditableForm
from app.inputs.timing import resolve_link
from app.style import box, button, text
from household_planner.calendar import Calendar
from household_planner.config import ConfigError, CurrentJob, EventHousehold, MemberConfig
from household_planner.events.base import EventConfig
from household_planner.events.child import ChildConfig
from household_planner.events.job import JobConfig
from household_planner.events.scenario import current_jobs, resolve_scenarios

if TYPE_CHECKING:
    from app.layout import Shell

CSS = """
.hp-job-tax { grid-column: 1 / -1; }
.hp-job-row { grid-column: 1 / -1; display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.hp-job-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; }
.hp-job-head .hp-btn { min-height: 40px; }
.hp-job-editor { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.hp-inputs:has(.hp-job-editor) .hp-card,
.hp-inputs:has(.hp-job-editor) .hp-advanced,
.hp-job-editor ~ * { display: none !important; }
.hp-dialog button { min-height: 40px; }
.hp-job-warn { background: #fff4dc; color: #8a5a00; border-radius: 8px; padding: 9px 12px; font-size: 13px; }
.hp-job-warn button { border: 0; background: none; color: inherit; font: inherit; font-weight: 650;
  text-decoration: underline; cursor: pointer; padding: 0; min-height: 32px; }
.hp-job-note { background: var(--soft); color: var(--muted); border-radius: 6px; padding: 8px 10px; font-size: 13px; }
@media (max-width: 860px) { .hp-job-warn button { min-height: 40px; } }
"""

_OPEN: WeakKeyDictionary[Any, str] = WeakKeyDictionary()
_FOCUS = """
setTimeout(() => {
  const field = document.getElementById('ng-%d');
  if (!field) return;
  for (let d = field.closest('details'); d; d = d.parentElement.closest('details')) d.open = true;
  field.scrollIntoView({block: 'center'});
  const widget = field.matches('input, textarea, select')
    ? field
    : field.querySelector('input, textarea, select, .q-checkbox');
  widget?.focus({preventScroll: true});
}, 80)
"""


def form_key(member_id: str) -> str:
    """Return the form key of a member's current job."""
    return f"job.{member_id}"


def pension_empty(job: JobConfig) -> bool:
    """Return whether a job has no pension contributions."""
    return job.employee_pension_pct is None and job.employer_pension_pct is None


def _money(value: float) -> str:
    return f"£{value:,.0f}"


def job_summary(job: CurrentJob) -> str:
    """Return the one-line summary of a current job."""
    config = job.config
    growth = "Flat salary" if config.pay_rules == "flat_salary" else "Current job"
    if config.growth is not None:
        growth = "Yearly growth"
    elif config.salary_growth_mean is not None and config.pay_rules == "full":
        growth = "Salary growth"
    leaves = f" · leaves {job.end}" if job.end is not None else ""
    return f"{_money(config.base_salary_gbp)} a year · {growth}{leaves}"


@cache
def _example() -> EventHousehold:
    return load_inputs().household


def template_job(household: Any, member_id: str) -> CurrentJob:
    """Return a current job copied from another job or the synthetic example."""
    for member in household.members:
        if member.current_job is not None:
            return CurrentJob(
                replace(member.current_job.config, member=member_id, sign_on_bonus_gbp=None),
                None,
            )
    example = _example()
    for member in example.household.members:
        if member.current_job is not None:
            return CurrentJob(
                replace(member.current_job.config, member=member_id, sign_on_bonus_gbp=None),
                None,
            )
    for event in (*example.shared_events, *(e for s in example.scenarios for e in s.events)):
        if event.type == "job" and isinstance(event.config, JobConfig):
            return CurrentJob(replace(event.config, member=member_id, sign_on_bonus_gbp=None), None)
    raise ConfigError("No job is available to copy.")


def _member(household: Any, member_id: str) -> MemberConfig:
    return next(member for member in household.members if member.id == member_id)


def _set_job(config: Any, member_id: str, job: CurrentJob | None) -> Any:
    members = tuple(
        replace(member, current_job=job) if member.id == member_id else member
        for member in config.household.household.members
    )
    inner = replace(config.household.household, members=members)
    return replace(config, household=replace(config.household, household=inner))


def is_open(shell: Shell) -> bool:
    """Return whether a current job editor is open."""
    return shell in _OPEN


def open_job(shell: Shell, member_id: str | None) -> None:
    """Open a current job's editor, or return to Starting setup for `None`."""
    if member_id is None:
        _OPEN.pop(shell, None)
    else:
        from app.inputs import SETUP, show_shared_tab

        shell.state.selected = None
        show_shared_tab(shell, SETUP)
        _OPEN[shell] = member_id
    shell.refresh_inputs()


def add_job(shell: Shell, member_id: str) -> None:
    """Add a current job for one person and open it."""
    state = shell.state
    assert state.config is not None
    household = state.config.household.household
    if _member(household, member_id).current_job is None:
        state.config = _set_job(state.config, member_id, template_job(household, member_id))
        state.error = None
    open_job(shell, member_id)
    shell.refresh_banner()


def remove_job(shell: Shell, member_id: str) -> None:
    """Remove a person's current job."""
    state = shell.state
    assert state.config is not None
    state.config = _set_job(state.config, member_id, None)
    state.error = None
    open_job(shell, None)
    shell.refresh_banner()


def _events_for(config: EventHousehold, scenario: str | None) -> tuple[EventConfig[Any], ...]:
    if scenario is None:
        return config.shared_events
    from app.inputs.editor import known_events

    return known_events(config, scenario)


def _months(
    household: EventHousehold, scenario: str | None, event: EventConfig[Any]
) -> tuple[int, int | None]:
    """Return an event's resolved start and end, falling back when they are unknown."""
    events = _events_for(household, scenario)
    start = resolve_link(events, event.timing.start, household.simulation_months)
    end = resolve_link(events, event.timing.end, household.simulation_months)
    return (0 if start is None else start), end


def job_note(
    household: EventHousehold,
    scenario: str | None,
    member_id: str,
    *,
    event: EventConfig[Any] | None = None,
    calendar: Calendar,
) -> str:
    """Describe how a current job or New job sits among that person's jobs."""
    jobs: list[tuple[int, str, str, int | None]] = []
    member = _member(household.household, member_id)
    if member.current_job is not None:
        jobs.append(
            (
                0,
                f"members.{member_id}.current_job",
                f"{member.name}'s current job",
                member.current_job.end,
            )
        )
    for item in (*current_jobs(household.household), *_events_for(household, scenario)):
        if item.type != "job" or item.config.member != member_id:
            continue
        if item.id.startswith("members."):
            continue
        start, end = _months(household, scenario, item)
        jobs.append((start, item.id, item.name, end))
    jobs.sort(key=lambda row: (row[0], not row[1].startswith("members.")))
    who = member.name
    if event is None:
        start = month_label(calendar.month_at(0))
        line = f"For now, raises and vesting count from {start}, the start of the simulation."
        later = next((row for row in jobs if not row[1].startswith("members.")), None)
        if later is not None:
            line += f" {later[2]} replaces this job in {month_label(calendar.month_at(later[0]))}."
        elif member.current_job is not None and member.current_job.end is not None:
            line += (
                f" {who} has no job from {month_label(calendar.month_at(member.current_job.end))}."
            )
        return line
    index = next((i for i, row in enumerate(jobs) if row[1] == event.id), None)
    start, end = _months(household, scenario, event)
    if index is None:
        line = f"{who} starts this job in {month_label(calendar.month_at(start))}."
    else:
        previous = jobs[index - 1] if index else None
        line = (
            f"Replaces {previous[2]} from {month_label(calendar.month_at(start))}."
            if previous is not None
            else f"{who} starts this job in {month_label(calendar.month_at(start))}."
        )
        following = jobs[index + 1] if index + 1 < len(jobs) else None
        if following is not None:
            line += (
                f" {following[2]} replaces it in {month_label(calendar.month_at(following[0]))}."
            )
        elif end is not None:
            line += f" {who} has no job from {month_label(calendar.month_at(end))}."
    return f"{line} When a job ends, unvested RSUs and any unpaid bonus are lost."


def cap_conflict(
    household: EventHousehold, scenario: str | None, job: JobConfig, start: int, end: int | None
) -> str:
    """Return an income-cap conflict for this job, or an empty string."""
    if job.pay_rules != "flat_salary":
        return ""
    stop = end if end is not None else 10_000
    events = _events_for(household, scenario)
    months = household.simulation_months
    for item in events:
        if item.type != "child" or not isinstance(item.config, ChildConfig):
            continue
        for cap in item.config.income_caps:
            if cap.member != job.member:
                continue
            cap_start = resolve_link(events, cap.start, months) or 0
            cap_end = resolve_link(events, cap.end, months)
            cap_end = 10_000 if cap_end is None else cap_end
            if cap_start < stop and start < cap_end:
                return "An income cap for this person cannot apply while this job uses flat salary."
    return ""


def _open_more(form: EditableForm, field: str) -> None:
    details = form._group_elements.get("More details")
    if details is not None:
        details[0].props("open")
    control = next((c for path, c in form._controls.items() if path[-1] == field), None)
    if control is not None:
        form.shell.root.client.run_javascript(_FOCUS % control.element.id)


def _open_market(shell: Shell) -> None:
    from app.inputs import SETUP, show_shared_tab

    shell.state.selected = None
    show_shared_tab(shell, SETUP)
    open_job(shell, None)
    for element in shell.inputs.descendants():
        if "hp-advanced" in element.classes:
            element.props("open")
    target = next(
        (
            element
            for element in shell.inputs.descendants()
            if "usd_to_gbp" in getattr(element, "_markers", ())
        ),
        None,
    )
    if target is not None:
        shell.root.client.run_javascript(_FOCUS % target.id)


SIGN_ON_NOTE = (
    "A sign-on bonus is paid once in this job's first month, before tax. It is taxed like the "
    "annual bonus. While an income cap applies, the part above the cap goes into the pension, "
    "up to the yearly pension allowance. Anything above that allowance is paid as cash."
)
"""How a New job's sign-on bonus is paid."""

FLAT_SIGN_ON_NOTE = (
    "A sign-on bonus is paid once in this job's first month, before tax. Like the annual "
    "bonus, it keeps the share set in Bonus kept after tax."
)
"""How a sign-on bonus is paid under flat salary rules."""

EXTRA_PAY_TAX = (
    "Taxed on top of salary and any earlier extra pay that year, at the rates that apply to "
    "that income. While an income cap applies, the part above the cap goes into the pension, "
    "up to the yearly allowance."
)
"""How bonuses and share awards are taxed under full pay rules."""

FLAT_BONUS_TAX = "Keeps the share set in Bonus kept after tax under More details."
"""How a bonus is taxed under flat salary rules."""


def decorate(
    shell: Shell,
    form: EditableForm,
    job: JobConfig,
    note: str,
    conflict: str,
    *,
    sign_on: bool = False,
) -> None:
    """Add the job notes, warnings, and market link around a job form."""
    ui.add_css(CSS)
    holder = form._group_elements["Job"][0]
    slot = holder.parent_slot
    assert slot is not None
    parent = slot.parent
    assert parent is not None
    for child in list(parent):
        if "hp-job-notes" in child.classes:
            child.delete()
    rsu = form._group_elements.get("Share awards (RSUs)")
    if rsu is not None:
        for child in list(rsu[0]):
            if "hp-job-rate" in child.classes:
                child.delete()
    with parent:
        banner = box("hp-job-notes")
    banner.move(parent, list(parent).index(holder))
    with banner:
        text(note, "hp-job-note").mark("job-note")
        if sign_on:
            text(
                SIGN_ON_NOTE if job.pay_rules == "full" else FLAT_SIGN_ON_NOTE, "hp-job-note"
            ).mark("job-sign-on")
        if pension_empty(job):
            with box("hp-job-warn").props("role=alert").mark("job-pension"):
                text("No pension contributions. This job adds nothing to the pension. ")
                link = text("Add pension contributions", tag="button")
                link.on("click", partial(_open_more, form, "employee_pension_pct"))
        if job.pay_rules == "flat_salary":
            with box("hp-job-warn").props("role=alert").mark("job-flat"):
                text("Flat salary ignores yearly growth and RSUs. ")
                link = text("Change pay rules", tag="button")
                link.on("click", partial(_open_more, form, "pay_rules"))
        if conflict:
            text(conflict, "hp-job-warn").props("role=alert").mark("job-cap")
    bonus = form._group_elements.get("Annual bonus")
    if bonus is not None:
        body = next(child for child in bonus[0] if "hp-fields" in child.classes)
        for child in list(body):
            if "hp-job-tax" in child.classes:
                child.delete()
        with body:
            note = EXTRA_PAY_TAX if job.pay_rules == "full" else FLAT_BONUS_TAX
            text(note, "hp-job-note hp-job-tax").mark("job-bonus-tax")
    rsu = form._group_elements.get("Share awards (RSUs)")
    if rsu is not None and job.rsu_total_usd is not None and job.pay_rules == "full":
        rate = shell.state.config.market.usd_to_gbp if shell.state.config is not None else 0.0
        with rsu[0], box("hp-job-note hp-job-rate"):
            text(f"Converted at £{rate:.2f} per US$, set in Market assumptions. {EXTRA_PAY_TAX} ")
            market = text("Open Market assumptions", tag="button")
            market.classes("hp-driver-link")
            market.on("click", partial(_open_market, shell)).mark("job-market")


class CurrentJobForm(EditableForm):
    """The edit form of one current job."""

    def _applies(self, path: Path) -> bool:
        return path not in {
            ("config", "member"),
            ("config", "sign_on_bonus_gbp"),
            ("config", "amount_basis"),
        } and super()._applies(path)

    def _settle(self, path: Path, value: Any) -> Any:
        owner = type(value_at(self.value, path[:-1]))
        key = (owner, path[-1])
        if key in HIDDEN_VALUES:
            return HIDDEN_VALUES[key]
        return super()._settle(path, value)


class _JobEditor:
    """Draws the editor of one current job."""

    def __init__(self, shell: Shell, member: MemberConfig) -> None:
        self.shell = shell
        self.member = member
        state = shell.state
        assert state.config is not None and state.baseline is not None
        assert member.current_job is not None
        loaded = next(
            (
                m.current_job
                for m in state.baseline.household.household.members
                if m.id == member.id
            ),
            member.current_job,
        )
        calendar = Calendar(state.period.start)
        with box("hp-job-editor hp-editor"):
            ui.html(CSS, sanitize=False, tag="style")
            with box("hp-editor-head"):
                button("Back to starting setup", partial(open_job, shell, None)).mark("close-job")
                button("Remove job", partial(self._confirm_remove)).mark("remove-job")
                self._reset_all = button("Reset all edits", self._reset_everything)
                self._reset_all.mark("job-reset-all")
            text(f"{member.name}'s current job", "hp-editor-title", "h3")
            text("Current job · Shared setup", "hp-muted")
            self._problem = text("", "hp-timeline-error").props("role=alert")
            self.form = CurrentJobForm(
                shell,
                form_key(member.id),
                loaded or member.current_job,
                member.current_job,
                calendar,
                self.update,
                members=state.config.household.household.members,
            )
        note = job_note(state.config.household, None, member.id, calendar=calendar)
        conflict = cap_conflict(
            state.config.household,
            None,
            member.current_job.config,
            0,
            member.current_job.end,
        )
        decorate(shell, self.form, member.current_job.config, note, conflict)
        self._refresh()
        ui.run_javascript(KEEP_IN_PLACE)

    def update(self, job: CurrentJob) -> None:
        state = self.shell.state
        assert state.config is not None
        job = replace(job, config=replace(job.config, member=self.member.id))
        updated = _set_job(state.config, self.member.id, job)
        state.config = updated
        state.error = None
        self.member = _member(updated.household.household, self.member.id)
        current = self.member.current_job
        assert current is not None
        calendar = Calendar(state.period.start)
        decorate(
            self.shell,
            self.form,
            current.config,
            job_note(updated.household, None, self.member.id, calendar=calendar),
            cap_conflict(updated.household, None, current.config, 0, current.end),
        )
        self._refresh()
        self.shell.refresh_banner()

    def _confirm_remove(self) -> None:
        with ui.dialog() as dialog, ui.card().classes("hp-dialog"):
            text(f"Remove {self.member.name}'s current job?")
            text(f"{self.member.name} will start the simulation without a job.")
            with box("hp-dialog-actions"):
                button("Cancel", dialog.close)
                button("Remove", partial(self._remove, dialog)).mark("confirm-remove-job")
        dialog.open()

    def _remove(self, dialog: ui.dialog) -> None:
        dialog.close()
        remove_job(self.shell, self.member.id)

    def _reset_everything(self) -> None:
        ON_RESET_ALL.get(self.shell, lambda: None)()
        state = self.shell.state
        state.reset_edits()
        state.error = None
        self.shell.refresh_inputs()
        self.shell.refresh_banner()

    def _refresh(self) -> None:
        if self.shell.state.edited:
            self._reset_all.props(remove="disabled")
        else:
            self._reset_all.props("disabled")
        problem = ""
        state = self.shell.state
        assert state.config is not None
        try:
            resolved = resolve_scenarios(state.config.household, current_month=state.current_month)
            for item in resolved:
                item.view(item.simulation_months)
        except ConfigError as error:
            if error.key and f"members.{self.member.id}.current_job" in error.key:
                problem = str(error)
        self._problem.set_text(problem)
        self._problem.set_visibility(bool(problem))


def render_open(shell: Shell) -> bool:
    """Draw the open current job editor, if one is open."""
    member_id = _OPEN.get(shell)
    state = shell.state
    if member_id is None or state.config is None or state.selected is not None:
        return False
    member = next((m for m in state.config.household.household.members if m.id == member_id), None)
    if member is None or member.current_job is None:
        _OPEN.pop(shell, None)
        return False
    _JobEditor(shell, member)
    return True


def attach_rows(shell: Shell, form: EditableForm) -> None:
    """Show each person's current job under People and current jobs."""
    ui.add_css(CSS)
    state = shell.state
    assert state.config is not None
    calendar = Calendar(state.period.start)
    group = form._group_elements.get("People and current jobs")
    if group is None:
        return
    body = next(child for child in group[0] if "hp-fields" in child.classes)
    household = state.config.household.household
    for index, member in enumerate(household.members):
        with body:
            row = box("hp-job-row").mark(f"job-row:{member.id}")
        anchor = form._controls.get(("members", index, "pension_gbp"))
        if anchor is not None:
            row.move(body, list(body).index(anchor.element) + 1)
        with row:
            if member.current_job is None:
                with box("hp-job-head"):
                    text("No current job. A New job event can start one.", "hp-muted")
                    button("Add current job", partial(add_job, shell, member.id)).mark(
                        f"add-job:{member.id}"
                    )
            else:
                summary = job_summary(member.current_job)
                if member.current_job.end is not None:
                    summary = (
                        f"{_money(member.current_job.config.base_salary_gbp)} a year · "
                        f"{'Flat salary' if member.current_job.config.pay_rules == 'flat_salary' else 'Current job'}"
                        f" · leaves {month_label(calendar.month_at(member.current_job.end))}"
                    )
                with box("hp-job-head"):
                    with box():
                        text("Current job", tag="strong")
                        text(summary, "hp-muted")
                    button("Edit job", partial(open_job, shell, member.id)).mark(
                        f"edit-job:{member.id}"
                    )
                if pension_empty(member.current_job.config):
                    text("No pension contributions.", "hp-job-warn")
                conflict = cap_conflict(
                    state.config.household,
                    None,
                    member.current_job.config,
                    0,
                    member.current_job.end,
                )
                if conflict:
                    text(conflict, "hp-job-warn")


def decorate_event(shell: Shell, form: EditableForm, event: EventConfig[Any]) -> None:
    """Add New job notes and warnings to an event editor."""
    if event.type != "job" or not isinstance(event.config, JobConfig):
        return
    state = shell.state
    assert state.config is not None
    calendar = Calendar(state.period.start)
    start, end = _months(state.config.household, state.selected, event)
    decorate(
        shell,
        form,
        event.config,
        job_note(
            state.config.household,
            state.selected,
            event.config.member,
            event=event,
            calendar=calendar,
        ),
        cap_conflict(state.config.household, state.selected, event.config, start, end),
        sign_on=True,
    )
    from app.inputs.amounts import decorate as decorate_amounts
    from app.inputs.editor import resolve

    resolved: int | None = start if isinstance(event.timing.start, int) else None
    try:
        found = next(
            item
            for item in resolve(
                _events_for(state.config.household, state.selected),
                state.selected,
                state.period.months,
            ).events
            if item.id == event.id
        )
        resolved = found.timing.start
    except (ConfigError, StopIteration):
        pass
    decorate_amounts(
        shell,
        form,
        start=resolved,
        calendar=calendar,
        today=event.config.amount_basis == "today",
    )
