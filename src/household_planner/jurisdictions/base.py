"""Base protocol for pluggable country jurisdictions."""

from __future__ import annotations

from typing import Protocol

import numpy as np


class Jurisdiction(Protocol):
    """Contract that every country tax/pension module must implement."""

    code: str
    currency: str
    pension_access_age: int
    state_pension_age: int
    annual_pension_allowance: float

    def net_pay(
        self,
        gross: np.ndarray,
        emp_pension_pct: float = 0.0,
        extra_sacrifice: np.ndarray | float = 0.0,
        salary_sacrifice: bool = True,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Return annual take-home pay and the employee's annual pension contribution.

        Args:
            gross: Annual gross pay.
            emp_pension_pct: Employee pension contribution as a share of gross pay.
            extra_sacrifice: Additional annual employee pension contribution.
            salary_sacrifice: Whether the contributions are paid through salary sacrifice.

        Returns:
            Take-home pay after tax and contributions, and the total employee contribution.
        """
        ...

    def property_transaction_tax(self, price: float) -> float:
        """Return the tax due on buying a home at `price`."""
        ...
