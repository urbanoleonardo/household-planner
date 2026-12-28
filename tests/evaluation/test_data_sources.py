"""Tests for the data sources page and the consistency of the stored data metadata."""

from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
METADATA: dict[str, dict[str, Any]] = {
    path.parent.name: yaml.safe_load(path.read_text(encoding="utf-8"))
    for path in sorted(DATA.glob("*/metadata.yaml"))
}
STORED: dict[str, dict[str, Any]] = {
    f"{folder}/{entry['file']}": entry
    for folder, meta in METADATA.items()
    for entry in meta.get("series", meta.get("datasets", {})).values()
}
LOCAL: dict[str, dict[str, Any]] = {
    name: entry for meta in METADATA.values() for name, entry in meta.get("local", {}).items()
}
README = " ".join((DATA / "README.md").read_text(encoding="utf-8").split())


def test_every_csv_has_metadata() -> None:
    """Check that each stored CSV file is described in its folder's metadata."""
    assert {path.relative_to(DATA).as_posix() for path in DATA.rglob("*.csv")} == set(STORED)


@pytest.mark.parametrize("path", sorted(STORED))
def test_readme_lists_each_stored_series(path: str) -> None:
    """Check that the data page links each stored series and repeats its attribution."""
    licence = STORED[path]["licence"]

    assert f"]({path})" in README
    for key in ("attribution", "copyright"):
        assert " ".join(licence[key].split()) in README


@pytest.mark.parametrize("name", sorted(LOCAL))
def test_readme_lists_each_local_source(name: str) -> None:
    """Check that the data page names each locally downloaded source and its terms."""
    entry = LOCAL[name]

    assert entry["file"] in README
    assert entry["licence"] in README
    assert entry["licence_url"] in README


def test_bank_of_england_series_share_one_licence() -> None:
    """Check that every stored Bank of England series records the same licence details."""
    licences = [
        entry["licence"]
        for entry in STORED.values()
        if entry["source"]["publisher"] == "Bank of England"
    ]

    assert licences
    assert all(licence == licences[0] for licence in licences)


def test_csv_files_keep_lf_line_endings() -> None:
    """Check that Git keeps CSV files with LF line endings on every platform."""
    rules = (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines()

    assert "*.csv text eol=lf" in rules
    assert all(b"\r" not in (DATA / path).read_bytes() for path in STORED)
