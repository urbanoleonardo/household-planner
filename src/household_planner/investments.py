"""Equity, bond, and exchange-rate returns run from saved investment fits."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

import numpy as np

from household_planner.calendar import MONTHS_PER_YEAR, Calendar
from household_planner.config import (
    BOND_INDEX,
    EQUITY_INDICES,
    Holding,
    StartingHousehold,
)
from household_planner.draws import DrawSource
from household_planner.fits import FitError, SavedFit

EQUITY_CORRELATION = "equity_correlation"
USD_GBP = "usd_gbp"
EQUITY_NORMAL = "monthly_log_normal"
EQUITY_FAT = "monthly_log_student_t"
BOND_AR1 = "mean_reverting_yield"
BOND_WALK = "random_walk_yield"
FX_WALK = "random_walk_no_trend"
FX_FAT = "random_walk_no_trend_student_t"
CORRELATION_MODEL = "normal_inverse_wishart"
FAT_MODELS = (EQUITY_FAT, FX_FAT)
MONTHLY = float(np.sqrt(MONTHS_PER_YEAR))

HOME_CURRENCY = "GBP"
INDEX_CURRENCIES = {**dict.fromkeys(EQUITY_INDICES, "USD"), BOND_INDEX: HOME_CURRENCY}
"""The currency each index's returns are modeled in."""
DEFAULT_INDEX = "equity_developed"
"""The equity index of the default mixes and of RSUs without a chosen index."""

Mix = tuple[Holding, ...]

DEFAULT_ISA_MIX: Mix = (Holding(DEFAULT_INDEX, 1.0),)
"""The mix of an ISA without a chosen mix."""
DEFAULT_PENSION_MIX: Mix = (Holding(DEFAULT_INDEX, 0.7), Holding(BOND_INDEX, 0.3))
"""The mix of a pension without a chosen mix."""


def log_return(parameters: Mapping[str, np.ndarray], shock: np.ndarray) -> np.ndarray:
    """Turn a standard shock into one month's log return."""
    return parameters["mean"] / MONTHS_PER_YEAR + parameters["shock_scale"] / MONTHLY * shock


def bond_return(start_yield: Any, end_yield: Any, duration: Any) -> np.ndarray:
    """Return one month's bond return: a month of yield less duration times the yield change."""
    return start_yield / MONTHS_PER_YEAR - duration * (end_yield - start_yield)


def to_home_currency(foreign_return: Any, rate_change: Any) -> np.ndarray:
    """Convert a foreign return into the home currency with the change in the exchange rate."""
    return (1.0 + foreign_return) * (1.0 + rate_change) - 1.0


def after_fee(monthly_return: Any, annual_fee: float) -> np.ndarray:
    """Subtract one month of an annual fund fee from a monthly return."""
    return (1.0 + monthly_return) * (1.0 - annual_fee) ** (1.0 / MONTHS_PER_YEAR) - 1.0


def _check_fit(fit: SavedFit, models: tuple[str, ...], names: tuple[str, ...]) -> None:
    """Reject a fit with another model or missing one-value-per-draw parameters."""
    where = f"fit '{fit.driver}'"
    if fit.model not in models:
        raise FitError(f"{where}: model must be one of {', '.join(models)}.")
    if fit.model in FAT_MODELS:
        names = (*names, "tail_df")
    for name in names:
        if name not in fit.draws or fit.draws[name].ndim != 1:
            raise FitError(f"{where}: draws.{name} must hold one value per draw.")
    if np.any(fit.draws["shock_scale"] < 0.0):
        raise FitError(f"{where}: draws.shock_scale must be 0 or more.")
    if fit.model in FAT_MODELS and np.any(fit.draws["tail_df"] <= 2.0):
        raise FitError(f"{where}: draws.tail_df must be above 2.")


def _initial(fit: SavedFit, key: str) -> float:
    if key not in fit.initial_state:
        raise FitError(f"fit '{fit.driver}': initial_state.{key} is required.")
    return fit.initial_state[key]


def _draw_index(fit: SavedFit, draws: DrawSource) -> np.ndarray:
    """Pick one of a fit's draws for each path."""
    return (draws.random(f"macro.{fit.driver}.parameters") * fit.draw_count).astype(int)


