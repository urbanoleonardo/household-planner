"""The Investments tab: equity and bond returns and the exchange rate from their saved fits."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from functools import cache
from typing import cast

import numpy as np
import yaml

from app.fits import FITS_FOLDER, supports
from app.models.driver import (
    Driver,
    DriverTab,
    Fitted,
    Futures,
    FuturesRequest,
    FuturesSource,
    History,
    InputLink,
    Parameter,
    Range,
    bands,
    number,
    points,
    rate,
    sources,
    summarize,
)
from app.models.inflation import EXAMPLE_FOLDER, EXAMPLE_NOTE, EngineFutures
from household_planner import correlations
from household_planner.calendar import MONTHS_PER_YEAR, Calendar, SimulationPeriod
from household_planner.config import BOND_INDEX, EQUITY_INDICES, ConfigSet, Holding
from household_planner.draws import DrawSource
from household_planner.events.child import ChildConfig
from household_planner.events.job import JobConfig
from household_planner.fits import DataSource, SavedFit, ValidationResult
from household_planner.investment_model import Series, bond_returns, load_gilt_yield
from household_planner.investments import (
    BOND_WALK,
    DEFAULT_INDEX,
    DEFAULT_ISA_MIX,
    DEFAULT_PENSION_MIX,
    EQUITY_CORRELATION,
    FAT_MODELS,
    HOME_CURRENCY,
    INDEX_CURRENCIES,
    USD_GBP,
    InvestmentMonth,
    InvestmentProcess,
    Mix,
)
from household_planner.macro import InflationProcess, build_processes
from household_planner.rates import InterestRatesProcess

HISTORY_FILE = "investments_history.yaml"
"""The synthetic yearly history stored with the example investment fits."""
_FITTED_PATHS = 2_000

_EQUITY_LIMITS = (
    "Each month's return is drawn independently around a long-run average anchored on long "
    "history. Returns are in US dollars before fees and are converted to pounds unless a "
    "holding is currency-hedged. The model gives a plausible range rather than a forecast and "
    "understates extreme months and clusters of volatile months."
)
_INDICES = {
    "equity_us_large_cap": (
        "US large-cap equity",
        "US large-cap equity",
        "US large-cap equity",
        "Kenneth French data library, US large-cap stocks",
        "US large-cap equity stands in for the S&P 500. " + _EQUITY_LIMITS,
    ),
    "equity_developed": (
        "Developed-market equity",
        "Developed-market equity",
        "developed-market equity",
        "Kenneth French data library, developed markets",
        "Developed-market equity covers stock markets across developed countries. "
        + _EQUITY_LIMITS,
    ),
}


def _fixed_equity(config: ConfigSet) -> Range:
    return Range(config.market.isa_return_mean)


def _fixed_accounts(config: ConfigSet) -> str:
    market = config.market
    return (
        f"The ISA and child savings use the ISA return of {rate(market.isa_return_mean)}, "
        f"pensions use the Pension return of {rate(market.pension_return_mean)}, and share "
        f"awards (RSUs) are valued at {market.rsu_value_multiplier_mean:.2f} × their grant. "
        "These are set in Market assumptions (advanced)."
    )


def _fixed_bonds(config: ConfigSet) -> str:
    return (
        "Without a saved fit, pensions use the Pension return of "
        f"{rate(config.market.pension_return_mean)} set in Market assumptions (advanced)."
    )


def _fixed_fx(config: ConfigSet) -> str:
    del config
    return (
        "Without a saved fit, the exchange rate stays unchanged. Each job's share awards "
        "(RSUs) use that job's own pounds per US dollar."
    )


def _equity(index: str) -> Driver:
    name, subject, phrase, source, plain = _INDICES[index]
    unit = f"% per year in {INDEX_CURRENCIES[index]}"
    return Driver(
        index,
        name,
        f"{subject} return",
        phrase,
        source,
        plain,
        _fixed_equity,
        unit=unit,
        basis="in US dollars before fees",
        fixed_basis="from the ISA return assumption",
        fixed_detail=_fixed_accounts,
    )


EQUITY_DRIVERS = tuple(
    _equity(index) for index in sorted(EQUITY_INDICES, key=lambda i: i != DEFAULT_INDEX)
)
BOND_DRIVER = Driver(
    BOND_INDEX,
    "Bond returns",
    "Bond return",
    "bond returns",
    "Bank of England 10-year gilt yield (IUDMNZC)",
    "Bond returns earn the 10-year gilt yield and lose value when that yield rises. The yield "
    "drifts back toward a long-run average. The model leaves out credit risk and the shape of "
    "the yield curve, and understates extreme months. Unless the correlations between drivers are in use, it moves independently of equity and the exchange rate.",
    lambda c: None,
    fixed_detail=_fixed_bonds,
)
FX_DRIVER = Driver(
    USD_GBP,
    "Exchange rate",
    "The dollar's change against the pound",
    "the exchange rate",
    "Bank of England USD/GBP spot rate (XUDLUSS)",
    "The value of one US dollar in pounds wanders with no expected direction. A fall in the "
    "dollar lowers the pound value of unhedged dollar holdings and share awards (RSUs). The "
    "model understates extreme months and, unless the correlations between drivers are in use, moves independently of equity and bonds.",
    lambda c: Range(0.0),
    unit="% change per year",
    basis="change in the dollar against the pound",
    fixed_basis="as an unchanged exchange rate",
    fixed_detail=_fixed_fx,
)
DRIVERS = tuple(
    replace(driver, needs_fit=True) for driver in (*EQUITY_DRIVERS, BOND_DRIVER, FX_DRIVER)
)
_NAMES = {driver.id: driver.name for driver in DRIVERS}
_PHRASES = {driver.id: driver.phrase for driver in DRIVERS}

NOTE = "The planner's simulation uses this same investment process, seed, and number of futures."


class _Run:
    """The engine's investment process, linked to the other drivers when their correlations run."""

    def __init__(self, fits: Mapping[str, SavedFit], draws: DrawSource, period: SimulationPeriod):
        self.draws = draws
        self.linked = correlations.DRIVER in fits
        if self.linked:
            chosen = {name: fit for name, fit in fits.items() if supports(name)}
        else:
            chosen = {name: fits[name] for name in InvestmentProcess.drivers if name in fits}
        processes = build_processes(chosen, draws, Calendar(period.start))
        self.process: InvestmentProcess = processes[InvestmentProcess.name]
        self._inflation = cast(InflationProcess, processes.get(InflationProcess.name))
        self._rates = cast(InterestRatesProcess, processes.get(InterestRatesProcess.name))

    def step(self, month: int) -> InvestmentMonth:
        """Draw the investment drivers of `month`."""
        self.draws.set_month(month)
        if self.linked:
            annual, _ = self._inflation.step(month)
            self._rates.step(month, annual)
        return self.process.step(month)


