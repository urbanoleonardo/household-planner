"""The single source of random draws for a simulation run."""

from __future__ import annotations

import hashlib
import json

import numpy as np


def _check_source(source: str) -> None:
    """Raise if a draw is requested without a source name."""
    if not isinstance(source, str) or not source.strip():
        raise ValueError("Each draw needs a source name, such as 'job.bonus'.")


class _Clock:
    """The simulation month that a run's draws belong to."""

    def __init__(self) -> None:
        self.month = 0


class DrawSource:
    """Random draws for one simulation run, each requested with a source name.

    Each draw has its own stream, derived from the seed, the source name, the member if any,
    and the current simulation month. Draws do not depend on the order in which they are
    requested.

    Args:
        seed: Seed for every stream.
        n_paths: Number of values returned by each draw.
    """

    def __init__(self, seed: int, n_paths: int) -> None:
        self._seed = int(seed)
        self._n_paths = n_paths
        self._clock = _Clock()
        self._member: str | None = None
        self._keys: dict[str, bytes] = {}

    @property
    def month(self) -> int:
        """The simulation month that the next draws belong to."""
        return self._clock.month

    @property
    def member(self) -> str | None:
        """The member these draws belong to, or `None` for household-wide draws."""
        return self._member

    def set_month(self, month: int) -> None:
        """Make the following draws belong to `month`, including those of member views."""
        if isinstance(month, bool) or not isinstance(month, int) or month < 0:
            raise ValueError("The draw month must be a whole number of 0 or more.")
        self._clock.month = month

    def for_member(self, member: str) -> DrawSource:
        """Return a view of these draws that belongs to one household member."""
        if not isinstance(member, str) or not member.strip():
            raise ValueError("Member draws need a member id.")
        view = DrawSource(self._seed, self._n_paths)
        view._clock = self._clock
        view._member = member
        return view

    def _stream(self, source: str) -> np.random.Generator:
        """Return the generator of one source in the current month."""
        key = self._keys.get(source) if isinstance(source, str) else None
        if key is None:
            _check_source(source)
            identity = json.dumps([self._seed, source, self._member]).encode()
            key = self._keys[source] = hashlib.sha256(identity).digest()
        digest = hashlib.sha256(key + str(self._clock.month).encode()).digest()
        return np.random.default_rng(int.from_bytes(digest[:16], "little"))

    def normal(self, source: str, mean: float, std: float) -> np.ndarray:
        """Draw normal values for the named source."""
        return self._stream(source).normal(mean, std, self._n_paths)

    def uniform(self, source: str, low: float, high: float) -> np.ndarray:
        """Draw uniform values between `low` and `high` for the named source."""
        return self._stream(source).uniform(low, high, self._n_paths)

    def random(self, source: str) -> np.ndarray:
        """Draw uniform values in [0, 1) for the named source."""
        return self._stream(source).random(self._n_paths)

    def standard_t(self, source: str, df: float | np.ndarray) -> np.ndarray:
        """Draw Student-t values with `df` degrees of freedom for the named source."""
        return self._stream(source).standard_t(df, self._n_paths)
