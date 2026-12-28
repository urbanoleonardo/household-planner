"""Tests for the repository's license declarations."""

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_package_declares_the_mit_license() -> None:
    """Check that LICENSE and pyproject.toml both declare the MIT license."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    text = (ROOT / "LICENSE").read_text(encoding="utf-8")

    assert project["license"] == "MIT"
    assert text.startswith("MIT License\n")


def test_stored_data_keeps_its_own_licence() -> None:
    """Check that the data page keeps the stored series outside the MIT license."""
    page = " ".join((ROOT / "data" / "README.md").read_text(encoding="utf-8").split())

    assert "All stored series remain under the [Open Government Licence v3.0]" in page
    assert "The repository's [MIT license](../LICENSE) does not cover them." in page
