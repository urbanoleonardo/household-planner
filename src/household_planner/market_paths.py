"""Recording and supplying the market drivers that a simulation run uses each month.

Each driver is one named series of monthly values. Add a driver by declaring it in `DRIVERS`
and observing it from a collector in `COLLECTORS` or from the code that draws it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from enum import StrEnum
from typing import Any

import numpy as np
from numpy.typing import ArrayLike

from household_planner.calendar import MONTHS_PER_YEAR
from household_planner.config import BOND_INDEX, ConfigError, MarketPriors, StartingHousehold
from household_planner.draws import DrawSource
from household_planner.house_prices import HOUSE_PRICES, MIN_GROWTH, HousePriceProcess
from household_planner.investments import (
    DEFAULT_PENSION_MIX,
    InvestmentMonth,
    InvestmentProcess,
    bond_return,
)
from household_planner.macro import CPI, Inflation, InflationProcess, Macro, Rpi
from household_planner.rates import (
    BANK_RATE,
    LTV_PREMIUM,
    MORTGAGE_SPREAD,
    SAVINGS_SPREAD,
    InterestRatesProcess,
)
from household_planner.result import MarketOutput, MarketPath, MarketPercentiles, MarketUnit


class MarketPathsMode(StrEnum):
    """Which market outputs a run returns."""

    PATHS = "paths"
    PERCENTILES = "percentiles"


ISA_RETURN = "isa_return"
PENSION_RETURN = "pension_return"
CASH_ISA_RATE = "cash_isa_rate"
HOME_VALUE_GROWTH = "home_value_growth"
MORTGAGE_RATE = "mortgage_rate"
RPI = "rpi"
RPI_TRAILING = "rpi_trailing"
GILT_YIELD = "gilt_yield"
USD_TO_GBP = "usd_to_gbp"
FX_CHANGE = "fx_change"
REFERENCE_MORTGAGE_RATE = "reference_mortgage_rate"
SAVINGS_RATE = "savings_rate"
HOUSE_PRICES_REAL = "house_prices_real"
HOUSE_PRICES_NOMINAL = "house_prices_nominal"
PERCENTILES = (10, 50, 90)

_ANNUAL = MarketUnit.ANNUAL_RATE
_MONTHLY = MarketUnit.MONTHLY_RATE

DRIVERS: dict[str, MarketUnit] = {
    CPI: _ANNUAL,
    ISA_RETURN: _MONTHLY,
    PENSION_RETURN: _MONTHLY,
    CASH_ISA_RATE: _ANNUAL,
    HOME_VALUE_GROWTH: _ANNUAL,
    MORTGAGE_RATE: _ANNUAL,
    RPI: _MONTHLY,
    RPI_TRAILING: _ANNUAL,
    GILT_YIELD: _ANNUAL,
    USD_TO_GBP: MarketUnit.GBP_PER_USD,
    FX_CHANGE: _MONTHLY,
    BANK_RATE: _ANNUAL,
    REFERENCE_MORTGAGE_RATE: _ANNUAL,
    SAVINGS_RATE: _ANNUAL,
    HOUSE_PRICES_REAL: _ANNUAL,
    HOUSE_PRICES_NOMINAL: _MONTHLY,
}
"""The unit of each named market driver.

