"""The `job` life-event primitive."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields, replace
from itertools import pairwise
from typing import TYPE_CHECKING, Any, ClassVar

import numpy as np

from household_planner.config import (
    EQUITY_INDICES,
    MONTH_OF_YEAR,
    NON_NEGATIVE,
    POSITIVE,
    SHARE,
    GrowthSetting,
    Rule,
    check_event_growth,
    check_event_values,
)
from household_planner.events.base import (
    Claim,
    EventConfig,
    Month,
    MonthContext,
    Phase,
    ResolvedEvent,
    RunContext,
    ScenarioView,
    event_error,
)
from household_planner.growth import YearlyGrowth
from household_planner.investments import ShareAward
from household_planner.ledger import Ledger

if TYPE_CHECKING:
    from household_planner.engine import MonthState, RunState

PAY_RULES = ("full", "flat_salary")
INCOME_CAP_ACTIVE = "income_cap_active"
"""Fact holding the set of members whose income cap is active this month."""
PARENTAL_LEAVE = "parental_leave"
"""Fact mapping each member on leave this month to a `LeaveFact`."""


@dataclass(frozen=True)
class IncomeCap:
    """An income cap held by extra pension contributions.

    Attributes:
        enabled: Whether the cap applies.
        cap_gbp: Annual income cap.
        end: First month the cap no longer applies, or `None` for the whole job.
    """

    enabled: bool
    cap_gbp: float
    end: Month | None


@dataclass(frozen=True)
class JobConfig:
    """Settings of a `job` event.

    `salary_growth_mean`, `bonus_target_pct`, `employee_pension_pct`, `employer_pension_pct`,
    `salary_sacrifice`, `paid_parental_leave_weeks`, and `rsu_total_usd` may be `None`, which
    means none. Without `salary_growth_mean`, salary growth has no variation either. The
    settings listed in `DEPENDENTS` may be `None` only while their main setting is `None`.
    RSUs convert at the market assumptions' `usd_to_gbp`.

    `growth` optionally replaces `salary_growth_mean` and `salary_growth_std`. `bonus_variation`
    optionally turns random bonuses on or off. It defaults to off when `growth` is set.
    With saved investment fits, `rsu_index` optionally chooses the equity index RSUs follow,
    and `rsu_company_std` optionally adds yearly company-specific variation.
    """

    member: str
    base_salary_gbp: float
    salary_growth_mean: float | None
    salary_growth_std: float | None
    bonus_target_pct: float | None
    bonus_std: float | None
    bonus_max_pct: float | None
    bonus_month_of_year: int | None
    employee_pension_pct: float | None
    employer_pension_pct: float | None
    salary_sacrifice: bool | None
    paid_parental_leave_weeks: int | None
    rsu_total_usd: float | None
    rsu_vest_years: int | None
    rsu_cliff_months: int | None
    income_cap: IncomeCap
    pay_rules: str
    bonus_net_share: float
    growth: GrowthSetting | None = None
    bonus_variation: bool | None = None
    rsu_index: str | None = None
    rsu_company_std: float | None = None


RULES: dict[str, Rule] = {
    "base_salary_gbp": NON_NEGATIVE,
    "salary_growth_std": NON_NEGATIVE,
    "bonus_target_pct": NON_NEGATIVE,
    "bonus_std": NON_NEGATIVE,
    "bonus_max_pct": NON_NEGATIVE,
    "bonus_month_of_year": MONTH_OF_YEAR,
    "employee_pension_pct": SHARE,
    "employer_pension_pct": SHARE,
    "paid_parental_leave_weeks": NON_NEGATIVE,
    "rsu_total_usd": NON_NEGATIVE,
    "rsu_cliff_months": NON_NEGATIVE,
    "bonus_net_share": SHARE,
    "rsu_index": (
        lambda v: v is None or v in EQUITY_INDICES,
        f"must be one of: {', '.join(EQUITY_INDICES)}.",
    ),
    "rsu_company_std": (lambda v: v is None or v >= 0, "must be 0 or more."),
}

DEPENDENTS: dict[str, tuple[str, ...]] = {
    "salary_growth_mean": ("salary_growth_std",),
    "bonus_target_pct": ("bonus_std", "bonus_max_pct", "bonus_month_of_year"),
    "rsu_total_usd": ("rsu_vest_years", "rsu_cliff_months"),
}
"""Settings that depend on a main setting and are required once it is filled."""

_EMPTY: dict[str, float | int | bool] = {
    "salary_growth_mean": 0.0,
    "salary_growth_std": 0.0,
    "bonus_target_pct": 0.0,
    "bonus_std": 0.0,
    "bonus_max_pct": 0.0,
    "bonus_month_of_year": 0,
    "employee_pension_pct": 0.0,
    "employer_pension_pct": 0.0,
    "salary_sacrifice": False,
    "paid_parental_leave_weeks": 0,
    "rsu_total_usd": 0.0,
    "rsu_vest_years": 0,
    "rsu_cliff_months": 0,
}
"""Values that stand in for empty settings while a job runs."""


class _FilledJob(JobConfig):
    """A job's settings with every empty one replaced by its stand-in value."""

    salary_growth_mean: float
    salary_growth_std: float
    bonus_target_pct: float
    bonus_std: float
    bonus_max_pct: float
    bonus_month_of_year: int
    employee_pension_pct: float
    employer_pension_pct: float
    salary_sacrifice: bool
    paid_parental_leave_weeks: int
    rsu_total_usd: float
    rsu_vest_years: int
    rsu_cliff_months: int


