"""Write the whole-engine scorecard.

Usage: `uv run python -m household_planner.evaluation --sources DATA_FOLDER`
"""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

import yaml

from household_planner.evaluation.whole_engine import (
    evaluate,
    example_priors,
    example_scenarios,
    format_scorecard,
    load_fits,
    load_public_history,
)


def main(argv: list[str] | None = None) -> None:
    """Run the whole-engine checks and print or write the scorecard."""
    parser = argparse.ArgumentParser(prog="python -m household_planner.evaluation")
    parser.add_argument(
        "--sources",
        type=Path,
        required=True,
        help="Folder of market series outside the repository.",
    )
    parser.add_argument(
        "--fits", type=Path, default=None, help="Saved-fit folder. Defaults to fits/uk."
    )
    parser.add_argument("--paths", type=int, default=50_000)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    series, bank = load_public_history(args.sources)
    scorecard = evaluate(
        example_scenarios(),
        example_priors(),
        load_fits() if args.fits is None else load_fits(args.fits),
        series,
        bank,
        n_paths=args.paths,
        seed=args.seed,
        data_version=_data_version(args.sources),
        engine=_engine_id(),
    )
    text = format_scorecard(scorecard)
    if args.out is None:
        print(text, end="")
    else:
        args.out.write_text(text, encoding="utf-8")


def _engine_id() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _data_version(sources: Path) -> str:
    versions = [
        "MM23-D7BT-2026-12-16",
        "MM23-CHAW-2026-12-16",
        "BoE-IUDBEDR-2026-12-01",
        "BoE-IUMBV34-2026-12-07",
        "BoE-IUMB6VL-2026-12-07",
        "BoE-IUDMNZC-2026-12-17",
        "UKHPI-2026-10",
    ]
    provenance = sources / "provenance.yaml"
    if provenance.is_file():
        raw = yaml.safe_load(provenance.read_text(encoding="utf-8"))
        for name in ("developed", "us_large_cap", "usd_gbp"):
            version = raw.get("series", {}).get(name, {}).get("version")
            if version:
                versions.append(str(version))
    return "; ".join(versions)


if __name__ == "__main__":
    main()