def _starts(months: int) -> list[int]:
    """Return the first month of each 12-month window, the last ending with the period."""
    starts = list(range(0, months, MONTHS_PER_YEAR))
    if months > MONTHS_PER_YEAR:
        starts[-1] = months - MONTHS_PER_YEAR
    return starts


def _windows(run: _Run, months: int) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
    """Return each driver's log returns over each window and over the whole period."""
    starts = _starts(months)
    n_paths = run.process.correlation.shape[0]
    windows = {d.id: np.zeros((len(starts), n_paths)) for d in DRIVERS}
    totals = {d.id: np.zeros(n_paths) for d in DRIVERS}
    for month in range(months):
        step = run.step(month)
        year = month // MONTHS_PER_YEAR
        inside = [
            i
            for i in (year, year + 1)
            if i < len(starts) and starts[i] <= month < starts[i] + MONTHS_PER_YEAR
        ]
        for name, total in totals.items():
            change = np.log1p(step.fx_change if name == USD_GBP else step.returns[name])
            total += change
            for i in inside:
                windows[name][i] += change
    return windows, totals


class InvestmentFutures:
    """Simulated investment futures from the engine's investment process."""

    def __init__(self, note: str = NOTE) -> None:
        self.note = note
        self._last: tuple[FuturesRequest, dict[str, Futures]] | None = None

    def __call__(self, driver: str, request: FuturesRequest) -> Futures | None:
        if self._last is None or self._last[0] is not request:
            self._last = (request, self._run(request))
        return self._last[1].get(driver)

    def _run(self, request: FuturesRequest) -> dict[str, Futures]:
        period = request.period
        calendar = Calendar(period.start)
        draws = DrawSource(request.seed, request.n_paths)
        run = _Run(request.fits, draws, period)
        process = run.process
        windows, totals = _windows(run, period.months)
        starts = _starts(period.months)
        months = tuple(calendar.month_at(start) for start in starts)
        span = min(period.months, MONTHS_PER_YEAR)
        notes = {USD_GBP: f" Starts at £{process.initial_rate:.2f} per US dollar."}
        linked = ""
        if run.linked:
            linked = " Shocks move together with the other economic drivers."
            notes[BOND_INDEX] = " The gilt yield follows Bank Rate."
        overlap = ""
        if period.months > MONTHS_PER_YEAR and period.months % MONTHS_PER_YEAR:
            overlap = " The last point covers the final 12 months of the simulation."
        return {
            name: Futures(
                months,
                bands(np.expm1(paths)),
                summarize(np.expm1(totals[name] * span / period.months)),
                request.n_paths,
                self.note + linked + notes.get(name, "") + overlap,
                span,
            )
            for name, paths in windows.items()
        }