`mortgage_rate` is the rate before the loan-to-value spread and before the bounds on the loan
rate. With fitted interest rates, it and `reference_mortgage_rate` are Bank Rate plus the
mortgage spread, which can be below zero. `home_value_growth` is the yearly
nominal growth. `rpi` is the month's RPI change and `rpi_trailing` the change over 12 months.
Index returns from fitted investments are monthly returns in each index's own currency. With
fitted investments, `pension_return` follows the default pension mix, and a member's own mix is
recorded as `pension_return.<member>`.
"""


def _monthly(annual: np.ndarray) -> np.ndarray:
    return (1.0 + annual) ** (1.0 / MONTHS_PER_YEAR) - 1.0


def _custom_pensions(household: StartingHousehold) -> tuple[str, ...]:
    """Return the members whose pension mix differs from the default."""
    return tuple(
        m.id for m in household.members if m.pension_mix and m.pension_mix != DEFAULT_PENSION_MIX
    )


def _read_only(values: np.ndarray) -> np.ndarray:
    values.flags.writeable = False
    return values


class _Series:
    """The recorded values or percentiles of one driver."""

    def __init__(
        self, unit: MarketUnit, mode: MarketPathsMode, months: int, n_paths: int, bounded: bool
    ) -> None:
        self.unit = unit
        self.bounded = bounded
        self.cut = 0
        self.seen = 0
        self.last = -1
        shape = (months, n_paths) if mode is MarketPathsMode.PATHS else (len(PERCENTILES), months)
        self.data = np.full(shape, np.nan)

    def share(self) -> float | None:
        if not self.bounded:
            return None
        return self.cut / self.seen if self.seen else float("nan")


class MarketPathRecorder:
    """Collects each month's market drivers for one run.

    Creating it attaches it to `macro`, so the code that draws a driver can observe it.

    Args:
        mode: `paths` for every future's values or `percentiles` for monthly percentiles.
        macro: The run's market processes.
        priors: Market assumptions.
        draws: The run's draw source.
        household: The starting household, whose pension mixes are recorded.
        n_paths: Number of simulated futures.
        months: Number of simulated months.

    Raises:
        ConfigError: If `mode` is unknown.
    """

    def __init__(
        self,
        mode: MarketPathsMode | str,
        macro: Macro,
        priors: MarketPriors,
        draws: DrawSource,
        household: StartingHousehold,
        n_paths: int,
        months: int,
    ) -> None:
        try:
            self.mode = MarketPathsMode(mode)
        except ValueError:
            choices = " or ".join(m.value for m in MarketPathsMode)
            raise ConfigError(f"market_paths: must be {choices}.", key="market_paths") from None
        self.macro = macro
        self.priors = priors
        self._draws = draws
        self._n_paths = n_paths
        self._months = months
        self._series: dict[str, _Series] = {}
        self.house_prices: HousePriceProcess | None = macro.processes.get(HOUSE_PRICES)
        self.house_cut = np.zeros(n_paths, dtype=bool)
        self.pensions: tuple[str, ...] = ()
        self._declare_run(household)
        macro.market_paths = self

    def _declare_run(self, household: StartingHousehold) -> None:
        """Declare the drivers this run uses, so months without a value are empty."""
        macro = self.macro
        self.declare(CPI, bounded=InflationProcess.name not in macro.processes)
        self.declare(ISA_RETURN)
        self.declare(PENSION_RETURN)
        for driver in (CASH_ISA_RATE, HOME_VALUE_GROWTH):
            self.declare(driver, bounded=True)
        self.declare(MORTGAGE_RATE, bounded=macro.interest_rates is None)
        if InflationProcess.name in macro.processes:
            self.declare(RPI)
            self.declare(RPI_TRAILING)
        if macro.investments is not None:
            for index in (*macro.investments.order, BOND_INDEX):
                self.declare(index, unit=_MONTHLY)
            for driver in (GILT_YIELD, USD_TO_GBP, FX_CHANGE):
                self.declare(driver)
            self.pensions = _custom_pensions(household)
            for member in self.pensions:
                self.declare(f"{PENSION_RETURN}.{member}", unit=_MONTHLY)
        if macro.interest_rates is not None:
            self.declare(BANK_RATE, bounded=True)
            self.declare(REFERENCE_MORTGAGE_RATE)
            self.declare(SAVINGS_RATE, bounded=True)
        if self.house_prices is not None:
            self.declare(HOUSE_PRICES_REAL, bounded=True)
            self.declare(HOUSE_PRICES_NOMINAL, bounded=True)
            self._watch_house_prices(self.house_prices)

    def _watch_house_prices(self, process: HousePriceProcess) -> None:
        """Note which yearly house price draws fall below the process's floor."""
        rate = process.series[process.driver]
        advance = rate.advance

        def watched() -> np.ndarray:
            value = advance()
            self.house_cut = value < MIN_GROWTH
            return value

        rate.advance = watched

    def declare(self, driver: str, unit: MarketUnit | None = None, bounded: bool = False) -> None:
        """Add a driver to this run's outputs.

        Args:
            driver: The driver's name.
            unit: The driver's unit. Defaults to its entry in `DRIVERS`.
            bounded: Whether a bound can cut off the driver's draws.

        Raises:
            ValueError: If the driver is already declared or has no unit.
        """
        if driver in self._series:
            raise ValueError(f"Market driver '{driver}' is already declared.")
        unit = unit or DRIVERS.get(driver)
        if unit is None:
            raise ValueError(f"Market driver '{driver}' needs a unit.")
        self._series[driver] = _Series(unit, self.mode, self._months, self._n_paths, bounded)

    def observe(
        self,
        driver: str,
        values: np.ndarray | float,
        clipped: np.ndarray | bool | None = None,
    ) -> None:
        """Record a driver's value for the current month.

        Args:
            driver: The driver's name. A driver in `DRIVERS` is declared on first use.
            values: One value, or one per future.
            clipped: Whether each draw was cut off by a bound.

        Raises:
            ValueError: If the driver already has a value this month, the shape is wrong, or
                `clipped` is given for a driver declared without a bound.
        """
        if driver not in self._series:
            self.declare(driver, bounded=clipped is not None)
        series = self._series[driver]
        supplied = self.macro.supplied_paths
        if supplied is not None and driver in supplied.unbounded:
            series.bounded, clipped = False, None
            if driver in supplied:
                values = supplied.now(driver)
        month = self._draws.month
        if series.last == month:
            raise ValueError(f"Market driver '{driver}' already has a value in month {month}.")
        series.last = month
        row = np.broadcast_to(np.asarray(values, dtype=float), (self._n_paths,))
        if self.mode is MarketPathsMode.PATHS:
            series.data[month] = row
        else:
            series.data[:, month] = np.percentile(row, PERCENTILES)
        if series.bounded:
            series.seen += self._n_paths
            if clipped is not None:
                series.cut += int(np.count_nonzero(np.broadcast_to(clipped, (self._n_paths,))))
        elif clipped is not None:
            raise ValueError(f"Market driver '{driver}' was declared without a bound.")

    def record(self, inflation: Inflation) -> None:
        """Record the current month's market drivers. Call it after the month settles."""
        for collect in COLLECTORS:
            collect(self, inflation)

    def outputs(self) -> Mapping[str, MarketOutput]:
        """Return the recorded drivers by name."""
        outputs: dict[str, MarketOutput] = {}
        for driver, series in self._series.items():
            data = _read_only(series.data)
            if self.mode is MarketPathsMode.PATHS:
                outputs[driver] = MarketPath(driver, series.unit, data, series.share())
            else:
                p10, p50, p90 = data
                outputs[driver] = MarketPercentiles(
                    driver, series.unit, p10, p50, p90, series.share()
                )
        return outputs


