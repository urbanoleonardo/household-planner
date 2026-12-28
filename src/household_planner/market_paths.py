"""Recording of the market drivers that a simulation run uses each month.

Each driver is one named series of monthly values. Add a driver by declaring it in `DRIVERS`
and observing it from a collector in `COLLECTORS` or from the code that draws it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from enum import StrEnum

import numpy as np

from household_planner.config import BOND_INDEX, ConfigError, MarketPriors, StartingHousehold
from household_planner.draws import DrawSource
from household_planner.house_prices import HOUSE_PRICES, MIN_GROWTH, HousePriceProcess
from household_planner.investments import DEFAULT_PENSION_MIX
from household_planner.macro import CPI, Inflation, InflationProcess, Macro
from household_planner.rates import BANK_RATE, MORTGAGE_SPREAD, SAVINGS_SPREAD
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

`mortgage_rate` is the rate before the loan-to-value spread. `home_value_growth` is the yearly
nominal growth. `rpi` is the month's RPI change and `rpi_trailing` the change over 12 months.
Index returns from fitted investments are monthly returns in each index's own currency. With
fitted investments, `pension_return` follows the default pension mix, and a member's own mix is
recorded as `pension_return.<member>`.
"""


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
        for driver in (CASH_ISA_RATE, HOME_VALUE_GROWTH, MORTGAGE_RATE):
            self.declare(driver, bounded=True)
        if InflationProcess.name in macro.processes:
            self.declare(RPI)
            self.declare(RPI_TRAILING)
        if macro.investments is not None:
            for index in (*macro.investments.order, BOND_INDEX):
                self.declare(index, unit=_MONTHLY)
            for driver in (GILT_YIELD, USD_TO_GBP, FX_CHANGE):
                self.declare(driver)
            self.pensions = tuple(
                m.id
                for m in household.members
                if m.pension_mix and m.pension_mix != DEFAULT_PENSION_MIX
            )
            for member in self.pensions:
                self.declare(f"{PENSION_RETURN}.{member}", unit=_MONTHLY)
        if macro.interest_rates is not None:
            for driver in (BANK_RATE, REFERENCE_MORTGAGE_RATE, SAVINGS_RATE):
                self.declare(driver, bounded=True)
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
    mortgage_cut = bank + rates.paths[MORTGAGE_SPREAD].value < RATE_FLOOR
    savings_cut = bank - rates.paths[SAVINGS_SPREAD].value < RATE_FLOOR
    recorder.observe(BANK_RATE, bank, clipped=bank_cut)
    for driver in (REFERENCE_MORTGAGE_RATE, MORTGAGE_RATE):
        recorder.observe(driver, rates.reference_mortgage_rate, clipped=mortgage_cut)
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
    recorder.observe(HOME_VALUE_GROWTH, annual, clipped=cut)


Collector = Callable[[MarketPathRecorder, Inflation], None]

COLLECTORS: tuple[Collector, ...] = (_inflation, _returns, _rates, _house_prices)
"""Functions that record each month's market drivers after the month settles."""
