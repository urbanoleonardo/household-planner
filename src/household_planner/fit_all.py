"""Fit every economic model into a config folder with one command.

Usage: `uv run python -m household_planner.fit_all CONFIG_FOLDER`
"""

from __future__ import annotations

import argparse
from pathlib import Path

from household_planner import (
    correlations,
    house_prices_model,
    inflation_model,
    interest_rates_model,
    investment_model,
)
from household_planner.config_io import REPOSITORY_ROOT

FITS_FOLDER = "fits"
"""The folder inside a config folder that receives the saved fits."""
DATA_FOLDER = "investment-data"
"""The folder inside a config folder that holds the downloaded investment series."""


def fit_all(config_folder: Path) -> Path:
    """Download the local data and run every fit command for a config folder.

    Args:
        config_folder: An existing folder outside the repository.

    Returns:
        The `fits` folder that holds the saved fits.

    Raises:
        ValueError: If the folder is missing or inside the repository.
    """
    folder = config_folder.expanduser().resolve()
    if folder.is_relative_to(REPOSITORY_ROOT):
        raise ValueError(f"{folder}: the config folder must be outside the repository.")
    if not folder.is_dir():
        raise ValueError(f"{folder}: config folder not found.")
    fits, data = str(folder / FITS_FOLDER), str(folder / DATA_FOLDER)
    # Investments go first, so a failed download stops the run before any fitting.
    investment_model.main([fits, data, "--download"])
    inflation_model.main([fits])
    house_prices_model.main([fits])
    interest_rates_model.main([fits])
    correlations.main([fits, data])
    return Path(fits)


def main(argv: list[str] | None = None) -> None:
    """Download data and fit every economic model into a config folder's fits directory."""
    parser = argparse.ArgumentParser(
        prog="python -m household_planner.fit_all", description=main.__doc__
    )
    parser.add_argument("folder", type=Path, help="Config folder outside the repository.")
    args = parser.parse_args(argv)
    print(f"Saved every fit in {fit_all(args.folder)}")


if __name__ == "__main__":
    main()