def _inflation(recorder: MarketPathRecorder, inflation: Inflation) -> None:
    if inflation.rpi is not None:
        recorder.observe(CPI, inflation.annual)
        recorder.observe(RPI, inflation.rpi.monthly)
        recorder.observe(RPI_TRAILING, inflation.rpi.trailing)


def _returns(recorder: MarketPathRecorder, inflation: Inflation) -> None:
    del inflation
    macro = recorder.macro
    recorder.observe(ISA_RETURN, macro.isa_return())
    recorder.observe(PENSION_RETURN, macro.pension_return())
    investments = macro.investments
    if investments is None:
        return
    for member in recorder.pensions:
        recorder.observe(f"{PENSION_RETURN}.{member}", investments.pension_return(member))
    month = investments.current()
    for index, value in month.returns.items():
        recorder.observe(index, value)
    recorder.observe(GILT_YIELD, month.gilt_yield)
    recorder.observe(USD_TO_GBP, month.usd_to_gbp)
    recorder.observe(FX_CHANGE, month.fx_change)


def _rates(recorder: MarketPathRecorder, inflation: Inflation) -> None:
    del inflation
    rates = recorder.macro.interest_rates
    if rates is None:
        priors = recorder.priors
        raw = priors.central_bank_rate_initial + priors.cash_isa_tracker_spread
        floor = priors.cash_isa_rate_floor
        recorder.observe(CASH_ISA_RATE, max(floor, raw), clipped=raw < floor)
        return
    from household_planner.interest_rates_model import RATE_FLOOR

    bank = rates.bank_rate
    bank_cut = rates.paths[BANK_RATE].value < RATE_FLOOR
    mortgage = bank + rates.paths[MORTGAGE_SPREAD].value
    savings_cut = bank - rates.paths[SAVINGS_SPREAD].value < RATE_FLOOR
    recorder.observe(BANK_RATE, bank, clipped=bank_cut)
    for driver in (REFERENCE_MORTGAGE_RATE, MORTGAGE_RATE):
        recorder.observe(driver, mortgage)
    for driver in (SAVINGS_RATE, CASH_ISA_RATE):
        recorder.observe(driver, rates.savings_rate, clipped=savings_cut)