class _Driver:
    """One driver's parameters for each path and its own shock stream."""

    def __init__(self, fit: SavedFit, draws: DrawSource, index: np.ndarray | None = None) -> None:
        index = _draw_index(fit, draws) if index is None else index
        self.parameters = {name: values[index] for name, values in fit.draws.items()}
        self._draws = draws
        self._source = f"macro.{fit.driver}.shock"
        self._fat = fit.model in FAT_MODELS

    def shock(self) -> np.ndarray:
        """Draw this month's standard shock with unit variance."""
        if self._fat:
            df = self.parameters["tail_df"]
            return self._draws.standard_t(self._source, df) / np.sqrt(df / (df - 2.0))
        return self._draws.normal(self._source, 0.0, 1.0)


def _correlation_order(correlation: SavedFit, equities: Mapping[str, SavedFit]) -> list[str]:
    """Return the equity indices in the order of the correlation matrix's data sources."""
    where = f"fit '{correlation.driver}'"
    if correlation.model != CORRELATION_MODEL:
        raise FitError(f"{where}: model must be {CORRELATION_MODEL}.")
    k = len(equities)
    matrix = correlation.draws.get("correlation")
    if matrix is None or matrix.shape[1:] != (k, k):
        raise FitError(f"{where}: draws.correlation must hold one {k}x{k} matrix per draw.")
    if any(fit.draw_count != correlation.draw_count for fit in equities.values()):
        raise FitError(f"{where}: must have as many draws as each equity fit.")
    by_source = {fit.data[0]: name for name, fit in equities.items()}
    order = [by_source.get(source) for source in correlation.data]
    if len(by_source) != k or sorted(o or "" for o in order) != sorted(equities):
        raise FitError(f"{where}: data must list each equity fit's first data source once.")
    diagonal = np.diagonal(matrix, axis1=1, axis2=2)
    if not (np.allclose(diagonal, 1.0) and np.allclose(matrix, matrix.transpose(0, 2, 1))):
        raise FitError(f"{where}: draws.correlation must hold correlation matrices.")
    if np.any(np.linalg.eigvalsh(matrix)[:, 0] <= 0.0):
        raise FitError(f"{where}: draws.correlation matrices must be positive definite.")
    return [str(name) for name in order]


class _Yield(_Driver):
    """A yearly mean-reverting yield stepped monthly."""

    def __init__(self, fit: SavedFit, draws: DrawSource) -> None:
        _check_fit(fit, (BOND_AR1, BOND_WALK), ("mean", "persistence", "shock_scale", "duration"))
        where = f"fit '{fit.driver}'"
        persistence = fit.draws["persistence"]
        if fit.model == BOND_WALK and np.any(persistence != 1.0):
            raise FitError(f"{where}: draws.persistence must be 1 for a random walk.")
        if fit.model == BOND_AR1 and np.any((persistence < 0.0) | (persistence >= 1.0)):
            raise FitError(f"{where}: draws.persistence must be at least 0 and below 1.")
        if np.any(fit.draws["duration"] < 0.0):
            raise FitError(f"{where}: draws.duration must be 0 or more.")
        super().__init__(fit, draws)
        p = self.parameters
        yearly = p["persistence"]
        self._monthly = yearly ** (1.0 / MONTHS_PER_YEAR)
        spread = np.where(
            yearly < 1.0,
            (1.0 - yearly**2) / np.maximum(1.0 - self._monthly**2, 1e-12),
            float(MONTHS_PER_YEAR),
        )
        self._scale = p["shock_scale"] / np.sqrt(spread)
        self.value = np.full(yearly.shape, _initial(fit, "gilt_yield"))

    def advance(self) -> np.ndarray:
        """Draw next month's yield and return the bond return over the month."""
        start = self.value
        mean = self.parameters["mean"]
        self.value = mean + self._monthly * (start - mean) + self._scale * self.shock()
        result = bond_return(start, self.value, self.parameters["duration"])
        if np.any(result <= -1.0):
            raise FitError("The bond return fell to -100% or below. Check the saved bond fit.")
        return result


