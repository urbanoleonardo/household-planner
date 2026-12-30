"""Inflation and investment returns for a simulation run."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar

import numpy as np

from household_planner.calendar import MONTHS_PER_YEAR, Calendar, CalendarMonth
from household_planner.config import MarketPriors
from household_planner.correlations import CorrelationProcess
from household_planner.draws import DrawSource
from household_planner.fits import FitError, SavedFit
from household_planner.house_prices import HousePriceProcess
from household_planner.investments import InvestmentProcess
from household_planner.rates import InterestRatesProcess

if TYPE_CHECKING:
    from household_planner.market_paths import MarketPathRecorder, SuppliedPaths

Fits = Mapping[str, SavedFit]

CPI = "cpi"
RPI_GAP_PRE_REFORM = "rpi_gap_pre_reform"
RPI_GAP_POST_REFORM = "rpi_gap_post_reform"
YEARLY_AR1 = "yearly_ar1_normal"
YEARLY_AR1_FAT = "yearly_ar1_student_t"
YEARLY_INDEPENDENT = "yearly_independent_normal"
YEARLY_MODELS = (YEARLY_AR1, YEARLY_AR1_FAT, YEARLY_INDEPENDENT)
# The RPI index is chain-linked in this month, so later monthly changes follow the reform.
RPI_REFORM = CalendarMonth(2030, 2)


@dataclass(frozen=True)
class Rpi:
    """RPI inflation for one simulated month.

    Attributes:
        monthly: RPI change in this month.
        trailing: RPI change over the 12 months through this month.
    """

    monthly: np.ndarray
    trailing: np.ndarray


@dataclass(frozen=True)
class Inflation:
    """CPI inflation for one simulated month.

    Attributes:
        annual: Annual CPI rate drawn for this month.
        monthly: The same rate as a monthly rate.
        cumulative: CPI index since the start of the simulation, including this month.
        rpi: RPI inflation when the run uses saved inflation fits, otherwise `None`.
    """

    annual: np.ndarray
    monthly: np.ndarray
    cumulative: np.ndarray
    rpi: Rpi | None = None


def cash_isa_monthly_rate(priors: MarketPriors) -> float:
    """Return the monthly cash ISA rate, after applying the annual floor."""
    annual = max(
        priors.cash_isa_rate_floor,
        priors.central_bank_rate_initial + priors.cash_isa_tracker_spread,
    )
    return (1.0 + annual) ** (1.0 / 12.0) - 1.0


def _monthly(annual: np.ndarray | float) -> np.ndarray:
    """Convert an annual rate to the monthly rate that compounds to it."""
    return (1.0 + annual) ** (1.0 / 12.0) - 1.0


def sample_parameters(fit: SavedFit, draws: DrawSource) -> dict[str, np.ndarray]:
    """Give each path one joint set of a fit's parameter draws."""
    index = (draws.random(f"macro.{fit.driver}.parameters") * fit.draw_count).astype(int)
    return {name: values[index] for name, values in fit.draws.items()}


def _check_yearly_fit(fit: SavedFit) -> None:
    """Reject a fit that the yearly process cannot run."""
    where = f"fit '{fit.driver}'"
    if fit.model not in YEARLY_MODELS:
        raise FitError(f"{where}: model must be one of {', '.join(YEARLY_MODELS)}.")
    names = ["mean", "persistence", "shock_scale"]
    if fit.model == YEARLY_AR1_FAT:
        names.append("tail_df")
    for name in names:
        if name not in fit.draws or fit.draws[name].ndim != 1:
            raise FitError(f"{where}: draws.{name} must hold one value per draw.")
    persistence = fit.draws["persistence"]
    if np.any((persistence < 0.0) | (persistence >= 1.0)):
        raise FitError(f"{where}: draws.persistence must be at least 0 and below 1.")
    if np.any(fit.draws["shock_scale"] < 0.0):
        raise FitError(f"{where}: draws.shock_scale must be 0 or more.")
    if fit.model == YEARLY_AR1_FAT and np.any(fit.draws["tail_df"] <= 0.0):
        raise FitError(f"{where}: draws.tail_df must be above 0.")
    if fit.driver not in fit.initial_state:
        raise FitError(f"{where}: initial_state.{fit.driver} is required.")


