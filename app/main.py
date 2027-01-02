"""Starts the Household Planner app on localhost.

Usage: `./scripts/run-app.sh [CONFIG_FOLDER]`

A checkout with no folder uses the UK historical fits in `fits/uk`. An external config folder
with its own complete `fits` set runs with those fits.

The server keeps one workspace in memory, so reloading the page keeps edits and results.
Restarting the app starts again from the config folder.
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

    state = load_state(args.folder)

    def page() -> None:
        Shell(state)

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
