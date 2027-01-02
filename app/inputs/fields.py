"""Labels, units, groups, limits, and visibility rules of the app's input fields."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields, replace
from enum import StrEnum
from types import NoneType, UnionType
from typing import Any, Union, cast, get_args, get_origin, get_type_hints

from household_planner import config
from household_planner.events.base import EventConfig, Timing
from household_planner.events.child import ChildConfig, IncomeCap, ParentalLeave
from household_planner.events.housing import NewHomeConfig
from household_planner.events.job import DEPENDENTS, JobConfig
from household_planner.events.spending_change import SpendingChangeConfig
from household_planner.jurisdictions import COUNTRY_NAMES


class Kind(StrEnum):
    """How a field's value is entered."""

    NUMBER = "number"
    RATE = "rate"
    GROWTH = "growth"
    MONTH = "month"
    OFFSET = "offset"
    AGE = "age"
    MONTH_OF_YEAR = "month_of_year"
    SWITCH = "switch"
    TEXT = "text"
    CHOICE = "choice"
    MEMBER = "member"
    SECTION = "section"


@dataclass(frozen=True)
class FieldDef:
    """How one config field appears in a form.

    Attributes:
        label: Label for display.
        kind: How the value is entered.
        unit: Unit shown with the field.
        group: Name of the group holding the field.
        low: Lowest allowed value, in config units.
        high: Highest allowed value, in config units.
        above: Value that the field must exceed, in config units.
        choices: Allowed values and their labels.
        visible: Whether the field applies, given the config object that holds it.
        items: Labels of the entries of a tuple field. `{n}` numbers any further entries.
        readonly: Whether the field is shown without editing.
        subgroup: A collapsed group inside `group` that holds the field.
        variation: Whether the field is a standard deviation.
        optional: Whether the field may be left empty and stored as `null`.
        today: Whether the amount is entered in today's money when the event uses that basis.
        fixed_figure: Whether the amount stays at the figure entered.
        hint: A short explanation shown under the field.
    """

    label: str
    kind: Kind
    unit: str
    group: str = ""
    low: float | None = None
    high: float | None = None
    above: float | None = None
    choices: tuple[tuple[str, str], ...] = ()
    visible: Callable[[Any], bool] | None = None
    items: tuple[str, ...] = ("{n}",)
    readonly: bool = False
    subgroup: str = ""
    variation: bool = False
    optional: bool = False
    today: bool = False
    fixed_figure: bool = False
    hint: str = ""

    def item_label(self, index: int) -> str:
        """Return the label of one entry of a tuple field."""
        if index < len(self.items) and "{n}" not in self.items[index]:
            return f"{self.label}, {self.items[index]}"
        return f"{self.label}, {self.items[-1].format(n=index + 1)}"


def _money(label: str, unit: str = "£", **kw: Any) -> FieldDef:
    return FieldDef(label, Kind.NUMBER, unit, **cast(dict[str, Any], {"low": 0} | kw))


def _monthly(label: str, **kw: Any) -> FieldDef:
    return _money(label, "£ per month", **kw)


def _rate(label: str, unit: str = "% per year", **kw: Any) -> FieldDef:
    return FieldDef(label, Kind.RATE, unit, **kw)


def _share(label: str, unit: str = "% of salary", **kw: Any) -> FieldDef:
    return FieldDef(label, Kind.RATE, unit, **cast(dict[str, Any], {"low": 0, "high": 1} | kw))


def _spread(label: str, unit: str = "% per year", **kw: Any) -> FieldDef:
    return FieldDef(label, Kind.RATE, unit, low=0, variation=True, **kw)


def _growth(label: str, **kw: Any) -> FieldDef:
    return FieldDef(label, Kind.GROWTH, "% per year", **kw)


def _count(label: str, unit: str = "months", **kw: Any) -> FieldDef:
    return FieldDef(label, Kind.NUMBER, unit, **cast(dict[str, Any], {"low": 0} | kw))


def _factor(label: str, unit: str, **kw: Any) -> FieldDef:
    return FieldDef(label, Kind.NUMBER, unit, **kw)


def _month(label: str, **kw: Any) -> FieldDef:
    return FieldDef(label, Kind.MONTH, "calendar month", **kw)


def _offset(label: str, **kw: Any) -> FieldDef:
    return FieldDef(label, Kind.OFFSET, "calendar month", low=0, **kw)


def _age(label: str) -> FieldDef:
    return FieldDef(label, Kind.AGE, "months old", low=0)


