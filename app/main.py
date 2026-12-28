"""Starts the Household Planner app on localhost.

Usage: `uv run --extra app python -m app.main [CONFIG_FOLDER]`

To use fitted economic models, first run
`uv run python -m household_planner.fit_all CONFIG_FOLDER`, which saves them in the folder's
`fits` directory.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

import yaml
from nicegui import ui

from app.adapter import load_inputs
from app.layout import Shell
from app.state import AppState
from household_planner.config import ConfigError

HOST = "127.0.0.1"
PORT = 8080


def load_state(folder: Path | None) -> AppState:
    """Load a config folder into a new app state, keeping any loading error."""
    name = "Baseline example" if folder is None else folder.expanduser().resolve().name
    try:
        return AppState(load_inputs(folder), name, config_folder=folder)
    except (ConfigError, yaml.YAMLError, OSError, UnicodeDecodeError) as error:
        return AppState(None, name, load_error=str(error))


def main(argv: Sequence[str] | None = None) -> None:
    """Start the app."""
    parser = argparse.ArgumentParser(
        prog="python -m app.main", description="Start the Household Planner app on localhost."
    )
    parser.add_argument("folder", nargs="?", type=Path, help="external config folder")
    parser.add_argument("--port", type=int, default=PORT, help="port on localhost")
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser")
    args = parser.parse_args(argv)

    def page() -> None:
        Shell(load_state(args.folder))

    ui.run(
        page,
        host=HOST,
        port=args.port,
        title="Household Planner",
        show=not args.no_browser,
        reload=False,
    )


if __name__ == "__main__":
    main()