def _house_prices(recorder: MarketPathRecorder, inflation: Inflation) -> None:
    process = recorder.house_prices
    if process is None:
        return
    cut = recorder.house_cut
    recorder.observe(HOUSE_PRICES_REAL, process.real, clipped=cut)
    recorder.observe(HOUSE_PRICES_NOMINAL, process.nominal, clipped=cut)
    annual = (1.0 + process.real) * (1.0 + inflation.annual) - 1.0
    supplied = recorder.macro.supplied_paths
    if supplied is not None and HOUSE_PRICES_NOMINAL in supplied:
        annual = (1.0 + process.nominal) ** MONTHS_PER_YEAR - 1.0
    recorder.observe(HOME_VALUE_GROWTH, annual, clipped=cut)


Collector = Callable[[MarketPathRecorder, Inflation], None]

COLLECTORS: tuple[Collector, ...] = (_inflation, _returns, _rates, _house_prices)
"""Functions that record each month's market drivers after the month settles."""


SuppliedPathMap = Mapping[str, MarketPath | ArrayLike]
"""Market paths by driver name, each a `MarketPath` or an array of shape (months, futures)."""

_ALIASES = ((CASH_ISA_RATE, SAVINGS_RATE), (MORTGAGE_RATE, REFERENCE_MORTGAGE_RATE))


def _error(driver: str, problem: str) -> ConfigError:
    return ConfigError(f"supplied_paths.{driver}: {problem}", key="supplied_paths")


def _run_drivers(macro: Macro, household: StartingHousehold) -> dict[str, MarketUnit]:
    """Return the drivers a run uses, with their units."""
    names = [CPI, ISA_RETURN, PENSION_RETURN, CASH_ISA_RATE, HOME_VALUE_GROWTH, MORTGAGE_RATE]
    if InflationProcess.name in macro.processes:
        names += [RPI, RPI_TRAILING]
    if macro.interest_rates is not None:
        names += [BANK_RATE, REFERENCE_MORTGAGE_RATE, SAVINGS_RATE]
    if HOUSE_PRICES in macro.processes:
        names += [HOUSE_PRICES_REAL, HOUSE_PRICES_NOMINAL]
    if macro.investments is not None:
        names += [GILT_YIELD, USD_TO_GBP, FX_CHANGE]
    drivers = {name: DRIVERS[name] for name in names}
    if macro.investments is not None:
        for index in (*macro.investments.order, BOND_INDEX):
            drivers[index] = _MONTHLY
        for member in _custom_pensions(household):
            drivers[f"{PENSION_RETURN}.{member}"] = _MONTHLY
    return drivers