def _yearly(label: str, **kw: Any) -> FieldDef:
    return FieldDef(label, Kind.MONTH_OF_YEAR, "month of each year", low=0, high=11, **kw)


def _switch(label: str, **kw: Any) -> FieldDef:
    return FieldDef(label, Kind.SWITCH, "on or off", **kw)


def _choice(label: str, choices: Mapping[str, str], **kw: Any) -> FieldDef:
    return FieldDef(label, Kind.CHOICE, "choice", choices=tuple(choices.items()), **kw)


_MEMBER = FieldDef("Person", Kind.MEMBER, "household member")


def _section(label: str, **kw: Any) -> FieldDef:
    return FieldDef(label, Kind.SECTION, "", **kw)


_BOUNDS = ("low", "high")
SURPRISES = "Variation and surprises"
ESTATE_RPI = "RPI for the estate charge"
HOUSING_MARKET = "Housing and mortgage"
VARIATION_NOTE = "A larger variation means a wider range of outcomes."
MARGIN_LABEL = "Plus or minus"
QUIET_UNITS = frozenset(
    {"text", "choice", "on or off", "calendar month", "household member", "month of each year"}
)
"""Units that add nothing to a field's label."""


def _full(job: JobConfig) -> bool:
    return job.pay_rules == "full"


def _original_pay(job: JobConfig) -> bool:
    return _full(job) and job.growth is None


def _has_growth(job: JobConfig) -> bool:
    return _original_pay(job) and job.salary_growth_mean is not None


def _has_bonus(job: JobConfig) -> bool:
    return job.bonus_target_pct is not None


def _has_rsu(job: JobConfig) -> bool:
    return _full(job) and job.rsu_total_usd is not None


def _added_item(change: SpendingChangeConfig) -> bool:
    return change.action == "add"


def _changed_item(change: SpendingChangeConfig) -> bool:
    return change.action in ("change", "stop")


def _item_level(change: SpendingChangeConfig) -> bool:
    return change.action in ("add", "change")


def bonus_varies(job: JobConfig) -> bool:
    """Return whether a job's bonus varies from year to year."""
    return job.growth is None if job.bonus_variation is None else job.bonus_variation


FLAT_WITH_GROWTH = "Flat salary rules (no RSUs)"
"""The flat salary pay rules choice while a growth setting raises that salary."""


def _bonus_choice(job: JobConfig) -> bool:
    return job.growth is not None or job.bonus_variation is not None


