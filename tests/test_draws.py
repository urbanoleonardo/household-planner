"""Tests for the simulation's draw source."""

import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from household_planner.config import DEFAULT_CONFIG_FOLDER, load_market_priors
from household_planner.draws import DrawSource
from household_planner.engine import run_10y_sim
from household_planner.events.scenario import load_scenarios

SRC = Path(__file__).resolve().parents[1] / "src" / "household_planner"
METHODS = ("normal", "uniform", "random", "standard_t")
N_PATHS = 3
SEED = 2026

# Recorded from the engine before draws moved into DrawSource, with N_PATHS and SEED.
RECORDED_DRAWS = {
    0: (765, "850eba1a39baefff2341942b4a7ba457b6d62111a378e035f2df2936390086db"),
    2: (761, "88718ebd8c6a0976d50bbc018bcb9eafbc62918fe5e3545deafcbaabd91b732c"),
}


def _record_draws(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, np.ndarray]]:
    """Record every draw requested from a DrawSource as (method, source, values)."""
    calls: list[tuple[str, str, np.ndarray]] = []

    def wrap(method: str, original: Callable[..., np.ndarray]) -> Callable[..., np.ndarray]:
        def recording(self: DrawSource, source: str, *args: Any) -> np.ndarray:
            values = original(self, source, *args)
            calls.append((method, source, values))
            return values

        return recording

    for method in METHODS:
        monkeypatch.setattr(DrawSource, method, wrap(method, getattr(DrawSource, method)))
    return calls


def test_draw_source_follows_one_seeded_stream() -> None:
    """Check that named draws equal the draws of one generator with the same seed."""
    draws = DrawSource(SEED, N_PATHS)
    rng = np.random.default_rng(SEED)

    np.testing.assert_array_equal(draws.normal("a.one", 0.5, 2.0), rng.normal(0.5, 2.0, N_PATHS))
    np.testing.assert_array_equal(draws.random("b.two"), rng.random(N_PATHS))
    np.testing.assert_array_equal(draws.uniform("a.one", 1.0, 3.0), rng.uniform(1.0, 3.0, N_PATHS))
    np.testing.assert_array_equal(draws.standard_t("c.three", 5), rng.standard_t(5, N_PATHS))


@pytest.mark.parametrize("source", ["", "  ", None])
def test_draw_needs_a_source_name(source: Any) -> None:
    """Check that a draw without a source name is rejected."""
    draws = DrawSource(SEED, N_PATHS)

    with pytest.raises(ValueError, match="source name"):
        draws.random(source)


@pytest.mark.parametrize("index", RECORDED_DRAWS)
def test_engine_draw_sequence_is_unchanged(monkeypatch: pytest.MonkeyPatch, index: int) -> None:
    """Check that the engine requests the same named draws in the same order as before."""
    calls = _record_draws(monkeypatch)
    scenarios = load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")
    market = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")

    run_10y_sim(
        scenarios[index],
        market,
        n_paths=N_PATHS,
        seed=SEED,
    )

    digest = hashlib.sha256()
    for method, _, values in calls:
        digest.update(method.encode())
        digest.update(np.asarray(values, dtype=np.float64).tobytes())
    assert (len(calls), digest.hexdigest()) == RECORDED_DRAWS[index]

    sources = [source for _, source, _ in calls]
    assert sources[:7] == [
        "macro.shared",
        "macro.cpi",
        "spending.living",
        "spending.shock",
        "spending.shock_size",
        "macro.isa",
        "macro.pension",
    ]
    assert {
        "housing.valuation",
        "housing.home_value_growth",
        "housing.mortgage_rate",
        "job.salary_growth",
        "job.bonus",
    } <= set(sources)


def test_only_draw_source_creates_a_generator() -> None:
    """Check that no other forward-simulation module creates a random generator."""
    creators = {
        path.relative_to(SRC).as_posix()
        for path in SRC.rglob("*.py")
        if "np.random" in path.read_text(encoding="utf-8")
    }

    assert creators - {"calibration_pymc.py"} == {"draws.py"}