class YearlyRate:
    """A yearly autoregressive rate run from one saved fit.

    Each path keeps one set of fitted parameters and starts from the latest observed value.
    """

    def __init__(self, fit: SavedFit, draws: DrawSource) -> None:
        _check_yearly_fit(fit)
        self._draws = draws
        self._source = f"macro.{fit.driver}.shock"
        self._fat = fit.model == YEARLY_AR1_FAT
        self.parameters = sample_parameters(fit, draws)
        self.initial = fit.initial_state[fit.driver]
        self.value = np.full(self.parameters["mean"].shape, self.initial)

    def advance(self) -> np.ndarray:
        """Draw and return next year's rate."""
        p = self.parameters
        if self._fat:
            shock = self._draws.standard_t(self._source, p["tail_df"])
        else:
            shock = self._draws.normal(self._source, 0.0, 1.0)
        mean = p["mean"]
        self.value = mean + p["persistence"] * (self.value - mean) + p["shock_scale"] * shock
        return self.value


def _check_rate(name: str, rate: np.ndarray | float) -> None:
    if np.any(np.asarray(rate) <= -1.0):
        raise FitError(f"{name} fell to -100% or below. Check the saved inflation fits.")


class InflationProcess:
    """Yearly CPI and RPI from saved fits.

    A new rate is drawn at the start of each simulation year and applied evenly across its
    months. RPI is CPI plus a gap. Monthly RPI changes after `RPI_REFORM` use the post-reform
    gap, so the trailing 12-month RPI phases in over the following year.
    """

    name: ClassVar[str] = "inflation"
    drivers: ClassVar[tuple[str, ...]] = (CPI, RPI_GAP_PRE_REFORM, RPI_GAP_POST_REFORM)

    def __init__(self, fits: Fits, draws: DrawSource, calendar: Calendar) -> None:
        self.cpi, self.pre_reform, self.post_reform = (
            YearlyRate(fits[driver], draws) for driver in self.drivers
        )
        self._reform = calendar.offset_of(RPI_REFORM)
        self._month = 0
        n_paths = self.cpi.value.size
        self._window = np.empty((MONTHS_PER_YEAR, n_paths))
        for offset in range(1 - MONTHS_PER_YEAR, 0):
            gap = self.post_reform if offset > self._reform else self.pre_reform
            observed = self.cpi.initial + gap.initial
            _check_rate("RPI", observed)
            self._window[offset % MONTHS_PER_YEAR] = np.log1p(_monthly(observed))
        _check_rate("CPI", self.cpi.initial)

    def step(self, month: int) -> tuple[np.ndarray, Rpi]:
        """Return this month's annual CPI rate and RPI. Months must be taken in order."""
        if month != self._month:
            raise ValueError(f"The inflation process expects month {self._month}, got {month}.")
        self._month += 1
        if month % MONTHS_PER_YEAR == 0:
            for rate in (self.cpi, self.pre_reform, self.post_reform):
                rate.advance()
            _check_rate("CPI", self.cpi.value)
        gap = self.post_reform if month > self._reform else self.pre_reform
        annual_rpi = self.cpi.value + gap.value
        _check_rate("RPI", annual_rpi)
        monthly = _monthly(annual_rpi)
        self._window[month % MONTHS_PER_YEAR] = np.log1p(monthly)
        return self.cpi.value, Rpi(monthly=monthly, trailing=np.expm1(self._window.sum(axis=0)))


# Processes that saved fits can drive. Each names the drivers it needs.
FITTED_PROCESSES: tuple[type[Any], ...] = (
    CorrelationProcess,
    InflationProcess,
    InvestmentProcess,
    HousePriceProcess,
    InterestRatesProcess,
)


def _drivers(process: type[Any], fits: Fits) -> tuple[str, ...]:
    """Return a process's drivers, or the given fits of a family named by `driver_prefix`."""
    prefix = getattr(process, "driver_prefix", None)
    if prefix is None:
        return process.drivers
    return tuple(driver for driver in fits if driver.startswith(prefix)) or process.drivers


def _require_complete(fits: Fits) -> None:
    """Reject an empty saved-fit set, a partial process, or a missing process."""
    if not fits:
        raise FitError("A run needs a complete saved-fit set.")
    missing_processes = []
    for process in FITTED_PROCESSES:
        drivers = _drivers(process, fits)
        present = [driver for driver in drivers if driver in fits]
        if not present:
            missing_processes.append(getattr(process, "name", process.__name__))
    if missing_processes:
        raise FitError(
            "A run needs a complete saved-fit set. Missing " + ", ".join(missing_processes) + "."
        )