_DEFINITIONS: dict[type, dict[str, dict[str, FieldDef]]] = {
    config.StartingHousehold: {
        "Country": {"country": _choice("Country", COUNTRY_NAMES)},
        "People and current jobs": {
            "members": _section("People and current jobs", items=("Person {n}",)),
            "pension_tax_rate": _share(
                "Tax on pensions in later life",
                "% of pension",
                hint=(
                    "Taken off every pension in the results to allow for tax on withdrawals. "
                    "The 15% default is 20% basic-rate tax after a 25% tax-free share. "
                    "0% shows full balances."
                ),
            ),
        },
        "Current home and mortgage": {
            "mortgage": _section(
                "Current home and mortgage",
                visible=lambda household: household.mortgage is not None,
            ),
        },
        "Rent": {
            "rent": _section("Rent", visible=lambda household: household.rent is not None),
        },
        "Monthly spending": {"spending": _section("Monthly spending")},
        "Emergency fund and savings pots": {
            "emergency_fund": _section("Emergency fund"),
            "savings_pots": _section("Savings pots", items=("Savings pot {n}",)),
        },
        "Starting balances": {
            "starting_balances": _section("Starting balances"),
        },
        "Estate charge": {"estate_charge": _section("Estate charge")},
    },
    config.MemberConfig: {
        "": {
            "id": FieldDef("Id", Kind.TEXT, "identifier", readonly=True),
            "name": FieldDef("Name", Kind.TEXT, "text"),
            "pension_gbp": _money("Pension balance", hint="Enter the full balance before tax."),
            "pension_mix": _section("Pension investments", items=("Holding {n}",)),
            "current_job": _section("Current job"),
        }
    },
    config.LiquidBalances: {
        "": {
            "cash_gbp": _money("Emergency cash"),
            "isa_gbp": _money("ISA"),
            "isa_mix": _section("ISA investments", items=("Holding {n}",)),
        }
    },
    config.Holding: {
        "": {
            "index": _choice(
                "Index",
                {
                    "equity_us_large_cap": "US large-cap equity",
                    "equity_developed": "Developed-market equity",
                    "bond_returns": "Bonds",
                },
            ),
            "weight": _share("Share of the account", "% of account", above=0),
            "annual_fee": _rate("Fund fee", low=0),
            "hedged": _switch("Currency-hedged"),
        }
    },
    config.SpendingConfig: {
        "": {
            "living_monthly_gbp": _monthly("Living costs"),
            "living_growth": _section("Living cost growth"),
            "fixed_bills_monthly_gbp": _monthly("Fixed bills"),
            "fixed_bills_growth": _section("Fixed bill growth"),
            "discretionary_monthly_gbp": _monthly("Discretionary spending"),
            "discretionary_growth": _section("Discretionary spending growth"),
            "living_floor_monthly_gbp": _monthly(
                "Lowest living costs",
                hint="Living costs never fall below this. The figure stays as entered.",
            ),
            "living_noise_std_gbp": _monthly(
                "Monthly variation in living costs",
                subgroup=SURPRISES,
                variation=True,
                visible=lambda s: s.living_growth is None,
                hint="Each month varies on its own, so a costly month does not carry over.",
            ),
            "shock_annual_probability": _rate(
                "Yearly chance of an unexpected cost", "%", low=0, subgroup=SURPRISES
            ),
            "shock_min_gbp": _money("Smallest one-off cost", subgroup=SURPRISES),
            "shock_max_gbp": _money("Largest one-off cost", subgroup=SURPRISES),
            "shock_growth": _section("One-off cost growth", subgroup=SURPRISES),
            "items": _section("Spending items", items=("Spending item {n}",)),
        }
    },
    config.SpendingItem: {
        "": {
            "id": FieldDef("Id", Kind.TEXT, "identifier", readonly=True),
            "name": FieldDef("Name", Kind.TEXT, "text"),
            "monthly_gbp": _monthly("Monthly amount"),
            "growth": _section("Growth"),
            "end": _month("Stops", low=1),
        }
    },
    config.SavingsPot: {
        "": {
            "id": FieldDef("Id", Kind.TEXT, "identifier", readonly=True),
            "name": FieldDef("Name", Kind.TEXT, "text"),
            "monthly_gbp": _monthly("Monthly amount"),
            "target_gbp": _money("Target balance"),
            "start": _month("Starts", low=0),
            "end": _month("Stops", low=1),
            "growth": _section("Growth"),
        }
    },
    config.RentConfig: {
        "": {
            "monthly_gbp": _monthly("Monthly rent"),
        }
    },
    config.LoanConfig: {
        "": {
            "purchase_price_gbp": _money(
                "Home value today",
                above=0,
                hint="Home equity starts from this value minus the outstanding mortgage.",
            ),
            "current_balance_gbp": _money("Outstanding balance"),
            "initial_rate": _rate("Interest rate", low=0),
            "remaining_months": _count("Remaining term", above=0),
            "monthly_payment_gbp": _monthly("Monthly payment"),
            "area": FieldDef("House price area", Kind.TEXT, "text"),
            "property_type": _choice(
                "Property type",
                {
                    "all": "All property types",
                    "detached": "Detached",
                    "semi_detached": "Semi-detached",
                    "terraced": "Terraced",
                    "flat": "Flat",
                },
            ),
            "remortgage": _section("Remortgage"),
        }
    },
    config.EmergencyFundConfig: {
        "": {
            "initial_target_gbp": _money("Emergency fund target"),
            "later_target_gbp": _money("Later target"),
            "switch_month": _month("Later target from", low=0),
            "cash_stress_threshold_gbp": _money("Warn when cash falls below"),
        }
    },
    config.EstateChargeSettings: {
        "": {
            "enabled": _switch("Include in spending"),
            "initial_monthly_gbp": _monthly("Monthly charge"),
            "index_type": _choice(
                "Rises with", {"rpi": "RPI", "cpi": "CPI", "fixed_pct": "A fixed rate"}
            ),
            "fixed_annual_pct": _rate(
                "Fixed annual rise", visible=lambda c: c.index_type == "fixed_pct"
            ),
            "annual_reset_month": _yearly("Resets in"),
        }
    },
    config.MarketPriors: {
        ESTATE_RPI: {
            "cpi_path": _rate("CPI inflation", items=("year {n}",)),
            "cpi_std": _spread("CPI variation"),
            "cpi_bounds": _rate("CPI limit", items=_BOUNDS),
            "rpi_wedge_pre_reform": _rate("RPI above CPI before reform"),
            "rpi_wedge_post_reform": _rate("RPI above CPI after reform"),
            "rpi_reform_month_offset": _month("RPI reform"),
        },
        HOUSING_MARKET: {
            "remortgage_valuation_mean": _factor("Home value at remortgage", "× purchase price"),
            "remortgage_valuation_std": _factor(
                "Home value variation", "× purchase price", low=0, variation=True
            ),
            "remortgage_valuation_bounds": _factor(
                "Home value limit", "× purchase price", items=_BOUNDS
            ),
            "home_value_growth_mean": _growth("Yearly home value growth"),
            "home_value_growth_std": _spread("Home value growth variation"),
            "home_value_growth_bounds": _growth("Home value growth limit", items=_BOUNDS),
            "mortgage_rate_triangle": _rate(
                "Remortgage rate", items=("low", "most likely", "high")
            ),
            "mortgage_rate_mapping_slope": _factor("Remortgage rate sensitivity", "slope"),
            "mortgage_rate_mapping_bounds": _factor(
                "Remortgage rate position", "0 to 1", low=0, high=1, items=_BOUNDS
            ),
            "mortgage_rate_bounds": _rate("New home mortgage rate limit", items=_BOUNDS),
            "min_remaining_term_months": _count("Shortest remaining term", above=0),
            "ltv_report_threshold": _rate("Loan-to-value level to report", "% of home value"),
        },
        "Cash savings": {
            "central_bank_rate_initial": _rate("Central bank rate"),
            "cash_isa_tracker_spread": _rate("Cash ISA rate relative to the bank rate"),
            "cash_isa_rate_floor": _rate("Lowest cash ISA rate"),
        },
        "Investments": {
            "isa_return_mean": _rate("ISA return"),
            "isa_return_std": _spread("ISA return variation"),
            "isa_tail_df": _count(
                "ISA return tail shape (lower means more extreme months)",
                "degrees of freedom",
                above=2,
            ),
            "isa_macro_loading": _factor("ISA response to the macro shock", "factor"),
            "pension_return_mean": _rate("Pension return"),
            "pension_return_std": _spread("Pension return variation"),
            "macro_correlation": _factor("Macro correlation", "correlation", low=-1, high=1),
        },
        "Pay and bills": {
            "rsu_value_multiplier_mean": _factor("RSU value at vesting", "× grant"),
            "rsu_value_multiplier_std": _factor(
                "RSU value variation", "× grant", low=0, variation=True
            ),
            "rsu_value_multiplier_bounds": _factor("RSU value limit", "× grant", items=_BOUNDS),
            "usd_to_gbp": _factor("Pounds per US dollar", "£ per US$", above=0),
            "fixed_bills_cpi_multiplier": _factor("Bill growth", "× CPI"),
            "weeks_per_month": _factor("Weeks in a month", "weeks", above=0),
        },
    },
    EventConfig: {
        "Name and timing": {
            "id": FieldDef("Id", Kind.TEXT, "identifier", readonly=True),
            "type": FieldDef("Type", Kind.TEXT, "event type", readonly=True),
            "name": FieldDef("Name", Kind.TEXT, "text"),
            "timing": _section("Timing"),
        },
        "": {"config": _section("Settings")},
    },
    Timing: {"": {"start": _month("Starts", low=0), "end": _month("Ends", above=0)}},
    JobConfig: {
        "Job": {
            "member": _MEMBER,
            "base_salary_gbp": _money("Base salary", "£ per year", today=True),
            "growth": _section("Yearly growth"),
            "salary_growth_mean": _rate("Salary growth", visible=_original_pay),
            "sign_on_bonus_gbp": _money("Sign-on bonus", today=True),
            "amount_basis": _choice(
                "Amounts are in",
                {"today": "Today's money", "start_month": "Money of the start month"},
            ),
        },
        "Share awards (RSUs)": {
            "rsu_total_usd": _money("Total grant", "US$", visible=_full, today=True),
            "rsu_vest_years": _count("Vesting period", "years", visible=_has_rsu),
            "rsu_cliff_months": _count("Time before first vesting", visible=_has_rsu),
            "rsu_index": _choice(
                "RSU market index",
                {
                    "equity_us_large_cap": "US large-cap equity",
                    "equity_developed": "Developed-market equity",
                },
                visible=_has_rsu,
            ),
            "rsu_company_std": _spread("Company-specific RSU variation", visible=_has_rsu),
        },
        "Annual bonus": {
            "bonus_target_pct": _rate("Share of salary", "% of salary", low=0),
            "bonus_max_pct": _rate("Largest bonus", "% of salary", low=0, visible=_has_bonus),
            "bonus_month_of_year": _yearly("Paid in", visible=_has_bonus),
        },
        "More details": {
            "employee_pension_pct": _share("Employee contribution"),
            "employer_pension_pct": _share("Employer contribution"),
            "salary_sacrifice": _switch("Salary sacrifice"),
            "paid_parental_leave_weeks": _count("Fully paid parental leave", "weeks"),
            "salary_growth_std": _spread("Salary growth variation", visible=_has_growth),
            "bonus_variation": _switch("Vary the bonus each year", visible=_bonus_choice),
            "bonus_std": _spread(
                "Bonus variation",
                "% of salary",
                visible=lambda j: _has_bonus(j) and bonus_varies(j),
            ),
            "pay_rules": _choice(
                "Pay rules",
                {
                    "full": "Salary growth, bonus, and RSUs",
                    "flat_salary": "Flat salary (no growth or RSUs)",
                },
            ),
            "bonus_net_share": _share(
                "Bonus kept after tax", "% of bonus", visible=lambda j: not _full(j)
            ),
        },
    },
    config.CurrentJob: {
        "": {"config": _section("Job")},
        "Job": {"end": _month("Leaves this job", low=1, optional=True)},
    },
    config.GrowthSetting: {
        "": {
            "mode": _choice("Growth", {"fixed": "Fixed", "linked": "Linked"}),
            "driver": _choice(
                "Follows",
                {name: name.upper() for name in config.GROWTH_DRIVERS},
                visible=lambda g: g.mode == "linked",
            ),
            "rate": _rate("Yearly growth", above=-1),
            "variation_std": _spread("Personal variation", "%"),
        }
    },
    IncomeCap: {
        "": {
            "member": _MEMBER,
            "cap_gbp": _money(
                "Yearly income cap",
                "£ per year",
                fixed_figure=True,
                hint="Salary, bonuses, and share awards above this go into the pension.",
            ),
            "start": _month("Cap starts", low=0),
            "end": _month("Cap stops"),
        }
    },
    ChildConfig: {
        "Parental leave per member": {
            "parental_leave": _section("Parental leave", items=("Leave {n}",))
        },
        "Childcare": {
            "childcare_start_age_months": _age("Starts at age"),
            "childcare_end_age_months": _age("Ends at age"),
            "childcare_early_monthly_gbp": _monthly("Early fee"),
            "childcare_late_monthly_gbp": _monthly("Later fee"),
            "childcare_fee_change_age_months": _age("Later fee from age"),
            "growth": _section("Childcare cost growth"),
            "childcare_support_monthly_gbp": _monthly("Childcare support", fixed_figure=True),
            "income_caps": _section("Income caps", items=("Income cap {n}",)),
        },
        "Later costs and savings": {
            "after_childcare_monthly_gbp": _monthly("Costs after childcare"),
            "savings_start_age_months": _age("Savings start at age"),
            "savings_monthly_gbp": _monthly("Child savings"),
        },
    },
    ParentalLeave: {
        "": {
            "member": _MEMBER,
            "months": _count("Length"),
            "unpaid_monthly_pay_gbp": _monthly("Take-home pay after fully paid leave"),
        }
    },
    config.RemortgageConfig: {
        "": {
            "fixed_until": _month("Current fixed rate ends"),
            "ltv_pot_monthly_gbp": _monthly("Monthly saving toward the remortgage paydown"),
            "target_ltv": _share("Target loan-to-value", "% of home value"),
            "interval_months": _count("Later fixed rates last", above=0),
            "ltv_mode": _choice(
                "Lump-sum paydown",
                {
                    "lump_always": "Use the remortgage savings and the ISA to pay down toward the target",
                    "lump_if_under_trigger": "Use the remortgage savings only if the amount needed is within a limit",
                },
            ),
            "lump_trigger_gbp": _money(
                "Paydown limit", visible=lambda r: r.ltv_mode == "lump_if_under_trigger"
            ),
        }
    },
    NewHomeConfig: {
        "Home": {
            "price_gbp": _money("Price", today=True, above=0),
            "selling_cost_rate": _share("Selling costs", "% of the sold home"),
            "amount_basis": _choice(
                "Amounts are in",
                {"today": "Today's money", "start_month": "Money of the start month"},
            ),
        },
        "Mortgage": {
            "max_monthly_mortgage_gbp": _monthly(
                "Highest monthly payment for the next home", today=True
            ),
            "mortgage_term_months": _count("New mortgage term", above=0),
            "max_loan_to_income": _factor(
                "Largest loan based on income",
                "× household salary",
                above=0,
                hint=(
                    "Counts everyone's base salary before tax and leaves out bonuses and share "
                    "awards. Leave empty for no limit."
                ),
            ),
            "max_ltv": _share(
                "Largest loan based on price",
                "% of the price",
                low=None,
                above=0,
                hint="The highest loan-to-value. At 95%, the deposit is at least 5%. "
                "100% removes this limit.",
            ),
        },
        "Moving costs": {
            "move_fees_gbp": _money("Moving fees", today=True),
            "contingency_gbp": _money("Extra savings kept aside", today=True),
        },
        "Budget checks": {
            "earlier_checks": _month("Earlier budget check", items=("{n}",)),
        },
    },
    SpendingChangeConfig: {
        "Spending": {
            "action": _choice(
                "What changes",
                {
                    "add": "Add a spending item",
                    "change": "Change an existing item",
                    "stop": "Stop an existing item",
                },
            ),
            "item": FieldDef("Spending item", Kind.CHOICE, "choice", visible=_changed_item),
            "item_name": FieldDef("New item name", Kind.TEXT, "text", visible=_added_item),
            "monthly_gbp": _monthly("Monthly amount", today=True, visible=_item_level),
            "growth": _section("Growth", visible=_item_level),
            "item_end": _month("Stops", low=1, visible=_item_level),
            "amount_basis": _choice(
                "Amounts are in",
                {"today": "Today's money", "start_month": "Money of the start month"},
                visible=_item_level,
            ),
        },
    },
}