def _values(driver: str, path: Any, unit: MarketUnit, shape: tuple[int, int]) -> np.ndarray:
    """Return a supplied path as a float array of the run's shape."""
    if path is None:
        raise _error(driver, "the path is missing.")
    if isinstance(path, MarketPercentiles):
        raise _error(driver, "needs per-future paths instead of percentiles.")
    if isinstance(path, MarketPath):
        if path.driver != driver:
            raise _error(driver, f"the path describes driver '{path.driver}'.")
        if path.unit != unit:
            raise _error(driver, f"unit must be {unit.value}, got {path.unit}.")
        path = path.values
        if path is None:
            raise _error(driver, "the path is missing.")
    if np.ma.isMaskedArray(path):
        if np.ma.getmaskarray(path).any():
            raise _error(driver, "has a missing value.")
        path = path.data
    try:
        array = np.asarray(path)
    except ValueError:
        raise _error(driver, f"must be an array of shape {shape}.") from None
    if array.shape != shape:
        raise _error(driver, f"must have shape (months, futures) {shape}, got {array.shape}.")
    if array.dtype == object and any(value is None for value in array.flat):
        raise _error(driver, "has a missing value.")
    if array.dtype.kind not in "iuf":
        raise _error(driver, f"must hold numbers, got {array.dtype}.")
    if array.dtype == np.float64 and not array.flags.writeable:
        return array
    return _read_only(np.array(array, dtype=float))


