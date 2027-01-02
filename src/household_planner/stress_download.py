"""Download the market data that the stress cases need into a folder outside the repository.

Run `python -m household_planner.stress_download [folder]`. See
`docs/modeling/temporary-job-loss.md`.
"""

from __future__ import annotations

import argparse
import http.client
import tempfile
from datetime import date
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import yaml

from household_planner.config import ConfigError
from household_planner.config_io import REPOSITORY_ROOT
from household_planner.investment_model import DATA_FOLDER
from household_planner.stress_cases import (
    BANK_FILE,
    DEVELOPED_FILE,
    EXCHANGE_FILE,
    HPI_FILE,
    US_LARGE_CAP_FILE,
    check_source,
    find_hpi_file,
)
from household_planner.uk_averages import USER_AGENT

DEFAULT_FOLDER = Path("~/.household-planner/stress-data")
"""User folder that holds the downloaded files unless another is named."""
COMMAND = "uv run python -m household_planner.stress_download"
HPI_URL = "https://publicdata.landregistry.gov.uk/market-trend-data/house-price-index-data/"
BANK_URL = f"https://www.bankofengland.co.uk/-/media/boe/files/stress-testing/2025/{BANK_FILE}"
HPI_LOOKBACK_MONTHS = 6
"""Months searched, newest first, for the latest published house price release."""


def default_folder() -> Path:
    """Return the default user folder for stress data."""
    return DEFAULT_FOLDER.expanduser()


def source_urls() -> dict[str, str]:
    """Return the download address of each fixed-name source file."""
    local = yaml.safe_load((DATA_FOLDER / "metadata.yaml").read_text(encoding="utf-8"))["local"]
    urls = {entry["file"]: entry["url"] for entry in local.values()}
    fixed = {name: urls[name] for name in (DEVELOPED_FILE, US_LARGE_CAP_FILE, EXCHANGE_FILE)}
    return fixed | {BANK_FILE: BANK_URL}


def download_stress_data(folder: str | Path | None = None) -> tuple[Path, ...]:
    """Download and check the five source files, keeping usable files already present.

    Args:
        folder: Destination outside the repository. Defaults to `default_folder()`.

    Returns:
        The paths of the five files.

    Raises:
        ConfigError: If the folder is inside the repository, or a file could not be
            downloaded or read. The other files are still downloaded.
    """
    target = (default_folder() if folder is None else Path(folder)).expanduser().resolve()
    if target.is_relative_to(REPOSITORY_ROOT):
        raise ConfigError(f"{target}: downloaded data must stay outside the repository.")
    target.mkdir(parents=True, exist_ok=True)
    sources: dict[str, tuple[str, ...]] = {HPI_FILE: _hpi_urls(date.today())}
    sources |= {name: (url,) for name, url in source_urls().items()}
    ready: list[Path] = []
    failures: list[str] = []
    for name, urls in sources.items():
        try:
            ready.append(_prepare(target, name, urls))
        except (OSError, http.client.HTTPException, ConfigError) as error:
            failures.append(f"{name} is missing: {error}")
    if failures:
        raise ConfigError(f"Could not prepare stress data in {target}.\n" + "\n".join(failures))
    return tuple(ready)


def _hpi_urls(today: date) -> tuple[str, ...]:
    """Return candidate addresses of the house price file, newest release first."""
    latest = today.year * 12 + today.month - 1
    urls = []
    for index in range(latest, latest - HPI_LOOKBACK_MONTHS, -1):
        year, month = divmod(index, 12)
        urls.append(f"{HPI_URL}UK-HPI-full-file-{year:04d}-{month + 1:02d}.csv")
    return tuple(urls)


def _prepare(folder: Path, name: str, urls: tuple[str, ...]) -> Path:
    existing = find_hpi_file(folder) if name == HPI_FILE else folder / name
    if existing is not None and existing.is_file():
        try:
            check_source(existing)
            return existing
        except ConfigError:
            pass  # Download a replacement for the unusable file.
    url, content = _fetch_first(urls)
    path = folder / url.rsplit("/", 1)[-1] if name == HPI_FILE else folder / name
    with tempfile.TemporaryDirectory(dir=folder) as scratch:
        staged = Path(scratch) / path.name
        staged.write_bytes(content)
        check_source(staged)
        if existing is not None and existing > path:
            existing.unlink()  # A later unusable release would hide the new one.
        staged.replace(path)
    return path


def _fetch_first(urls: tuple[str, ...]) -> tuple[str, bytes]:
    for url in urls[:-1]:
        try:
            return url, _fetch(url)
        except HTTPError as error:
            if error.code not in (403, 404):
                raise
    return urls[-1], _fetch(urls[-1])


def _fetch(url: str) -> bytes:
    request = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(request, timeout=120) as response:
        return response.read()


def main(argv: list[str] | None = None) -> None:
    """Download the stress data from the command line."""
    parser = argparse.ArgumentParser(
        prog="python -m household_planner.stress_download",
        description="Download the market data for the stress cases.",
    )
    parser.add_argument(
        "folder", nargs="?", type=Path, help=f"destination folder (default: {DEFAULT_FOLDER})"
    )
    args = parser.parse_args(argv)
    try:
        files = download_stress_data(args.folder)
    except (ConfigError, OSError) as error:
        raise SystemExit(str(error)) from error
    for path in files:
        print(f"Ready: {path}")


if __name__ == "__main__":
    main()