FIELDS: Mapping[type, Mapping[str, FieldDef]] = {
    cls: {
        name: replace(definition, group=group)
        for group, entries in groups.items()
        for name, definition in entries.items()
    }
    for cls, groups in _DEFINITIONS.items()
}
"""The definition of each known field, by config dataclass and field name."""

COLLAPSED_GROUPS = frozenset(
    {
        "Current home and mortgage",
        "Rent",
        "Monthly spending",
        "Emergency fund and savings pots",
        "Starting balances",
        "Estate charge",
        "Share awards (RSUs)",
        "More details",
        "Budget checks",
        SURPRISES,
    }
)
"""Groups that start collapsed."""

SETUP_ORDER = (
    "Country",
    "People and current jobs",
    "Current home and mortgage",
    "Rent",
    "Monthly spending",
    "Emergency fund and savings pots",
    "Starting balances",
    "Estate charge",
)
"""Starting setup sections, in display order."""

OTHER_GROUP = "Other settings"

HIDDEN_VALUES: Mapping[tuple[type, str | int], Any] = {
    (JobConfig, "rsu_total_usd"): 0.0,
}
"""Values the engine requires of fields while they do not apply."""

_REQUIRED_WHEN_SHOWN = frozenset(
    {
        (SpendingChangeConfig, "item"),
        (SpendingChangeConfig, "item_name"),
        (SpendingChangeConfig, "monthly_gbp"),
        (SpendingChangeConfig, "growth"),
        (SpendingChangeConfig, "amount_basis"),
        (config.StartingHousehold, "mortgage"),
    }
)
"""Spending change fields that stay required while their action shows them."""