def _futures_source(futures: FuturesSource) -> FuturesSource:
    """Use the investment process where the Models area passes the engine's default source."""
    if not isinstance(futures, EngineFutures):
        return futures
    return InvestmentFutures(EXAMPLE_NOTE if futures.note == EXAMPLE_NOTE else NOTE)


@cache
def _examples() -> Mapping[str, list[float]]:
    path = EXAMPLE_FOLDER / FITS_FOLDER / HISTORY_FILE
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _observed(
    source: DataSource, fit: SavedFit, gilt: Series | None
) -> tuple[tuple[int, ...], np.ndarray] | None:
    """Return the yearly returns a fit's data shows, if that data is stored."""
    if source.version == "synthetic-1" and source.source in _examples():
        values = np.asarray(_examples()[source.source], dtype=float)
        if values.size * MONTHS_PER_YEAR != source.observations:
            return None
        return tuple(source.start.year + i for i in range(values.size)), values
    if gilt is None or gilt.source != source.source or gilt.version != source.version:
        return None
    first, last = str(source.start), str(source.end)
    if first not in gilt.months or last not in gilt.months:
        return None
    start, end = gilt.months.index(first), gilt.months.index(last) + 1
    if start == 0 or end - start != source.observations or end - start < MONTHS_PER_YEAR:
        return None
    duration = float(np.median(fit.draws["duration"]))
    logs = np.log1p(bond_returns(gilt.values[start - 1], gilt.values[start:end], duration))
    whole = logs.size // MONTHS_PER_YEAR * MONTHS_PER_YEAR
    yearly = np.expm1(logs[logs.size - whole :].reshape(-1, MONTHS_PER_YEAR).sum(axis=1))
    ends = gilt.months[end - whole + MONTHS_PER_YEAR - 1 : end : MONTHS_PER_YEAR]
    return tuple(int(month[:4]) for month in ends), yearly


def _settled(fits: Mapping[str, SavedFit], request: FuturesRequest) -> dict[str, np.ndarray]:
    """Return one year of returns drawn from each fitted distribution at its long-run level."""
    bond = fits[BOND_INDEX]
    link = fits.get(correlations.DRIVER)
    mean = bond.draws["mean"] if link is None else link.draws["yield_mean"]
    level = float(np.median(mean))
    settled = dict(fits) | {BOND_INDEX: replace(bond, initial_state={"gilt_yield": level})}
    draws = DrawSource(request.seed, _FITTED_PATHS)
    _, totals = _windows(_Run(settled, draws, request.period), MONTHS_PER_YEAR)
    return {name: np.expm1(total) for name, total in totals.items()}


def _history(fit: SavedFit, gilt: Series | None, fitted: np.ndarray) -> History | None:
    found = _observed(fit.data[0], fit, gilt)
    if found is None:
        return None
    years, observed = found
    pooled = bands(fitted.reshape(1, -1))
    return History(years, observed, np.repeat(pooled, observed.size, axis=1), float(fitted.mean()))


