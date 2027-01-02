"""Shared fixtures for the app tests."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from app.storage import STORE_VARIABLE
from household_planner import stress_download


@pytest.fixture(autouse=True)
def saved_sets_folder(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """Point the saved-sets folder at a temporary folder for each test."""
    folder = tmp_path_factory.mktemp("saved-sets")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(STORE_VARIABLE, str(folder))
        yield folder


@pytest.fixture(autouse=True)
def stress_data_folder(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """Point the default stress data folder at an empty temporary folder for each test."""
    folder = tmp_path_factory.mktemp("stress-data")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(stress_download, "DEFAULT_FOLDER", folder)
        yield folder