END_FIELDS = frozenset({(Timing, "end"), (IncomeCap, "end"), (SpendingChangeConfig, "item_end")})
"""Month fields that mark the first inactive month and may stay open."""

EVENT_LABELS: Mapping[str, str] = {
    "job": "New job",
    "child": "Child",
    "new_home": "New home",
    "spending_change": "Spending change",
}
"""Display names of the event types on the timeline and in Add event."""

EVENT_TYPES: Mapping[str, str] = {
    "job": "Replaces one person's job from its start month.",
    "child": "Birth, parental leave, childcare, income caps, and child savings.",
    "new_home": "Buys a home in the start month if the household can afford it.",
    "spending_change": "Adds, changes, or stops a spending item from a later month.",
}
"""Descriptions of the event types offered by Add event, in display order."""

SINGLE_EVENT_TYPES = frozenset({"new_home"})
"""Event types a scenario can hold only once."""

MILESTONE_LABELS: Mapping[str, str] = {
    "start": "Starts",
    "end": "Ends",
    "childcare_start": "Childcare starts",
    "childcare_end": "Childcare ends",
    "savings_start": "Savings start",
}
"""Labels of event milestones."""

_WORDS = {
    "cpi": "CPI",
    "rpi": "RPI",
    "isa": "ISA",
    "ltv": "loan-to-value",
    "rsu": "RSU",
    "id": "Id",
}
_SUFFIXES: tuple[tuple[str, Kind, str], ...] = (
    ("_monthly_gbp", Kind.NUMBER, "£ per month"),
    ("_gbp", Kind.NUMBER, "£"),
    ("_usd", Kind.NUMBER, "US$"),
    ("_pct", Kind.RATE, "%"),
    ("_rate", Kind.RATE, "%"),
    ("_months", Kind.NUMBER, "months"),
    ("_years", Kind.NUMBER, "years"),
    ("_weeks", Kind.NUMBER, "weeks"),
)


