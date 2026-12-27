"""The single source of random draws for a simulation run."""

from __future__ import annotations

import numpy as np


def _check_source(source: str) -> None:
    """Raise if a draw is requested without a source name."""
    if not isinstance(source, str) or not source.strip():
        raise ValueError("Each draw needs a source name, such as 'job.bonus'.")


class DrawSource:
    """Random draws for one simulation run, each requested with a source name.

    Every draw comes from one seeded stream in the order it is requested. Source names label
    the draws and do not change their values.

    Args:
        seed: Seed for the random stream.
        n_paths: Number of values returned by each draw.
    """

    def __init__(self, seed: int, n_paths: int) -> None:
        self._rng = np.random.default_rng(seed)
        self._n_paths = n_paths

    def normal(self, source: str, mean: float, std: float) -> np.ndarray:
        """Draw normal values for the named source."""
        _check_source(source)
        return self._rng.normal(mean, std, self._n_paths)

    def uniform(self, source: str, low: float, high: float) -> np.ndarray:
        """Draw uniform values between `low` and `high` for the named source."""
        _check_source(source)
        return self._rng.uniform(low, high, self._n_paths)

    def random(self, source: str) -> np.ndarray:
        """Draw uniform values in [0, 1) for the named source."""
        _check_source(source)
        return self._rng.random(self._n_paths)

    def standard_t(self, source: str, df: float) -> np.ndarray:
        """Draw Student-t values with `df` degrees of freedom for the named source."""
        _check_source(source)
        return self._rng.standard_t(df, self._n_paths)
