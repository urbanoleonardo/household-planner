"""Regression tests against the synthetic golden baseline."""

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from household_planner.config import load_market_priors
from household_planner.engine import run_simulation
from household_planner.events.scenario import load_scenarios
from tests.synthetic_fits import SYNTHETIC_VERSION, fit_set_identity, synthetic_fits

ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = ROOT / "tests" / "golden_baseline.json"
GOLDEN_FIELDS = (
    "end_liquid",
    "end_pension",
    "end_child_savings",
    "end_wealth_p10",
    "end_wealth_p50",
    "end_wealth_p90",
    "home_budget_1",
    "home_budget_2",
    "home_budget_3",
    "ltv_within_threshold_pct",
    "remortgage_payment_p50",
    "low_cash_pct",
)
BASELINE_KEYS = {"n_paths", "months", "seed", "numpy_version", "fit_set", "scenarios"}


def _load_baseline() -> dict[str, Any]:
    """Read the recorded golden baseline."""
    return json.loads(BASELINE_PATH.read_text(encoding="utf-8"))


def _check_numpy_version(recorded: str, installed: str) -> None:
    """Fail if the installed NumPy differs from the version that produced the baseline."""
    if installed != recorded:
        pytest.fail(
            f"NumPy {installed} is installed, but tests/golden_baseline.json was recorded with "
            f"NumPy {recorded}. Install NumPy {recorded} with `uv sync --locked --extra dev`, "
            "or record a new baseline for the new version.",
            pytrace=False,
        )


def test_golden_fit_set_is_labeled_synthetic() -> None:
    """Check that the golden fit set is complete, labeled synthetic, and recorded."""
    baseline = _load_baseline()
    identity = fit_set_identity()
    fits = synthetic_fits()

    assert set(baseline) == BASELINE_KEYS
    assert baseline["fit_set"] == identity
    assert identity["label"] == "synthetic"
    assert identity["version"] == SYNTHETIC_VERSION
    assert set(fits) == {entry["driver"] for entry in identity["files"]}
    for fit in fits.values():
        assert fit.seed == baseline["seed"]
        for source in fit.data:
            assert source.source.startswith("Synthetic")
            assert source.version == SYNTHETIC_VERSION


@pytest.mark.slow
def test_golden_baseline_matches_exactly() -> None:
    """Check that every example scenario reproduces its recorded outputs exactly."""
    baseline = _load_baseline()
    _check_numpy_version(baseline["numpy_version"], np.__version__)

    scenarios = load_scenarios(ROOT / "configs" / "example_household.yaml")
    market = load_market_priors(ROOT / "configs" / "example_market.yaml")
    fits = synthetic_fits()
    expected_rows = baseline["scenarios"]
    assert [row["name"] for row in expected_rows] == [scenario.name for scenario in scenarios]

    mismatches = []
    for scenario, expected in zip(scenarios, expected_rows, strict=True):
        assert set(expected) == {"name", *GOLDEN_FIELDS}, scenario.name
        result = run_simulation(
            scenario,
            market,
            use_rpi_estate_charge=False,
            n_paths=baseline["n_paths"],
            months=baseline["months"],
            seed=baseline["seed"],
            fits=fits,
        )
        for field in GOLDEN_FIELDS:
            value = getattr(result, field)
            if value != expected[field]:
                mismatches.append(
                    f"{scenario.name} {field}: expected {expected[field]}, got {value}"
                )

    assert not mismatches, "Golden baseline mismatch:\n" + "\n".join(mismatches)


def test_numpy_version_mismatch_fails_clearly() -> None:
    """Check that a different NumPy version fails and names both versions."""
    with pytest.raises(pytest.fail.Exception, match=r"NumPy 2\.0\.0 is installed.*NumPy 1\.0\.0"):
        _check_numpy_version("1.0.0", "2.0.0")