def event_label(kind: str) -> str:
    """Return the display name of an event type."""
    return EVENT_LABELS.get(kind, readable(kind))


def readable(name: str) -> str:
    """Turn a config key into a readable label."""
    words = [_WORDS.get(word, word) for word in name.split("_") if word]
    if not words:
        return name
    first = words[0]
    return " ".join([first[:1].upper() + first[1:], *words[1:]])


def _fallback(name: str, value: Any) -> FieldDef:
    """Describe a field that has no definition."""
    sample = value[0] if isinstance(value, tuple) and value else value
    if isinstance(sample, bool):
        return FieldDef(readable(name), Kind.SWITCH, "on or off")
    if isinstance(sample, str):
        return FieldDef(readable(name), Kind.TEXT, "text")
    for suffix, kind, unit in _SUFFIXES:
        if name.endswith(suffix):
            return FieldDef(readable(name.removesuffix(suffix)), kind, unit)
    if isinstance(sample, int | float):
        return FieldDef(readable(name), Kind.NUMBER, "number")
    return FieldDef(readable(name), Kind.SECTION, "")


def _hint_allows_none(owner: Any, name: str) -> bool:
    """Return whether a field's type includes `None`."""
    try:
        hint = get_type_hints(type(owner)).get(name)
    except (NameError, TypeError, AttributeError):
        hint = None
    if hint is None:
        item = next((field for field in fields(owner) if field.name == name), None)
        return bool(item is not None and config.is_optional(item))
    origin = get_origin(hint)
    return origin in (Union, UnionType) and NoneType in get_args(hint)


