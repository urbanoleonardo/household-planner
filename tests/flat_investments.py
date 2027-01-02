"""A stand-in investment process whose prices and exchange rate never move."""

from types import SimpleNamespace

import numpy as np

from household_planner.investments import DEFAULT_INDEX


def flat_macro(n_paths: int) -> SimpleNamespace:
    """Return market processes in which share awards keep their grant value."""
    flat = np.zeros(n_paths)
    investments = SimpleNamespace(
        correlation=flat, current=lambda: None, equity_before={DEFAULT_INDEX: flat}, fx_before=flat
    )
    return SimpleNamespace(investments=investments)
