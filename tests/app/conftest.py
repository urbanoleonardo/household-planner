"""Shared fixtures for the app tests."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from app.storage import STORE_VARIABLE


@pytest.fixture(autouse=True)
def saved_sets_folder(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """Point the saved-sets folder at a temporary folder for each test."""
    folder = tmp_path_factory.mktemp("saved-sets")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(STORE_VARIABLE, str(folder))
        yield folder