def field_def(owner: Any, name: str) -> FieldDef:
    """Return the definition of a field of a config object, or a readable fallback."""
    known = FIELDS.get(type(owner), {}).get(name)
    if known is None:
        known = _fallback(name, getattr(owner, name))
    if isinstance(owner, config.GrowthSetting) and name == "rate" and owner.mode == "linked":
        known = replace(known, label=MARGIN_LABEL)
    if (type(owner), name) in END_FIELDS:
        return known
    if (type(owner), name) in _REQUIRED_WHEN_SHOWN:
        return known
    if not known.optional and _hint_allows_none(owner, name):
        known = replace(known, optional=True)
    return known


def job_dependent_required(owner: Any, name: str) -> bool:
    """Return whether a job dependent is required because its main field is filled."""
    if not isinstance(owner, JobConfig):
        return False
    for main, dependents in DEPENDENTS.items():
        if name in dependents:
            return getattr(owner, main) is not None
    return False


_UNSHOWN = frozenset(
    {
        (config.MemberConfig, "current_job"),
        (config.SpendingItem, "id"),
        (config.SavingsPot, "id"),
    }
)
"""Fields that have no form control yet."""

UNUSED_MARKET_FIELDS = frozenset(
    {
        "cpi_path",
        "cpi_std",
        "cpi_bounds",
        "remortgage_valuation_mean",
        "remortgage_valuation_std",
        "remortgage_valuation_bounds",
        "home_value_growth_mean",
        "home_value_growth_std",
        "home_value_growth_bounds",
        "mortgage_rate_triangle",
        "mortgage_rate_mapping_slope",
        "mortgage_rate_mapping_bounds",
        "central_bank_rate_initial",
        "cash_isa_tracker_spread",
        "cash_isa_rate_floor",
        "isa_return_mean",
        "isa_return_std",
        "isa_tail_df",
        "isa_macro_loading",
        "pension_return_mean",
        "pension_return_std",
        "macro_correlation",
        "rsu_value_multiplier_mean",
        "rsu_value_multiplier_std",
        "rsu_value_multiplier_bounds",
    }
)
"""Market assumptions that saved fits replace in every run. Configs keep their values."""