def _filled(config: JobConfig) -> _FilledJob:
    """Return a job's settings with each empty one replaced by its stand-in value."""
    values = {f.name: getattr(config, f.name) for f in fields(JobConfig)}
    values |= {name: value for name, value in _EMPTY.items() if values[name] is None}
    return _FilledJob(**values)


@dataclass(frozen=True)
class LeaveFact:
    """A member's parental leave in one month."""

    months_elapsed: int
    unpaid_monthly_pay_gbp: float


def extra_sacrifice(gross: np.ndarray, employee_pension_pct: float, cap_gbp: float) -> np.ndarray:
    """Return the extra annual sacrifice that holds income at the cap."""
    return np.maximum(0.0, gross * (1.0 - employee_pension_pct) - cap_gbp)


def _cap_end(event: ResolvedEvent[JobConfig], scenario: ScenarioView) -> int | None:
    """Resolve the end of an enabled income cap."""
    cap = event.config.income_cap
    if not cap.enabled or cap.end is None:
        return None
    return scenario.resolve_month(cap.end, event.id, "config.income_cap.end")


class JobInstance:
    """A `job` event bound to a run."""

    def __init__(
        self, event: ResolvedEvent[JobConfig], run: RunState, n_paths: int, cap_end: int | None
    ) -> None:
        config = self._config = _filled(event.config)
        self._grows = event.config.salary_growth_mean is not None
        self._has_bonus = event.config.bonus_target_pct is not None
        self._start = event.timing.start
        self._run = run
        self._draws = run.draws.for_member(config.member)
        self._n_paths = n_paths
        self._cap_end = cap_end
        self._gross = np.full(n_paths, config.base_salary_gbp)
        self._paid_months = config.paid_parental_leave_weeks / run.priors.weeks_per_month
        growth = config.growth
        self._growth = (
            None if growth is None else YearlyGrowth(growth, self._draws, "job.salary_growth")
        )
        investments = getattr(getattr(run, "macro", None), "investments", None)
        self._award = (
            ShareAward(
                investments,
                self._draws,
                run.priors.usd_to_gbp,
                config.rsu_index,
                config.rsu_company_std,
            )
            if investments is not None and config.rsu_total_usd > 0
            else None
        )

    def _cap_active(self, month: int) -> bool:
        """Return whether the income cap applies in `month`."""
        return self._config.income_cap.enabled and (self._cap_end is None or month < self._cap_end)

    def step(self, phase: Phase, month: MonthContext) -> None:
        """Grow pay, publish the income cap, or record this month's income."""
        state: MonthState = month.state
        config = self._config
        elapsed = month.month - self._start
        if phase is Phase.PAY_GROWTH:
            if self._growth is not None:
                self._gross *= self._growth.step(elapsed, state.inflation)
            elif self._grows and config.pay_rules == "full" and elapsed > 0 and elapsed % 12 == 0:
                self._gross *= 1.0 + self._draws.normal(
                    "job.salary_growth", config.salary_growth_mean, config.salary_growth_std
                )
        elif phase is Phase.PLANS:
            if self._cap_active(month.month):
                state.ledger.facts.setdefault(INCOME_CAP_ACTIVE, set()).add(config.member)
        elif phase is Phase.INCOME:
            if config.pay_rules == "full":
                self._full_pay(month.month, state.ledger)
            else:
                self._flat_pay(month.month, state.ledger)

    def _bonus(self) -> np.ndarray:
        """Draw the bonus as a share of salary."""
        config = self._config
        varies = config.growth is None if config.bonus_variation is None else config.bonus_variation
        bonus = (
            self._draws.normal("job.bonus", config.bonus_target_pct, config.bonus_std)
            if varies
            else np.full(self._n_paths, config.bonus_target_pct)
        )
        return np.clip(
            bonus,
            0.0,
            config.bonus_max_pct,
        )

    def _on_leave(self, net: np.ndarray, ledger: Ledger) -> np.ndarray:
        """Replace net pay with unpaid leave pay once paid leave has run out."""
        leave = ledger.facts.get(PARENTAL_LEAVE, {}).get(self._config.member)
        if leave is not None and leave.months_elapsed >= self._paid_months:
            return np.full(self._n_paths, leave.unpaid_monthly_pay_gbp)
        return net

    def _rsu(self, elapsed: int) -> np.ndarray:
        """Return the value of RSUs vesting this month."""
        config = self._config
        priors = self._run.priors
        if self._award is not None:
            self._award.advance(elapsed)
        if (
            config.rsu_total_usd > 0
            and config.rsu_cliff_months <= elapsed <= config.rsu_vest_years * 12
            and elapsed % 12 == 0
        ):
            if self._award is not None:
                return (config.rsu_total_usd / config.rsu_vest_years) * (
                    self._award.pounds_per_dollar()
                )
            multiplier = np.clip(
                self._draws.normal(
                    "job.rsu", priors.rsu_value_multiplier_mean, priors.rsu_value_multiplier_std
                ),
                *priors.rsu_value_multiplier_bounds,
            )
            return (config.rsu_total_usd / config.rsu_vest_years) * priors.usd_to_gbp * multiplier
        return np.zeros(self._n_paths)

    def _full_pay(self, month: int, ledger: Ledger) -> None:
        """Record pay under the `full` rules."""
        config = self._config
        jur = self._run.jurisdiction
        gross = self._gross
        kept = 1.0 - self._run.priors.spillover_tax_rate
        cap_active = self._cap_active(month)

        rsu = self._rsu(month - self._start)
        bonus = (
            self._bonus()
            if config.bonus_target_pct > 0 and month % 12 == config.bonus_month_of_year
            else np.zeros(self._n_paths)
        )
        sacrifice = (
            extra_sacrifice(gross, config.employee_pension_pct, config.income_cap.cap_gbp)
            if cap_active
            else np.zeros(self._n_paths)
        )
        net_yr, employee_yr = jur.net_pay(
            gross, config.employee_pension_pct, sacrifice, config.salary_sacrifice
        )
        net = self._on_leave(net_yr / 12.0, ledger)
        pension_raw = (employee_yr + gross * config.employer_pension_pct) / 12.0
        if cap_active:
            pension_raw += gross * bonus + rsu
        else:
            net += (gross * bonus + rsu) * kept

        allowance = jur.annual_pension_allowance / 12.0
        ledger.add_income(config.member, net)
        ledger.add_pension(config.member, np.minimum(pension_raw, allowance))
        ledger.add_spillover(np.maximum(0.0, pension_raw - allowance) * kept)

    def _flat_pay(self, month: int, ledger: Ledger) -> None:
        """Record pay under the `flat_salary` rules."""
        config = self._config
        salary = config.base_salary_gbp if self._growth is None else self._gross
        bonus = (
            self._bonus()
            if self._has_bonus and month % 12 == config.bonus_month_of_year
            else np.zeros(self._n_paths)
        )
        net_yr, employee_yr = self._run.jurisdiction.net_pay(
            np.full(self._n_paths, salary),
            config.employee_pension_pct,
            0.0,
            config.salary_sacrifice,
        )
        net = self._on_leave(net_yr / 12.0, ledger) + salary * bonus * config.bonus_net_share
        ledger.add_income(config.member, net)
        ledger.add_pension(
            config.member, (employee_yr + salary * config.employer_pension_pct) / 12.0
        )