def _years(value: float) -> str:
    return f"{value:.2f} years"


def _tails(fit: SavedFit) -> list[Parameter]:
    if fit.model not in FAT_MODELS:
        return []
    label = "Tail shape (lower means more extreme months)"
    return [Parameter.of(label, fit.draws["tail_df"], number)]


def _equity_parameters(fit: SavedFit, correlation: SavedFit, order: list[str]) -> list[Parameter]:
    draws = fit.draws
    found = [
        Parameter.of("Long-run average yearly return", np.expm1(draws["mean"])),
        Parameter.of("Yearly variation", draws["shock_scale"], points),
    ]
    i = order.index(fit.driver)
    for j, other in enumerate(order):
        if other != fit.driver:
            label = f"Correlation with {_PHRASES[other]} (-1 to 1)"
            found.append(Parameter.of(label, correlation.draws["correlation"][:, i, j], number))
    return found + _tails(fit)


def _bond_parameters(fit: SavedFit) -> list[Parameter]:
    draws = fit.draws
    found = [Parameter.of("Long-run gilt yield", draws["mean"])]
    if fit.model != BOND_WALK:
        found.append(Parameter.of("Carry-over of the yield from last year", draws["persistence"]))
    found.append(Parameter.of("Yearly variation in the gilt yield", draws["shock_scale"], points))
    found.append(Parameter.of("Bond duration", draws["duration"], _years))
    return found


def _linked_bond_parameters(fit: SavedFit, link: SavedFit) -> list[Parameter]:
    draws = link.draws
    center = rate(correlations.BANK_RATE_CENTER)
    return [
        Parameter.of(f"Long-run gilt yield when Bank Rate is {center}", draws["yield_mean"]),
        Parameter.of(
            "Share of a Bank Rate change passed to the yield", draws["yield_pass_through"]
        ),
        Parameter.of("Carry-over of the yield from last year", draws["yield_persistence"]),
        Parameter.of("Yearly variation in the gilt yield", draws["yield_shock_scale"], points),
        Parameter.of("Bond duration", fit.draws["duration"], _years),
    ]


def _fx_parameters(fit: SavedFit) -> list[Parameter]:
    return [Parameter.of("Yearly variation", fit.draws["shock_scale"], points), *_tails(fit)]


def _readable(check: ValidationResult, page: str) -> ValidationResult:
    """Name the equity indices of a correlation check in plain words for one page."""
    keys = {index.removeprefix("equity_"): _PHRASES[index] for index in EQUITY_INDICES}
    head, colon, rest = check.detail.partition(": ")
    pair = head.split(" and ")
    if not (colon and len(pair) == 2 and all(key in keys for key in pair)):
        if check.name.startswith("Correlation with "):
            return replace(check, name="Correlation between equity indices")
        return check
    shown = [keys[key] for key in pair]
    other = next((name for name in shown if name != _PHRASES[page]), None)
    name = f"Correlation with {other}" if other else check.name
    detail = f"{shown[0]} and {shown[1]}{colon}{rest}"
    return replace(check, name=name, detail=detail[:1].upper() + detail[1:])


def read_investments(
    request: FuturesRequest,
    futures: FuturesSource,
    gilt: Series | None = None,
) -> dict[str, Fitted]:
    """Build the equity, bond, and exchange-rate pages from their saved fits.

    Raises:
        FitError: If the investment fits are incomplete or invalid.
    """
    fits = request.fits
    if not any(name in fits for name in InvestmentProcess.drivers):
        return {}
    order = _Run(fits, DrawSource(request.seed, 1), request.period).process.order
    link = fits.get(correlations.DRIVER)
    source = _futures_source(futures)
    correlation = fits[EQUITY_CORRELATION]
    stored = load_gilt_yield() if gilt is None else gilt
    settled = _settled(fits, request)
    pages: dict[str, Fitted] = {}
    for driver in DRIVERS:
        fit = fits[driver.id]
        checks = fit.validation
        if driver.id in EQUITY_INDICES:
            parameters = _equity_parameters(fit, correlation, order)
            checks += tuple(_readable(check, driver.id) for check in correlation.validation)
        elif driver.id == BOND_INDEX:
            parameters = (
                _bond_parameters(fit) if link is None else _linked_bond_parameters(fit, link)
            )
        else:
            parameters = _fx_parameters(fit)
        pages[driver.id] = Fitted(
            sources((fit,)),
            fit.evidence_strength,
            checks,
            tuple(parameters),
            _history(fit, stored if driver.id == BOND_INDEX else None, settled[driver.id]),
            source(driver.id, request),
            "monthly readings" if len(fit.data) == 1 else "readings",
        )
    return pages


