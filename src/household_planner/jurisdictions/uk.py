"""UK tax, NI, SDLT, and pension rules."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class UKJurisdiction:
    """UK jurisdiction implementing 2026/27 tax taper, SDLT, and pension ages."""

    code: str = "uk"
    currency: str = "GBP"
    pension_access_age: int = 57
    state_pension_age: int = 68
    annual_pension_allowance: float = 60_000.0
    childcare_income_limit: float = 100_000.0

    def net_pay(
        self,
        gross: np.ndarray,
        emp_pension_pct: float = 0.0,
        extra_sacrifice: np.ndarray | float = 0.0,
        salary_sacrifice: bool = True,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Return annual take-home pay and the employee's annual pension contribution.

        Income tax applies to gross pay less the contributions. National Insurance applies to
        that amount under salary sacrifice and to gross pay otherwise.
        """
        extra = np.asarray(extra_sacrifice, dtype=float)
        emp_contrib = gross * emp_pension_pct + extra
        taxable_gross = np.maximum(0.0, gross - emp_contrib)
        ni_gross = taxable_gross if salary_sacrifice else gross

        pa = np.where(
            taxable_gross > 100_000.0,
            np.maximum(0.0, 12_570.0 - (taxable_gross - 100_000.0) / 2.0),
            12_570.0,
        )
        rem = np.maximum(0.0, taxable_gross - pa)
        basic = np.minimum(rem, 37_700.0)
        tax = basic * 0.20
        rem -= basic

        higher_limit = np.maximum(0.0, 125_140.0 - pa - 37_700.0)
        higher = np.minimum(rem, higher_limit)
        tax += higher * 0.40
        rem -= higher
        tax += np.maximum(0.0, rem) * 0.45

        ni = np.where(ni_gross > 12_570.0, (np.minimum(ni_gross, 50_270.0) - 12_570.0) * 0.08, 0.0)
        ni += np.where(ni_gross > 50_270.0, (ni_gross - 50_270.0) * 0.02, 0.0)
        net = ni_gross - tax - ni - (0.0 if salary_sacrifice else emp_contrib)
        return net, emp_contrib

    def extra_pay_after_tax(
        self,
        gross: np.ndarray,
        contribution: np.ndarray,
        extra: np.ndarray,
        extra_contribution: np.ndarray,
        salary_sacrifice: bool = True,
    ) -> np.ndarray:
        """Return the take-home pay that extra pay adds on top of existing annual pay.

        Income Tax and National Insurance are charged at the marginal rates above `gross`.
        Without salary sacrifice, National Insurance is also due on `extra_contribution`.
        """
        before, _ = self.net_pay(gross, 0.0, contribution, salary_sacrifice)
        after, _ = self.net_pay(
            gross + extra, 0.0, contribution + extra_contribution, salary_sacrifice
        )
        return after - before

    def property_transaction_tax(self, price: float) -> float:
        """England & NI home-mover SDLT."""
        sdlt = 0.0
        if price > 125_000:
            sdlt += (min(price, 250_000) - 125_000) * 0.02
        if price > 250_000:
            sdlt += (min(price, 925_000) - 250_000) * 0.05
        if price > 925_000:
            sdlt += (price - 925_000) * 0.10
        return sdlt