class _LinkedYield(_Yield):
    """A mean-reverting yield whose level moves with Bank Rate, stepped monthly."""

    def __init__(
        self,
        fit: SavedFit,
        draws: DrawSource,
        parameters: Mapping[str, np.ndarray],
        rates: Any,
        duration: np.ndarray,
    ) -> None:
        self._draws = draws
        self._source = f"macro.{fit.driver}.shock"
        self._fat = False
        self.parameters = dict(parameters) | {"duration": duration}
        self.value = np.full(self.parameters["mean"].shape, _initial(fit, "gilt_yield"))
        yearly = self.parameters["persistence"]
        self._monthly = yearly ** (1.0 / MONTHS_PER_YEAR)
        spread = (1.0 - yearly**2) / np.maximum(1.0 - self._monthly**2, 1e-12)
        self._scale = self.parameters["shock_scale"] / np.sqrt(spread)
        from household_planner.correlations import yield_level

        self._rates = rates
        self._level = yield_level

    def advance(self) -> np.ndarray:
        """Draw next month's yield toward this year's level and return the bond return."""
        start = self.value
        level = self._level(self.parameters, self._rates.bank_rate)
        self.value = level + self._monthly * (start - level) + self._scale * self.shock()
        result = bond_return(start, self.value, self.parameters["duration"])
        if np.any(result <= -1.0):
            raise FitError("The bond return fell to -100% or below. Check the saved bond fit.")
        return result


@dataclass(frozen=True)
class InvestmentMonth:
    """The investment drivers of one simulated month.

    Attributes:
        returns: Each index's monthly return in its own currency.
        gilt_yield: The gilt yield at the end of the month.
        usd_to_gbp: Pounds per US dollar at the end of the month.
        fx_change: The change in pounds per US dollar over the month.
    """

    returns: Mapping[str, np.ndarray]
    gilt_yield: np.ndarray
    usd_to_gbp: np.ndarray
    fx_change: np.ndarray


class InvestmentProcess:
    """Monthly equity, bond, and USD/GBP returns from saved investment fits.

    Each path keeps one set of fitted parameters. The equity indices share one joint draw and
    have correlated shocks. Every account that holds an index uses that index's draws.
    """

    name: ClassVar[str] = "investments"
    drivers: ClassVar[tuple[str, ...]] = (
        *EQUITY_INDICES,
        EQUITY_CORRELATION,
        BOND_INDEX,
        USD_GBP,
    )

    def __init__(self, fits: Mapping[str, SavedFit], draws: DrawSource, calendar: Calendar) -> None:
        del calendar
        self._draws = draws
        equities = {name: fits[name] for name in EQUITY_INDICES}
        for fit in equities.values():
            _check_fit(fit, (EQUITY_NORMAL, EQUITY_FAT), ("mean", "shock_scale"))
        correlation = fits[EQUITY_CORRELATION]
        self.order = _correlation_order(correlation, equities)
        joint = _draw_index(correlation, draws)
        self.equity = {name: _Driver(equities[name], draws, joint) for name in self.order}
        self.correlation = correlation.draws["correlation"][joint]
        self._root = np.linalg.cholesky(self.correlation)

        self._bond_fit = fits[BOND_INDEX]
        self.bonds = _Yield(self._bond_fit, draws)

        fx = fits[USD_GBP]
        _check_fit(fx, (FX_WALK, FX_FAT), ("mean", "shock_scale"))
        if np.any(fx.draws["mean"] != 0.0):
            raise FitError(f"fit '{USD_GBP}': draws.mean must be 0 for a walk with no trend.")
        self.initial_rate = _initial(fx, "usd_to_gbp")
        if self.initial_rate <= 0.0:
            raise FitError(f"fit '{USD_GBP}': initial_state.usd_to_gbp must be above 0.")
        self.fx = _Driver(fx, draws)

        n_paths = joint.size
        self._equity_log = {name: np.zeros(n_paths) for name in self.order}
        self._fx_log = np.zeros(n_paths)
        self.equity_before = dict(self._equity_log)
        self.fx_before = self._fx_log
        self._next = 0
        self._month: InvestmentMonth | None = None
        self._isa: Mix = DEFAULT_ISA_MIX
        self._pensions: dict[str, Mix] = {}

    def follow_rates(self, rates: Any, parameters: Mapping[str, np.ndarray]) -> None:
        """Drive the bond yield from Bank Rate and lead the equity shocks with `DEFAULT_INDEX`.

        `parameters` holds each path's `mean`, `persistence`, `shock_scale`, and `pass_through`
        of the linked yield. `rates.bank_rate` must be current before each month is drawn.
        """
        duration = self.bonds.parameters["duration"]
        self.bonds = _LinkedYield(self._bond_fit, self._draws, parameters, rates, duration)
        order = [DEFAULT_INDEX, *(name for name in self.order if name != DEFAULT_INDEX)]
        index = [self.order.index(name) for name in order]
        self.correlation = self.correlation[:, index][:, :, index]
        self._root = np.linalg.cholesky(self.correlation)
        self.equity = {name: self.equity[name] for name in order}
        self.order = order

    def follow(self, household: StartingHousehold) -> None:
        """Use the household's ISA and pension mixes. Unset mixes use the defaults."""
        self._isa = household.starting_balances.isa_mix or DEFAULT_ISA_MIX
        self._pensions = {m.id: m.pension_mix or DEFAULT_PENSION_MIX for m in household.members}

    def step(self, month: int) -> InvestmentMonth:
        """Draw this month's drivers. Months must be taken in order."""
        if month != self._next:
            raise ValueError(f"The investments process expects month {self._next}, got {month}.")
        self._next += 1
        self.equity_before = dict(self._equity_log)
        self.fx_before = self._fx_log
        shocks = np.stack([driver.shock() for driver in self.equity.values()], axis=-1)
        correlated = np.einsum("pij,pj->pi", self._root, shocks)
        returns = {}
        for i, (name, driver) in enumerate(self.equity.items()):
            logs = log_return(driver.parameters, correlated[:, i])
            self._equity_log[name] = self._equity_log[name] + logs
            returns[name] = np.expm1(logs)
        returns[BOND_INDEX] = self.bonds.advance()
        change = log_return(self.fx.parameters, self.fx.shock())
        self._fx_log = self._fx_log + change
        self._month = InvestmentMonth(
            returns=returns,
            gilt_yield=self.bonds.value,
            usd_to_gbp=self.initial_rate * np.exp(self._fx_log),
            fx_change=np.expm1(change),
        )
        return self._month

    def current(self) -> InvestmentMonth:
        """Return the drivers of the draws' current month, drawing them on first use."""
        month = self._draws.month
        if self._month is None or month != self._next - 1:
            return self.step(month)
        return self._month

    def holding_return(self, holding: Holding) -> np.ndarray:
        """Return this month's return of a holding in the home currency after its fee."""
        market = self.current()
        value = market.returns[holding.index]
        if INDEX_CURRENCIES[holding.index] != HOME_CURRENCY and not holding.hedged:
            value = to_home_currency(value, market.fx_change)
        return after_fee(value, holding.annual_fee)

    def mix_return(self, mix: Mix) -> np.ndarray:
        """Return this month's weighted return of a mix, rebalanced monthly."""
        total = np.zeros(self.correlation.shape[0])
        for holding in mix:
            total = total + holding.weight * self.holding_return(holding)
        return total

    def isa_return(self) -> np.ndarray:
        """Return this month's ISA return."""
        return self.mix_return(self._isa)

    def pension_return(self, member: str | None = None) -> np.ndarray:
        """Return this month's return of a member's pension, or of the default pension mix."""
        mix = (
            DEFAULT_PENSION_MIX
            if member is None
            else self._pensions.get(member, DEFAULT_PENSION_MIX)
        )
        return self.mix_return(mix)


