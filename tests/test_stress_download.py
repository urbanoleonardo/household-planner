"""Tests for the stress data download, with synthetic files and no network."""

from datetime import date
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError, URLError

import pytest

from household_planner import stress_download
from household_planner.config import DEFAULT_CONFIG_FOLDER, ConfigError
from household_planner.stress_cases import (
    BANK_FILE,
    EXCHANGE_FILE,
    load_bank_of_england,
    load_historical_series,
)
from household_planner.stress_download import download_stress_data, main
from tests.test_stress_cases import write_complete_sources

RELEASE = "UK-HPI-full-file-2027-01.csv"


@pytest.fixture
def published(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes]:
    """Serve synthetic files by address."""
    source = tmp_path / "publisher"
    source.mkdir()
    write_complete_sources(source)
    files = {
        url: (source / name).read_bytes() for name, url in stress_download.source_urls().items()
    }
    files[stress_download.HPI_URL + RELEASE] = (
        source / "UK-HPI-full-file-2026-10.csv"
    ).read_bytes()

    def fetch(url: str) -> bytes:
        if url not in files:
            raise HTTPError(url, 404, "Not Found", Message(), None)
        return files[url]

    candidates = stress_download._hpi_urls(date(2027, 3, 1))
    monkeypatch.setattr(stress_download, "_fetch", fetch)
    monkeypatch.setattr(stress_download, "_hpi_urls", lambda _today: candidates)
    monkeypatch.setattr(stress_download, "DEFAULT_FOLDER", tmp_path / "default")
    return files


def test_one_command_prepares_every_case(
    tmp_path: Path, published: dict[str, bytes], capsys: pytest.CaptureFixture[str]
) -> None:
    main([])
    folder = tmp_path / "default"
    assert len(list(folder.iterdir())) == 5
    assert (folder / RELEASE).is_file()
    assert capsys.readouterr().out.count("Ready:") == 5
    load_historical_series(folder)
    load_bank_of_england(folder)
    published.clear()
    assert len(download_stress_data()) == 5


def test_folder_inside_the_repository_is_refused() -> None:
    with pytest.raises(ConfigError, match="outside the repository"):
        download_stress_data(DEFAULT_CONFIG_FOLDER / "stress")
    assert not (DEFAULT_CONFIG_FOLDER / "stress").exists()


def test_failures_name_each_file_and_keep_the_rest(
    tmp_path: Path, published: dict[str, bytes]
) -> None:
    urls = stress_download.source_urls()
    del published[urls[BANK_FILE]]
    published[urls[EXCHANGE_FILE]] = b"<html>busy</html>"
    folder = tmp_path / "data"
    with pytest.raises(SystemExit) as stopped:
        main([str(folder)])
    assert f"{BANK_FILE} is missing" in str(stopped.value)
    assert f"{EXCHANGE_FILE} is missing" in str(stopped.value)
    assert len(list(folder.iterdir())) == 3


def test_unusable_file_is_replaced(tmp_path: Path, published: dict[str, bytes]) -> None:
    del published
    folder = tmp_path / "data"
    folder.mkdir()
    (folder / "Developed_3_Factors_CSV.zip").write_bytes(b"broken")
    (folder / "UK-HPI-full-file-2027-02.csv").write_bytes(b"broken")
    download_stress_data(folder)
    assert len(list(folder.iterdir())) == 5
    load_historical_series(folder)


def test_network_failure_names_every_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def offline(url: str) -> bytes:
        raise URLError(f"offline: {url}")

    monkeypatch.setattr(stress_download, "_fetch", offline)
    with pytest.raises(ConfigError) as stopped:
        download_stress_data(tmp_path)
    assert str(stopped.value).count("is missing") == 5