class JobPrimitive:
    """One member's employment for the event's months."""

    type: ClassVar[str] = "job"
    config_type: ClassVar[type] = JobConfig
    phases: ClassVar[tuple[Phase, ...]] = (Phase.PAY_GROWTH, Phase.PLANS, Phase.INCOME)

    def milestones(self, event: EventConfig[JobConfig]) -> Mapping[str, int]:
        """Return no extra milestones."""
        return {}

    def claims(self, event: EventConfig[JobConfig]) -> tuple[Claim, ...]:
        """Return no claims, because a later job replaces an earlier one."""
        return ()

    def arrange(
        self,
        events: tuple[ResolvedEvent[Any], ...],
        scenario: str,
        starting: frozenset[str],
    ) -> tuple[ResolvedEvent[Any], ...]:
        """End each job when the same member's next job starts.

        Args:
            events: The scenario's resolved events.
            scenario: Name of the scenario, used in errors.
            starting: Ids of the current jobs, which a job at month 0 replaces.

        Returns:
            The events with each replaced job ending at its successor's start.

        Raises:
            ConfigError: If two new jobs of one member start in the same month.
        """
        by_member: dict[str, list[ResolvedEvent[Any]]] = {}
        for event in events:
            if event.type == self.type:
                by_member.setdefault(event.config.member, []).append(event)
        ends: dict[str, int] = {}
        for jobs in by_member.values():
            jobs.sort(key=lambda e: (e.timing.start, e.id not in starting))
            for job, successor in pairwise(jobs):
                start = successor.timing.start
                if start == job.timing.start and job.id not in starting:
                    raise event_error(
                        scenario,
                        successor.id,
                        "timing.start",
                        f"starts in the same month as event '{job.id}' for the same member.",
                    )
                if job.timing.end is None or job.timing.end > start:
                    ends[job.id] = start
        return tuple(
            replace(event, timing=replace(event.timing, end=ends[event.id]))
            if event.id in ends
            else event
            for event in events
        )

    def validate(self, event: ResolvedEvent[JobConfig], scenario: ScenarioView) -> None:
        """Check the job's values, its pay rules, and an enabled income cap's end."""
        config = event.config
        for main, dependents in DEPENDENTS.items():
            if getattr(config, main) is None:
                continue
            for name in dependents:
                if getattr(config, name) is None:
                    raise scenario.error(event.id, f"config.{name}", f"is required with {main}.")
        filled = _filled(config)
        rules = RULES | {"rsu_vest_years": POSITIVE if filled.rsu_total_usd > 0 else NON_NEGATIVE}
        check_event_values(filled, rules, scenario.name, event.id)
        check_event_growth(config.growth, scenario.name, event.id)
        if config.income_cap.enabled:
            check_event_values(
                config.income_cap,
                {"cap_gbp": NON_NEGATIVE},
                scenario.name,
                event.id,
                "config.income_cap",
            )
        if config.pay_rules not in PAY_RULES:
            raise scenario.error(event.id, "config.pay_rules", "must be full or flat_salary.")
        if config.pay_rules == "flat_salary":
            if filled.rsu_total_usd != 0.0:
                raise scenario.error(event.id, "config.rsu_total_usd", "must be 0 for flat_salary.")
            if config.income_cap.enabled:
                raise scenario.error(
                    event.id, "config.income_cap.enabled", "must be false for flat_salary."
                )
        _cap_end(event, scenario)

    def bind(self, event: ResolvedEvent[JobConfig], run: RunContext) -> JobInstance:
        """Create the job at its base salary."""
        return JobInstance(event, run.state, run.n_paths, _cap_end(event, run.scenario))