class ShareAward:
    """The value of an RSU grant that follows an equity index and the exchange rate.

    The grant is valued at the start of the job's first month. Each month adds the index's
    log return and optional company-specific variation. The exchange rate starts from the
    market assumptions' `usd_to_gbp` at the start of the simulation.
    """

    def __init__(
        self,
        process: InvestmentProcess,
        draws: DrawSource,
        usd_to_gbp: float,
        index: str | None = None,
        company_std: float | None = None,
    ) -> None:
        self._process = process
        self._draws = draws
        self._rate = usd_to_gbp
        self._index = index or DEFAULT_INDEX
        self._company = (company_std or 0.0) / MONTHLY
        self._grant: np.ndarray | None = None
        self._extra = np.zeros(process.correlation.shape[0])

    def advance(self, elapsed: int) -> None:
        """Move the award to the start of this month of the job. Call it every month."""
        self._process.current()
        if elapsed == 0:
            self._grant = self._process.equity_before[self._index]
        elif self._company > 0.0:
            shock = self._draws.normal("job.rsu_company", 0.0, 1.0)
            self._extra = self._extra + self._company * shock

    def pounds_per_dollar(self) -> np.ndarray:
        """Return the value in pounds of one granted dollar at the start of this month."""
        if self._grant is None:
            raise ValueError("A share award must be followed from its first month.")
        process = self._process
        growth = process.equity_before[self._index] - self._grant + self._extra
        return self._rate * np.exp(growth + process.fx_before)
