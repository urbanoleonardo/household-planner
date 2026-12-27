"""Smoke tests for the installed package."""

from pathlib import Path

import household_planner


def test_package_imports_from_source_tree() -> None:
    """Check that pytest imports the repository's household_planner package."""
    expected = Path(__file__).resolve().parents[1] / "src" / "household_planner"
    assert Path(household_planner.__file__).resolve().parent == expected
