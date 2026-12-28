"""Tests for the simulation's draw source."""

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from household_planner.draws import DrawSource

SRC = Path(__file__).resolve().parents[1] / "src" / "household_planner"
N_PATHS = 3
SEED = 2026

# Recorded with NumPy 2.5.5 for `job.bonus` of member `primary` in month 5.
RECORDED_DRAW = [0.27143400378922045, 0.6558693027415881, 0.5817868248398192]


def test_draws_depend_only_on_seed_source_member_and_month() -> None:
    """Check that each part of a draw's identity changes it and request order does not."""
    draws = DrawSource(SEED, N_PATHS)
    base = draws.random("a.one")

    other = DrawSource(SEED, N_PATHS)
    other.normal("b.two", 0.0, 1.0)
    np.testing.assert_array_equal(other.random("a.one"), base)

    variants = [
        DrawSource(SEED + 1, N_PATHS).random("a.one"),
        draws.random("a.two"),
        draws.for_member("primary").random("a.one"),
        draws.for_member("partner").random("a.one"),
    ]
    draws.set_month(1)
    variants.append(draws.random("a.one"))
    seen = [base]
    for values in variants:
        assert not any(np.array_equal(values, earlier) for earlier in seen)
        seen.append(values)


def test_member_views_follow_the_month() -> None:
    """Check that a member's view shares the month of its source."""
    draws = DrawSource(SEED, N_PATHS)
    view = draws.for_member("primary")
    draws.set_month(7)

    reference = DrawSource(SEED, N_PATHS)
    reference.set_month(7)

    assert (view.month, view.member, draws.member) == (7, "primary", None)
    np.testing.assert_array_equal(
        view.uniform("a.one", 1.0, 3.0), reference.for_member("primary").uniform("a.one", 1.0, 3.0)
    )


def test_streams_are_stable_across_processes() -> None:
    """Check that a draw matches its recorded values in another process."""
    code = (
        "from household_planner.draws import DrawSource\n"
        f"d = DrawSource({SEED}, {N_PATHS})\n"
        "d.set_month(5)\n"
        "print([float(x) for x in d.for_member('primary').random('job.bonus')])\n"
    )
    output = subprocess.run(
        [sys.executable, "-c", code],
        check=True,
        capture_output=True,
        text=True,
        env=os.environ | {"PYTHONHASHSEED": "123"},
    ).stdout

    assert output.strip() == str(RECORDED_DRAW)


@pytest.mark.parametrize("source", ["", "  ", None])
def test_draw_needs_a_source_name(source: Any) -> None:
    """Check that a draw without a source name is rejected."""
    draws = DrawSource(SEED, N_PATHS)

    with pytest.raises(ValueError, match="source name"):
        draws.random(source)


@pytest.mark.parametrize("month", [-1, 1.5, True])
def test_invalid_month_is_rejected(month: Any) -> None:
    """Check that the draw month must be a whole number from 0."""
    with pytest.raises(ValueError, match="draw month"):
        DrawSource(SEED, N_PATHS).set_month(month)


def test_member_view_needs_an_id() -> None:
    """Check that a member view without an id is rejected."""
    with pytest.raises(ValueError, match="member id"):
        DrawSource(SEED, N_PATHS).for_member("")


def test_only_draw_source_creates_a_generator() -> None:
    """Check that no other forward-simulation module creates a random generator."""
    creators = {
        path.relative_to(SRC).as_posix()
        for path in SRC.rglob("*.py")
        if "np.random" in path.read_text(encoding="utf-8")
    }

    fitting = {"calibration_pymc.py", "inflation_model.py", "model_helpers.py"}
    assert creators - fitting == {"draws.py"}
