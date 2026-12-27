"""Tests for the stored public inflation series."""

import csv
import hashlib
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml

from household_planner.calendar import Calendar, CalendarMonth

DATA = Path(__file__).resolve().parents[2] / "data" / "inflation"
SERIES: dict[str, dict[str, Any]] = yaml.safe_load(
    (DATA / "metadata.yaml").read_text(encoding="utf-8")
)["series"]
STARTS = {"D7BT": "1988-01", "CHAW": "1987-01", "L522": "1988-01", "CDKO": "1947-06"}
ATTRIBUTION = "Contains public sector information licensed under the Open Government Licence v3.0."


def _month(text: str) -> CalendarMonth:
    """Return a YYYY-MM text as a calendar month."""
    year, month = text.split("-")
    return CalendarMonth(int(year), int(month))


def _load(series: dict[str, Any]) -> tuple[list[str], np.ndarray]:
    """Load the months and index values of one series."""
    with (DATA / series["file"]).open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == ["month", "index"]
        rows = list(reader)
    return [row["month"] for row in rows], np.array([float(row["index"]) for row in rows])


def test_holds_the_four_inflation_series() -> None:
    """Check that the folder holds exactly the CPI, RPI, CPIH, and long-run RPI series."""
    assert set(SERIES) == set(STARTS)
    assert {path.name for path in DATA.glob("*.csv")} == {s["file"] for s in SERIES.values()}


@pytest.mark.parametrize("series_id", sorted(STARTS))
def test_series_covers_its_stated_period(series_id: str) -> None:
    """Check that a series loads with one valid value for every month of its period."""
    series = SERIES[series_id]
    months, values = _load(series)
    start, end = _month(series["period"]["start"]), _month(series["period"]["end"])
    calendar = Calendar(start)

    assert series["period"]["start"] == STARTS[series_id]
    assert months == [str(calendar.month_at(i)) for i in range(calendar.offset_of(end) + 1)]
    assert len(months) == series["observations"]
    assert np.all(np.isfinite(values)) and np.all(values > 0)


@pytest.mark.parametrize("series_id", sorted(STARTS))
def test_series_records_its_provenance(series_id: str) -> None:
    """Check that a series records its source, dates, and version."""
    series = SERIES[series_id]
    source = series["source"]
    release = date.fromisoformat(series["release_date"])
    retrieval = date.fromisoformat(series["retrieval_date"])

    assert source["publisher"] == "Office for National Statistics"
    assert (source["dataset"], source["series_id"]) == ("MM23", series_id)
    assert source["url"].endswith(f"/timeseries/{series_id.lower()}/mm23")
    assert _month(series["period"]["end"]) < CalendarMonth(release.year, release.month)
    assert release <= retrieval
    assert series["version"] == f"MM23-{series_id}-{series['release_date']}"
    text = (DATA / series["file"]).read_text(encoding="utf-8")
    assert hashlib.sha256(text.encode("utf-8")).hexdigest() == series["sha256"]


@pytest.mark.parametrize("series_id", sorted(STARTS))
def test_series_meets_the_licence_terms(series_id: str) -> None:
    """Check that a series names its licence and carries the required attribution."""
    licence = SERIES[series_id]["licence"]

    assert licence["name"] == "Open Government Licence v3.0"
    assert (
        licence["url"]
        == "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/"
    )
    assert licence["attribution"] == ATTRIBUTION
    assert "Office for National Statistics" in licence["copyright"]
