"""Interest rates run in the engine from saved fits.

Bank Rate, mortgage rates, and the savings rate follow the models in
`household_planner.interest_rates_model`. See `docs/modeling/interest-rates.md`.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import ModuleType
from typing import ClassVar

import numpy as np

from household_planner.calendar import MONTHS_PER_YEAR, Calendar
from household_planner.draws import DrawSource
from household_planner.fits import FitError, SavedFit

BANK_RATE = "bank_rate"
MORTGAGE_SPREAD = "mortgage_spread"
LTV_PREMIUM = "ltv_premium"
SAVINGS_SPREAD = "savings_spread"


def _models(model: ModuleType) -> dict[str, tuple[str, ...]]:
    """Return the models each interest rate driver accepts."""
    spread = (model.AR1, model.BANK_RATE_LINKED, model.INDEPENDENT)
    return {
        BANK_RATE: (model.INFLATION_LINKED, model.AR1),
        MORTGAGE_SPREAD: spread,
        LTV_PREMIUM: (model.AR1,),
        SAVINGS_SPREAD: spread,
    }


def _check_fit(fit: SavedFit, model: ModuleType) -> None:
    """Reject a fit that the interest rate process cannot run."""
    where = f"fit '{fit.driver}'"
    allowed = _models(model)[fit.driver]
    if fit.model not in allowed:
        raise FitError(f"{where}: model must be one of {', '.join(allowed)}.")
    link = model.LINKS.get(fit.model)
    names = ["mean", "persistence", "shock_scale"]
    for other in model.LINKS.values():
        if other is link:
            names.append(other.name)
        elif other.name in fit.draws:
            raise FitError(f"{where}: draws.{other.name} does not belong to {fit.model}.")
    for name in names:
        if name not in fit.draws or fit.draws[name].ndim != 1:
            raise FitError(f"{where}: draws.{name} must hold one value per draw.")
    persistence = fit.draws["persistence"]
    if np.any((persistence < 0.0) | (persistence >= 1.0)):
        raise FitError(f"{where}: draws.persistence must be at least 0 and below 1.")
    if np.any(fit.draws["shock_scale"] < 0.0):
        raise FitError(f"{where}: draws.shock_scale must be 0 or more.")
    if link is not None:
        low, high = link.bounds
        response = fit.draws[link.name]
        if np.any((response < low) | (response > high)):
            raise FitError(f"{where}: draws.{link.name} must be between {low} and {high}.")
    if fit.driver == LTV_PREMIUM:
        bands = len(model.MORTGAGE_SERIES)
        profile = fit.draws.get("profile")
        if profile is None or profile.shape != (fit.draw_count, bands):
            raise FitError(f"{where}: draws.profile must hold {bands} values per draw.")
    if fit.driver not in fit.initial_state:
        raise FitError(f"{where}: initial_state.{fit.driver} is required.")


class RatePath:
    """One yearly rate or spread run from a saved fit.

    Each path keeps one set of fitted parameters and starts from the latest observed value.
    `value` is the path before any floor.
    """

    def __init__(self, fit: SavedFit, draws: DrawSource, model: ModuleType) -> None:
        from household_planner.macro import sample_parameters

        _check_fit(fit, model)
        self._draws = draws
        self._model = model
        self._source = f"macro.{fit.driver}.shock"
        self.parameters = sample_parameters(fit, draws)
        self.initial = fit.initial_state[fit.driver]
        self.value = np.full(self.parameters["mean"].shape, self.initial)

    def advance(self, driver: np.ndarray | None = None) -> np.ndarray:
        """Draw and return next year's value, given the rate it responds to that year."""
        shock = self._draws.normal(self._source, 0.0, 1.0)
        self.value = self._model.next_rate(self.parameters, self.value, shock, driver)
        return self.value


class InterestRatesProcess:
    """Yearly Bank Rate, mortgage rates, and savings rate from saved fits.

    New values are drawn at the start of each simulation year and held for its months.
    `bank_rate`, `savings_rate`, and `reference_mortgage_rate` are this year's annual rates.
    """

    name: ClassVar[str] = "interest_rates"
    drivers: ClassVar[tuple[str, ...]] = (BANK_RATE, MORTGAGE_SPREAD, LTV_PREMIUM, SAVINGS_SPREAD)

    def __init__(self, fits: Mapping[str, SavedFit], draws: DrawSource, calendar: Calendar) -> None:
        # The fitting module imports `macro`, which registers this process.
        from household_planner import interest_rates_model

        self._model = interest_rates_model
        self.paths = {
            driver: RatePath(fits[driver], draws, interest_rates_model) for driver in self.drivers
        }
        self._month = 0
        self._update()

    def _update(self) -> None:
        """Derive this year's rates from the current paths."""
        model = self._model
        self.bank_rate = model.bank_rate(self.paths[BANK_RATE].value)
        self.reference_mortgage_rate = model.mortgage_rate(
            self.bank_rate, self.paths[MORTGAGE_SPREAD].value
        )
        self.savings_rate = model.savings_rate(self.bank_rate, self.paths[SAVINGS_SPREAD].value)
        self.savings_monthly = (1.0 + self.savings_rate) ** (1.0 / MONTHS_PER_YEAR) - 1.0

    def step(self, month: int, cpi: np.ndarray) -> None:
        """Move to `month`, drawing new rates when a simulation year starts.

        `cpi` is this month's annual CPI rate. Months must be taken in order.
        """
        if month != self._month:
            raise ValueError(f"The interest rate process expects month {self._month}, got {month}.")
        self._month += 1
        if month % MONTHS_PER_YEAR:
            return
        bank = self._model.bank_rate(self.paths[BANK_RATE].advance(cpi))
        self.paths[MORTGAGE_SPREAD].advance(bank)
        self.paths[LTV_PREMIUM].advance()
        self.paths[SAVINGS_SPREAD].advance(bank)
        self._update()

    def mortgage_rate(self, ltv: np.ndarray) -> np.ndarray:
        """Return this year's mortgage rate for each loan's loan-to-value ratio."""
        premium = self.paths[LTV_PREMIUM]
        return self._model.mortgage_rate(
            self.bank_rate,
            self.paths[MORTGAGE_SPREAD].value,
            self._model.ltv_premium(premium.parameters, premium.value, ltv),
        )