class SuppliedPaths:
    """Market paths that replace simulated drivers in one run.

    Creating it checks the paths and attaches them to `macro` and its fitted processes.
    Supplied values are used as given. A driver derived from a supplied one follows it unless
    it is supplied too.

    Args:
        paths: Paths by driver name. Each is a `MarketPath` or an array of shape
            (months, futures) in the driver's unit.
        macro: The run's market processes, after the household's mixes and home are set.
        draws: The run's draw source.
        household: The starting household.
        n_paths: Number of simulated futures.
        months: Number of simulated months.

    Raises:
        ConfigError: If a driver is unknown to this run, a path has the wrong shape, or a
            value is missing or not finite.
    """

    def __init__(
        self,
        paths: SuppliedPathMap,
        macro: Macro,
        draws: DrawSource,
        household: StartingHousehold,
        n_paths: int,
        months: int,
    ) -> None:
        if not isinstance(paths, Mapping):
            raise ConfigError(
                "supplied_paths: must map driver names to paths.", key="supplied_paths"
            )
        self.months = months
        self._draws = draws
        self._paths: dict[str, np.ndarray] = {}
        known = _run_drivers(macro, household)
        house = macro.processes.get(HOUSE_PRICES)
        sparse = set()
        if house is None:
            sparse.add(HOME_VALUE_GROWTH)
        if macro.interest_rates is None:
            sparse.add(MORTGAGE_RATE)
        for driver, path in paths.items():
            if driver not in known:
                raise _error(str(driver), "unknown market driver for this run.")
            values = _values(driver, path, known[driver], (months, n_paths))
            if driver in sparse:
                if np.isinf(values).any():
                    raise _error(driver, "values must be finite.")
            else:
                _check_finite(driver, values)
            self._paths[driver] = values
        if macro.interest_rates is not None:
            self._share_aliases()
        self.unbounded = set(self._paths)
        macro.supplied_paths = self

        self._supply_inflation(macro)
        self._supply_returns(macro, _custom_pensions(household))
        if macro.investments is not None:
            self._supply_investments(macro.investments)
        if macro.interest_rates is not None:
            self._supply_rates(macro.interest_rates)
        if house is not None:
            self._supply_house_prices(house)

    def __contains__(self, driver: object) -> bool:
        return driver in self._paths

    def now(self, driver: str) -> np.ndarray:
        """Return a supplied driver's values for the current month."""
        return self._paths[driver][self._draws.month]

    def require(self, driver: str, months: Iterable[int]) -> None:
        """Check that a supplied driver has finite values in the months it is used.

        Raises:
            ConfigError: If a value in those months is missing or not finite.
        """
        if driver in self._paths:
            for month in months:
                _check_finite(driver, self._paths[driver][month], month)

    def cash_isa_rate(self, simulated: float | np.ndarray) -> float | np.ndarray:
        """Return this month's monthly cash ISA rate."""
        if CASH_ISA_RATE in self._paths:
            return _monthly(self.now(CASH_ISA_RATE))
        return simulated

    def _share_aliases(self) -> None:
        """Give both names of one fitted rate the same supplied path."""
        for first, second in _ALIASES:
            if first in self._paths and second in self._paths:
                if not np.array_equal(self._paths[first], self._paths[second]):
                    raise _error(first, f"must match {second}, which is the same rate.")
            elif first in self._paths:
                self._paths[second] = self._paths[first]
            elif second in self._paths:
                self._paths[first] = self._paths[second]

    def _supply_inflation(self, macro: Macro) -> None:
        process: InflationProcess | None = macro.processes.get(InflationProcess.name)
        if process is None:
            if CPI in self._paths:
                fixed = macro._fixed_cpi

                def fixed_cpi(month: int) -> np.ndarray:
                    fixed(month)
                    return self._paths[CPI][month]

                macro._fixed_cpi = fixed_cpi
            return
        if not {CPI, RPI, RPI_TRAILING} & self._paths.keys():
            return
        step = process.step

        def supplied_step(month: int) -> tuple[np.ndarray, Rpi]:
            annual, rpi = step(month)
            monthly, trailing = rpi.monthly, rpi.trailing
            if CPI in self._paths:
                annual = self._paths[CPI][month]
                gap = process.post_reform if month > process._reform else process.pre_reform
                monthly = _monthly(annual + gap.value)
            if RPI in self._paths:
                monthly = self._paths[RPI][month]
            if monthly is not rpi.monthly:
                process._window[month % MONTHS_PER_YEAR] = np.log1p(monthly)
                trailing = np.expm1(process._window.sum(axis=0))
            if RPI_TRAILING in self._paths:
                trailing = self._paths[RPI_TRAILING][month]
            return annual, Rpi(monthly=monthly, trailing=trailing)

        process.step = supplied_step

    def _supply_returns(self, macro: Macro, custom: tuple[str, ...]) -> None:
        for driver in (ISA_RETURN, PENSION_RETURN):
            if driver in self._paths:
                setattr(macro, driver, self._replacing(getattr(macro, driver), driver))
        investments = macro.investments
        if investments is None:
            return
        members = {m: f"{PENSION_RETURN}.{m}" for m in custom}
        if not {PENSION_RETURN, *members.values()} & self._paths.keys():
            return
        pension = investments.pension_return

        def pension_return(member: str | None = None) -> np.ndarray:
            simulated = pension(member)
            driver = members.get(member, PENSION_RETURN) if member is not None else PENSION_RETURN
            return self.now(driver) if driver in self._paths else simulated

        investments.pension_return = pension_return

    def _replacing(self, draw: Callable[[], np.ndarray], driver: str) -> Callable[[], np.ndarray]:
        """Return a draw that still advances the simulated process and gives the supplied value."""

        def replaced() -> np.ndarray:
            draw()
            return self.now(driver)

        return replaced

    def _supply_investments(self, process: InvestmentProcess) -> None:
        indices = [i for i in (*process.order, BOND_INDEX) if i in self._paths]
        if not indices and not {GILT_YIELD, USD_TO_GBP, FX_CHANGE} & self._paths.keys():
            return
        step = process.step

        def supplied_step(month: int) -> InvestmentMonth:
            start_yield = process.bonds.value
            start_rate = process.initial_rate * np.exp(process._fx_log)
            drawn = step(month)
            returns = dict(drawn.returns)
            gilt_yield, rate, change = drawn.gilt_yield, drawn.usd_to_gbp, drawn.fx_change
            if GILT_YIELD in self._paths:
                gilt_yield = process.bonds.value = self._paths[GILT_YIELD][month]
                duration = process.bonds.parameters["duration"]
                returns[BOND_INDEX] = bond_return(start_yield, gilt_yield, duration)
            for index in indices:
                returns[index] = self._paths[index][month]
                if index in process._equity_log:
                    before = process.equity_before[index]
                    process._equity_log[index] = before + np.log1p(returns[index])
            if FX_CHANGE in self._paths:
                change = self._paths[FX_CHANGE][month]
                process._fx_log = process.fx_before + np.log1p(change)
                rate = process.initial_rate * np.exp(process._fx_log)
            if USD_TO_GBP in self._paths:
                rate = self._paths[USD_TO_GBP][month]
                if FX_CHANGE not in self._paths:
                    change = rate / start_rate - 1.0
                process._fx_log = np.log(rate / process.initial_rate)
            process._month = InvestmentMonth(returns, gilt_yield, rate, change)
            return process._month

        process.step = supplied_step

    def _supply_rates(self, rates: InterestRatesProcess) -> None:
        if not {BANK_RATE, SAVINGS_RATE, REFERENCE_MORTGAGE_RATE} & self._paths.keys():
            return
        model = rates._model
        step = rates.step
        if BANK_RATE in self._paths:
            bank_path = rates.paths[BANK_RATE]
            advance = bank_path.advance

            def supplied_advance(driver: np.ndarray | None = None) -> np.ndarray:
                advance(driver)
                bank_path.value = self.now(BANK_RATE)
                return bank_path.value

            bank_path.advance = supplied_advance

        def supplied_step(month: int, cpi: np.ndarray) -> None:
            step(month, cpi)
            if BANK_RATE in self._paths:
                bank = rates.bank_rate = self._paths[BANK_RATE][month]
                rates.reference_mortgage_rate = model.mortgage_rate(
                    bank, rates.paths[MORTGAGE_SPREAD].value
                )
                rates.savings_rate = model.savings_rate(bank, rates.paths[SAVINGS_SPREAD].value)
            if REFERENCE_MORTGAGE_RATE in self._paths:
                rates.reference_mortgage_rate = self._paths[REFERENCE_MORTGAGE_RATE][month]
            if SAVINGS_RATE in self._paths:
                rates.savings_rate = self._paths[SAVINGS_RATE][month]
            rates.savings_monthly = _monthly(rates.savings_rate)

        rates.step = supplied_step
        if REFERENCE_MORTGAGE_RATE in self._paths:

            def mortgage_rate(ltv: np.ndarray) -> np.ndarray:
                premium = rates.paths[LTV_PREMIUM]
                spread = model.ltv_premium(premium.parameters, premium.value, ltv)
                return model.mortgage_rate(rates.reference_mortgage_rate, 0.0, spread)

            rates.mortgage_rate = mortgage_rate

    def _supply_house_prices(self, process: HousePriceProcess) -> None:
        drivers = {HOUSE_PRICES_REAL, HOME_VALUE_GROWTH, HOUSE_PRICES_NOMINAL}
        if not drivers & self._paths.keys():
            return
        self.unbounded |= {HOME_VALUE_GROWTH, HOUSE_PRICES_NOMINAL}
        step = process.step

        def supplied_step(month: int, inflation: Inflation) -> np.ndarray:
            step(month, inflation)
            if HOUSE_PRICES_REAL in self._paths:
                real = self._paths[HOUSE_PRICES_REAL][month]
                process.real = process.series[process.driver].value = real
                process._monthly_real = _monthly(real)
                process.nominal = (1.0 + process._monthly_real) * (1.0 + inflation.monthly) - 1.0
            if HOME_VALUE_GROWTH in self._paths:
                process.nominal = _monthly(self._paths[HOME_VALUE_GROWTH][month])
            if HOUSE_PRICES_NOMINAL in self._paths:
                process.nominal = self._paths[HOUSE_PRICES_NOMINAL][month]
            return process.nominal

        process.step = supplied_step


def _check_finite(driver: str, values: np.ndarray, month: int | None = None) -> None:
    """Refuse missing or infinite values."""
    bad = ~np.isfinite(values)
    if not bad.any():
        return
    index = np.argwhere(bad)[0]
    if month is None:
        month, future = (int(i) for i in index)
    else:
        future = int(index[0])
    raise _error(driver, f"value for month {month}, future {future} is missing or not finite.")