def _exposed(holding: Holding) -> bool:
    return INDEX_CURRENCIES[holding.index] != HOME_CURRENCY and not holding.hedged


def _holding_text(holding: Holding, default: bool) -> str:
    parts = [f"{rate(holding.weight)} of the account"]
    if holding.hedged and INDEX_CURRENCIES[holding.index] != HOME_CURRENCY:
        parts.append("currency-hedged")
    if holding.annual_fee:
        parts.append(f"{rate(holding.annual_fee)} yearly fee")
    if default:
        parts.append("default mix")
    return ", ".join(parts)


def _account(
    label: str,
    chosen: Mix | None,
    fallback: Mix,
    mix: tuple[str | int, ...],
    driver: str,
) -> list[InputLink]:
    """Return an account's links to a driver, pointing at the holding or the mix."""
    holdings = list(enumerate(chosen or fallback))

    def path(i: int) -> tuple[str | int, ...]:
        return (*mix, i, "index") if chosen else mix

    if driver == USD_GBP:
        exposed = [(i, h) for i, h in holdings if _exposed(h)]
        if not exposed:
            return []
        share = rate(sum(h.weight for _, h in exposed))
        text = f"{label} ({share} of the account unhedged in US dollars)"
        return [InputLink(text, driver, None, None, "household", path(exposed[0][0]))]
    return [
        InputLink(
            f"{label} ({_holding_text(h, not chosen)})", driver, None, None, "household", path(i)
        )
        for i, h in holdings
        if h.index == driver
    ]


def investment_users(config: ConfigSet, driver: str) -> list[InputLink]:
    """Return the accounts and share awards of a config set that follow an investment driver."""
    if driver not in _NAMES:
        return []
    household = config.household.household
    isa = household.starting_balances.isa_mix
    found = _account(
        "ISA",
        isa,
        DEFAULT_ISA_MIX,
        ("starting_balances", "isa_mix"),
        driver,
    )
    isa_follows = bool(found)
    for m, member in enumerate(household.members):
        found += _account(
            f"{member.name}'s pension",
            member.pension_mix,
            DEFAULT_PENSION_MIX,
            ("members", m, "pension_mix"),
            driver,
        )
    setup = config.household
    scopes = [(None, setup.shared_events), *((s.name, s.events) for s in setup.scenarios)]
    for scope, events in scopes:
        for event in events:
            form = f"event.{scope}.{event.id}"
            settings = event.config
            if isinstance(settings, ChildConfig):
                if isa_follows and settings.savings_monthly_gbp > 0:
                    label = f"{event.name}: Child savings (same mix as the ISA)"
                    path = ("config", "savings_monthly_gbp")
                    found.append(InputLink(label, driver, scope, event.id, form, path))
            elif isinstance(settings, JobConfig):
                if settings.pay_rules != "full" or settings.rsu_total_usd <= 0:
                    continue
                index = settings.rsu_index or DEFAULT_INDEX
                if driver not in (index, USD_GBP):
                    continue
                field = "usd_to_gbp" if driver == USD_GBP else "rsu_total_usd"
                if driver == index and settings.rsu_index:
                    field = "rsu_index"
                default = "" if settings.rsu_index or driver == USD_GBP else ", default index"
                label = f"{event.name}: Share awards (RSUs){default}"
                found.append(InputLink(label, driver, scope, event.id, form, ("config", field)))
    return found


INVESTMENTS = DriverTab(
    "investments", "Investments", DRIVERS, read_investments, InvestmentProcess.drivers
)
