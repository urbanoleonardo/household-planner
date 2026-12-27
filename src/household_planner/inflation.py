"""Inflation indices and lease-linked estate/service charge escalation."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class RpiWedgeConfig:
    """Models the UK RPI-CPI wedge before and after February 2030 reform."""

    wedge_pre_2030: float = 0.008
    wedge_post_2030: float = 0.004
    reform_month_offset: int = 38


@dataclass(frozen=True)
class EstateChargeConfig:
    """Monthly estate/service charge parameters independent of general bills."""

    initial_monthly_gbp: float
    index_type: str = "rpi"  # "rpi" | "cpi" | "fixed_pct"
    fixed_annual_pct: float = 0.03
    annual_reset_month: int = 3  # April service-charge reset


def step_estate_charge(
    current_charge: np.ndarray,
    cpi_yr: np.ndarray,
    month_idx: int,
    charge_cfg: EstateChargeConfig,
    wedge_cfg: RpiWedgeConfig = RpiWedgeConfig(),
) -> np.ndarray:
    """Update estate charge on its annual reset month only."""
    if month_idx == 0 or (month_idx % 12) != charge_cfg.annual_reset_month:
        return current_charge

    if charge_cfg.index_type == "rpi":
        wedge = (
            wedge_cfg.wedge_pre_2030
            if month_idx < wedge_cfg.reform_month_offset
            else wedge_cfg.wedge_post_2030
        )
        annual_rate = np.clip(cpi_yr + wedge, 0.005, 0.12)
    elif charge_cfg.index_type == "cpi":
        annual_rate = np.clip(cpi_yr, 0.005, 0.10)
    else:
        annual_rate = charge_cfg.fixed_annual_pct

    return current_charge * (1.0 + annual_rate)
