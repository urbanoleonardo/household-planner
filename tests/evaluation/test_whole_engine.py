"""Tests for the whole-engine checks, on synthetic history and fits."""

from __future__ import annotations

import pytest

from household_planner.evaluation.history import (
    aligned_history,
    bootstrap_paths,
    independent_starts,
    replay_paths,
    shift_month,
    window_starts,
)
from household_planner.evaluation.whole_engine import (
    evaluate,
    example_priors,
    example_scenarios,
    format_scorecard,
)
from household_planner.stress_cases import HistoricalSeries, MarketStarts
from tests.synthetic_fits import synthetic_fits

STARTS = MarketStarts(
    bank_rate=0.04,
    reference_mortgage_rate=0.045,
    savings_rate=0.03,
    gilt_yield=0.04,
    usd_to_gbp=0.78,
)


def _span(start: str, end: str) -> list[str]:
    months = []
    month = start
    while month <= end:
        months.append(month)
        month = shift_month(month, 1)
    return months


def _series() -> HistoricalSeries:
    """Return a joint synthetic history long enough for two short windows."""
    months = _span("1995-01", "2023-12")
    cpi = {month: 100.0 + index for index, month in enumerate(months)}
    rpi = {month: 200.0 + index for index, month in enumerate(months)}
    bank = {month: 0.04 for month in months}
    mortgage = {month: 0.05 for month in months}
    savings = {month: 0.03 for month in months}
    gilt = {month: 0.045 for month in months}
    houses = {month: 200_000.0 + 100.0 * index for index, month in enumerate(months)}
    developed = {month: 0.01 for month in months}
    us = {month: 0.012 for month in months}
    fx = {month: 0.70 for month in months}
    return HistoricalSeries(cpi, rpi, bank, mortgage, savings, gilt, houses, developed, us, fx)


def test_shift_month_crosses_the_year() -> None:
    """December plus one month is January of the next year."""
    assert shift_month("1999-12", 1) == "2000-01"
    assert shift_month("2000-01", -1) == "1999-12"


def test_replay_paths_use_the_historical_cpi_rate() -> None:
    """A replay window supplies the historical 12-month CPI rate."""
    history = aligned_history(_series())
    paths = replay_paths(history, "1997-01", 3, 2, STARTS)
    january = history.by_month()["1997-01"]
    assert paths["cpi"][0, 0] == january.cpi
    assert paths["cpi"].shape == (3, 2)
    assert paths["usd_to_gbp"][0, 0] == STARTS.usd_to_gbp


def test_window_counts_include_independent_starts() -> None:
    """Overlapping yearly windows and non-overlapping windows are both counted."""
    history = aligned_history(_series())
    overlapping = window_starts(history, 24)
    independent = independent_starts(history, 24)
    assert overlapping[0] == "1997-01"
    assert "1998-01" in overlapping
    assert overlapping[-1] == "2022-01"
    assert independent[0] == "1997-01"
    assert len(independent) >= 1
    assert len(overlapping) >= len(independent)


def test_replay_horizons_start_at_1997_and_stay_independent() -> None:
    """Independent 12, 60, and 120 month windows start at 1997-01 and do not overlap."""
    history = aligned_history(_series())
    expected = {
        12: tuple(f"{year:04d}-01" for year in range(1997, 2024)),
        60: ("1997-01", "2002-01", "2007-01", "2012-01", "2017-01"),
        120: ("1997-01", "2007-01"),
    }
    for months, starts in expected.items():
        independent = independent_starts(history, months)
        overlapping = window_starts(history, months)
        assert independent == starts
        assert overlapping[0] == "1997-01"
        assert set(independent) <= set(overlapping)
        assert all(start >= "1997-01" for start in overlapping)


def test_bootstrap_paths_are_finite_and_shared_in_shape() -> None:
    """Resampled history returns one finite path per future."""
    history = aligned_history(_series())
    paths = bootstrap_paths(history, 12, 4, STARTS, seed=7)
    assert paths["cpi"].shape == (12, 4)
    assert paths["equity_developed"].shape == (12, 4)


@pytest.mark.slow
def test_scorecard_reports_every_whole_engine_check() -> None:
    """A short synthetic run writes the five approved checks."""
    scenarios = example_scenarios()[:2]
    scorecard = evaluate(
        scenarios,
        example_priors(),
        synthetic_fits(),
        _series(),
        _bank(),
        n_paths=8,
        seed=7,
        months=24,
        data_version="synthetic-history",
        engine="test",
    )
    names = [check.name for check in scorecard.checks]
    assert names == [
        "Historical replays inside the simulated p10 to p90",
        "Simulated wealth versus resampled history",
        "Scenario ranking under both",
        "Sensitivity",
        "Stress cases",
    ]
    text = format_scorecard(scorecard)
    replay = scorecard.checks[0].value
    assert "synthetic-history" in text
    assert "12 months:" in replay
    assert "60 months:" in replay
    assert "120 months:" in replay
    assert "36 months:" not in replay
    assert " | " not in replay
    assert replay.index("independent windows") < replay.index("overlapping windows")
    for horizon in ("12 months:", "60 months:", "120 months:"):
        section = replay.split(horizon, 1)[1]
        assert section.index("independent windows") < section.index("overlapping windows")
    for check in scorecard.checks:
        assert check.threshold
        assert check.status in {"pass", "warn", "fail"}
        assert check.data_version == "synthetic-history"
    assert scorecard.checks[3].status == "pass"
    assert "ONS CPI D7BT" in scorecard.checks[3].value
    assert "independent windows:" in replay
    assert "reported separately" in text


def _bank():
    from household_planner.stress_cases import BankOfEnglandScenario

    labels = ["Q4 2023"]
    year, quarter = 2024, 1
    for _ in range(24):
        labels.append(f"Q{quarter} {year}")
        quarter += 1
        if quarter == 5:
            quarter = 1
            year += 1
    values = {label: 100.0 for label in labels}
    rates = {label: 4.0 for label in labels}
    for label in labels:
        if label.endswith(("2025", "2026", "2027", "2028", "2029")):
            values[label] = 80.0
            rates[label] = 6.0
    return BankOfEnglandScenario(values, values, values, values, rates, rates)