_DEDICATED_OPTIONAL = frozenset(
    {
        (config.SpendingConfig, "living_growth"),
        (config.SpendingConfig, "fixed_bills_growth"),
        (config.SpendingConfig, "discretionary_growth"),
        (config.SpendingConfig, "shock_growth"),
        (config.MemberConfig, "pension_mix"),
        (config.LiquidBalances, "isa_mix"),
        (config.LoanConfig, "area"),
        (config.LoanConfig, "property_type"),
        (config.SavingsPot, "growth"),
        (ChildConfig, "growth"),
        (JobConfig, "growth"),
        (JobConfig, "bonus_variation"),
        (JobConfig, "rsu_index"),
        (JobConfig, "rsu_company_std"),
        (SpendingChangeConfig, "growth"),
    }
)
"""Optional fields that keep their existing on/off controls while empty."""


def field_names(owner: Any) -> tuple[str, ...]:
    """Return a config object's field names, defined ones first in definition order."""
    names = [
        f.name
        for f in fields(owner)
        if (type(owner), f.name) not in _UNSHOWN
        and not (isinstance(owner, config.MarketPriors) and f.name in UNUSED_MARKET_FIELDS)
        and not (getattr(owner, f.name) is None and (type(owner), f.name) in _DEDICATED_OPTIONAL)
    ]
    known = [name for name in FIELDS.get(type(owner), {}) if name in names]
    return (*known, *(name for name in names if name not in known))


JOB_DEPENDENTS = DEPENDENTS
"""Job settings that appear once their main optional field is filled."""


def dependent_defaults(job: JobConfig, main: str) -> dict[str, Any]:
    """Return values for job settings that become required with `main`."""
    if main == "salary_growth_mean":
        return {"salary_growth_std": 0.0}
    if main == "bonus_target_pct":
        target = job.bonus_target_pct or 0.0
        return {"bonus_std": 0.0, "bonus_max_pct": target, "bonus_month_of_year": 0}
    if main == "rsu_total_usd":
        years = 1 if not job.rsu_total_usd else 4
        return {"rsu_vest_years": years, "rsu_cliff_months": 0}
    return {}


def is_visible(definition: FieldDef, owner: Any) -> bool:
    """Return whether a field applies to its config object."""
    return definition.visible is None or definition.visible(owner)


def limit_problem(definition: FieldDef, value: float) -> tuple[str, float] | None:
    """Return the broken limit of a value as a phrase and the limit, or `None`."""
    if definition.above is not None and value <= definition.above:
        return "Must be above", definition.above
    if definition.low is not None and value < definition.low:
        return "Must be at least", definition.low
    if definition.high is not None and value > definition.high:
        return "Must be at most", definition.high
    return None


MODELED_FIELDS: Mapping[tuple[type, str], tuple[str, str, str]] = {
    (config.RentConfig, "monthly_gbp"): ("cpi", "", ""),
    (config.SpendingConfig, "living_monthly_gbp"): ("cpi", "living_growth", ""),
    (config.SpendingConfig, "fixed_bills_monthly_gbp"): ("cpi", "fixed_bills_growth", ""),
    (config.SpendingConfig, "discretionary_monthly_gbp"): ("cpi", "discretionary_growth", ""),
    (config.SpendingConfig, "shock_annual_probability"): ("", "shock_growth", "One-off costs"),
    (config.SpendingItem, "monthly_gbp"): ("", "growth", ""),
    (SpendingChangeConfig, "monthly_gbp"): ("", "growth", "Monthly amount"),
    (config.SavingsPot, "monthly_gbp"): ("", "growth", ""),
    (config.EmergencyFundConfig, "initial_target_gbp"): ("cpi", "", ""),
    (config.EmergencyFundConfig, "later_target_gbp"): ("cpi", "", ""),
    (config.EstateChargeSettings, "index_type"): ("", "", "Estate charge"),
    (ChildConfig, "childcare_early_monthly_gbp"): ("cpi", "growth", "Early childcare fee"),
    (ChildConfig, "childcare_late_monthly_gbp"): ("cpi", "growth", "Later childcare fee"),
    (ChildConfig, "after_childcare_monthly_gbp"): ("cpi", "growth", ""),
    (JobConfig, "base_salary_gbp"): ("", "growth", ""),
    (config.LoanConfig, "purchase_price_gbp"): ("housing", "", ""),
    (config.RemortgageConfig, "interval_months"): (
        "mortgage",
        "",
        "Remortgage rate (Refinance every)",
    ),
    (config.RemortgageConfig, "ltv_pot_monthly_gbp"): (
        "savings",
        "",
        "Monthly saving toward the remortgage paydown",
    ),
}
"""Inputs that can follow an economic driver: default driver, growth setting, and display name."""