def build_processes(fits: Fits, draws: DrawSource, calendar: Calendar | None) -> dict[str, Any]:
    """Build the fitted processes that the given saved fits drive.

    An empty mapping builds no process, so a caller can check a folder with no fits.
    A mapping may omit a whole process, so the Models area can show a partial set.
    A process that is present must have every driver it needs.

    Raises:
        FitError: If a fit is filed under another driver's name, no process uses a driver,
            a process is missing some of its drivers, or the calendar is missing.
    """
    if not fits:
        return {}
    if calendar is None:
        raise FitError("Saved fits need the simulation calendar.")
    for driver, fit in fits.items():
        if fit.driver != driver:
            raise FitError(f"fit '{driver}' describes driver '{fit.driver}'.")
    known = {driver for process in FITTED_PROCESSES for driver in _drivers(process, fits)}
    unknown = sorted(set(fits) - known)
    if unknown:
        raise FitError(f"No process uses the saved fits for {', '.join(unknown)}.")
    processes = {}
    for process in FITTED_PROCESSES:
        drivers = _drivers(process, fits)
        present = [driver for driver in drivers if driver in fits]
        missing = [driver for driver in drivers if driver not in fits]
        if present and missing:
            raise FitError(f"The {process.name} process also needs {', '.join(missing)}.")
        if not present:
            continue
        processes[process.name] = process(fits, draws, calendar)
        if process is CorrelationProcess:
            draws = processes[process.name].draws
    if CorrelationProcess.name in processes:
        processes[CorrelationProcess.name].link(processes)
    return processes


class Macro:
    """Market and inflation draws for one simulation run.

    Creating it draws the shared macro shock for the whole run.

    Args:
        priors: Market assumptions.
        draws: The run's draw source.
        n_paths: Number of simulated paths.
        fits: Saved fits by driver. A simulation run requires a complete set.
        calendar: The simulation calendar, required with saved fits.
    """

    def __init__(
        self,
        priors: MarketPriors,
        draws: DrawSource,
        n_paths: int,
        fits: Fits | None = None,
        calendar: Calendar | None = None,
    ) -> None:
        self._priors = priors
        self._draws = draws
        self._cumulative = np.ones(n_paths)
        self.processes = build_processes(fits or {}, draws, calendar)
        self.correlations: CorrelationProcess | None = self.processes.get(CorrelationProcess.name)
        if self.correlations is None:
            self.shared_shock = draws.normal("macro.shared", 0.0, 1.0)
        else:
            self.shared_shock = np.zeros(n_paths)
        self._inflation_process: InflationProcess | None = self.processes.get(InflationProcess.name)
        self.investments: InvestmentProcess | None = self.processes.get(InvestmentProcess.name)
        self.interest_rates: InterestRatesProcess | None = self.processes.get(
            InterestRatesProcess.name
        )
        self.market_paths: MarketPathRecorder | None = None
        self.supplied_paths: SuppliedPaths | None = None

    def inflation(self, month: int) -> Inflation:
        """Draw this month's CPI, add it to the cumulative index, and update fitted rates."""
        rpi = None
        if self._inflation_process is None:
            annual = self._fixed_cpi(month)
        else:
            annual, rpi = self._inflation_process.step(month)
        if self.interest_rates is not None:
            self.interest_rates.step(month, annual)
        monthly = _monthly(annual)
        self._cumulative = self._cumulative * (1.0 + monthly)
        return Inflation(annual=annual, monthly=monthly, cumulative=self._cumulative, rpi=rpi)

    def _fixed_cpi(self, month: int) -> np.ndarray:
        """Draw this month's annual CPI rate around the fixed path."""
        priors = self._priors
        corr = priors.macro_correlation
        z_cpi = corr * self.shared_shock + np.sqrt(1.0 - corr**2) * self._draws.normal(
            "macro.cpi", 0.0, 1.0
        )
        year = min(month // 12, len(priors.cpi_path) - 1)
        raw = priors.cpi_path[year] + priors.cpi_std * z_cpi
        cpi = np.clip(raw, *priors.cpi_bounds)
        if self.market_paths is not None:
            self.market_paths.observe(CPI, cpi, clipped=cpi != raw)
        return cpi

    def isa_return(self) -> np.ndarray:
        """Return this month's ISA return, from saved investment fits when present."""
        if self.investments is not None:
            return self.investments.isa_return()
        priors = self._priors
        df = priors.isa_tail_df
        loading = priors.isa_macro_loading * priors.macro_correlation
        z_t = self._draws.standard_t("macro.isa", df) / np.sqrt(df / (df - 2.0))
        z_isa = -loading * self.shared_shock + np.sqrt(1.0 - loading**2) * z_t
        return priors.isa_return_mean / 12.0 + (priors.isa_return_std / np.sqrt(12.0)) * z_isa

    def pension_return(self) -> np.ndarray:
        """Return this month's pension return, from saved investment fits when present."""
        if self.investments is not None:
            return self.investments.pension_return()
        priors = self._priors
        return self._draws.normal(
            "macro.pension",
            priors.pension_return_mean / 12.0,
            priors.pension_return_std / np.sqrt(12.0),
        )
