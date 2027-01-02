"""Write the evaluation scorecard.

Usage:
  `uv run python -m household_planner.evaluation --sources DATA_FOLDER`
  `uv run python -m household_planner.evaluation --household-check FOLDER`
  `uv run python -m household_planner.evaluation --household-check FOLDER --sources DATA_FOLDER
  --scenario NAME`
  `uv run python -m household_planner.evaluation --save-snapshot FOLDER`
  `uv run python -m household_planner.evaluation --compare-snapshot FILE --actuals FILE`
"""

from __future__ import annotations

import argparse
import subprocess
from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from pathlib import Path

import yaml

from household_planner.calendar import CalendarMonth
from household_planner.config import load_market_priors
from household_planner.evaluation.household_check import (
    RECORDS_NAME,
    check_household,
    format_household_scorecard,
    household_file,
    output_path,
)
from household_planner.evaluation.tracking import (
    Snapshot,
    compare,
    comparison_path,
    forecast_scenario,
    format_comparison,
    load_actuals,
    read_snapshot,
    snapshot_path,
    write_snapshot,
)
from household_planner.evaluation.whole_engine import (
    evaluate,
    example_priors,
    example_scenarios,
    format_scorecard,
    load_fits,
    load_public_history,
)
from household_planner.events.scenario import ResolvedScenario, load_scenarios
from household_planner.fits import SavedFit
from household_planner.stress_cases import find_hpi_file, hpi_release


def main(argv: list[str] | None = None) -> None:
    """Run the requested checks and print or write the scorecard."""
    parser = argparse.ArgumentParser(prog="python -m household_planner.evaluation")
    parser.add_argument(
        "--sources",
        type=Path,
        default=None,
        help="Folder of market series outside the repository.",
    )
    parser.add_argument(
        "--household-check",
        type=Path,
        default=None,
        help=(
            "Household folder with household.yaml and household-check.yaml. "
            "With --sources, household-check.yaml is optional."
        ),
    )
    parser.add_argument(
        "--scenario",
        action="append",
        default=None,
        metavar="NAME",
        help=(
            "Scenario for the whole-engine checks or a snapshot. Repeat to choose several. "
            "Defaults to every scenario."
        ),
    )
    parser.add_argument(
        "--fits", type=Path, default=None, help="Saved-fit folder. Defaults to fits/uk."
    )
    parser.add_argument(
        "--save-snapshot",
        type=Path,
        default=None,
        metavar="FOLDER",
        help="Save a dated forecast snapshot for the household in this folder.",
    )
    parser.add_argument(
        "--date",
        type=date.fromisoformat,
        default=None,
        metavar="YYYY-MM-DD",
        help="Date of a new snapshot. Defaults to today.",
    )
    parser.add_argument(
        "--compare-snapshot",
        type=Path,
        default=None,
        metavar="FILE",
        help="Compare actual balances with a saved forecast snapshot.",
    )
    parser.add_argument(
        "--actuals",
        type=Path,
        default=None,
        metavar="FILE",
        help="YAML file of actual balances for --compare-snapshot.",
    )
    parser.add_argument("--paths", type=int, default=50_000)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    if _run_tracking(parser, args):
        return
    if args.household_check is None and args.sources is None:
        parser.error("--sources is required unless --household-check is set")
    if args.scenario is not None and args.sources is None:
        parser.error("--scenario needs --sources, because it applies to the whole-engine checks")

    destination = args.out
    if args.household_check is not None:
        destination = output_path(args.household_check, args.out)

    texts: list[str] = []
    notes: tuple[str, ...] = ()
    if args.household_check is not None:
        records = args.household_check.expanduser() / RECORDS_NAME
        if args.sources is not None and not records.exists():
            notes = (f"Household checks skipped: {RECORDS_NAME} not found.",)
        else:
            household_card = check_household(args.household_check)
            texts.append(format_household_scorecard(household_card))
    if args.sources is not None:
        texts.append(_whole_engine(args, notes))
    text = "\n".join(texts)

    if destination is None:
        print(text, end="")
    else:
        destination.write_text(text, encoding="utf-8")


def _run_tracking(parser: argparse.ArgumentParser, args: argparse.Namespace) -> bool:
    """Run a snapshot command if one was given, and return whether it ran."""
    if args.date is not None and args.save_snapshot is None:
        parser.error("--date needs --save-snapshot")
    if (args.compare_snapshot is None) != (args.actuals is None):
        parser.error("--compare-snapshot and --actuals go together")
    if args.save_snapshot is None and args.compare_snapshot is None:
        return False
    if args.sources is not None or args.household_check is not None:
        parser.error("snapshot commands cannot be combined with --sources or --household-check")
    if args.save_snapshot is not None and args.compare_snapshot is not None:
        parser.error("choose one of --save-snapshot and --compare-snapshot")
    if args.save_snapshot is not None:
        _save_snapshot(args)
    else:
        _compare_snapshot(args)
    return True


def _save_snapshot(args: argparse.Namespace) -> None:
    folder = args.save_snapshot.expanduser()
    saved_on = date.today() if args.date is None else args.date
    destination = snapshot_path(folder, saved_on, args.out)
    scenarios = load_scenarios(
        household_file(folder), current_month=CalendarMonth(saved_on.year, saved_on.month)
    )
    chosen = _choose_scenarios(scenarios, args.scenario)
    priors = load_market_priors(_market_file(folder))
    fits = _household_fits(folder, args.fits)
    forecasts = tuple(
        forecast_scenario(scenario, priors, fits, n_paths=args.paths, seed=args.seed)
        for scenario in chosen
    )
    write_snapshot(Snapshot(saved_on, _engine_id(), args.paths, args.seed, forecasts), destination)
    print(f"Saved forecast snapshot to {destination}")


def _compare_snapshot(args: argparse.Namespace) -> None:
    destination = comparison_path(args.compare_snapshot, args.actuals, args.out)
    snapshot = read_snapshot(args.compare_snapshot)
    by_name = {forecast.name: forecast for forecast in snapshot.scenarios}
    chosen = [by_name[name] for name in _choose_names(tuple(by_name), args.scenario)]
    rows = compare(chosen, load_actuals(args.actuals))
    destination.write_text(format_comparison(snapshot, rows), encoding="utf-8")
    print(f"Saved forecast comparison to {destination}")


def _choose_scenarios(
    scenarios: Sequence[ResolvedScenario], names: Sequence[str] | None
) -> tuple[ResolvedScenario, ...]:
    """Return the named scenarios in the order given, or every scenario."""
    if names is None:
        return tuple(scenarios)
    by_name = {scenario.name: scenario for scenario in scenarios}
    return tuple(by_name[name] for name in _choose_names(tuple(by_name), names))


def _choose_names(available: Sequence[str], names: Sequence[str] | None) -> tuple[str, ...]:
    """Return the chosen names in the order given, or every available name."""
    if names is None:
        return tuple(available)
    by_name = set(available)
    unknown = [name for name in names if name not in by_name]
    if unknown:
        known = ", ".join(repr(name) for name in available)
        missing = ", ".join(repr(name) for name in unknown)
        raise SystemExit(f"Unknown scenario {missing}. Available scenarios: {known}.")
    return tuple(dict.fromkeys(names))


def _whole_engine(args: argparse.Namespace, notes: tuple[str, ...] = ()) -> str:
    """Run the whole-engine checks and return the scorecard."""
    if args.household_check is None:
        scenarios = example_scenarios()
        priors = example_priors()
        fits = load_fits() if args.fits is None else load_fits(args.fits)
    else:
        folder = args.household_check.expanduser()
        scenarios = load_scenarios(household_file(folder))
        priors = load_market_priors(_market_file(folder))
        fits = _household_fits(folder, args.fits)
    chosen = _choose_scenarios(scenarios, args.scenario)
    if args.scenario is not None:
        listed = ", ".join(scenario.name for scenario in chosen)
        notes = (*notes, f"Scenarios evaluated: {listed}. The first is used for every check.")
    series, bank = load_public_history(args.sources)
    scorecard = evaluate(
        chosen,
        priors,
        fits,
        series,
        bank,
        n_paths=args.paths,
        seed=args.seed,
        data_version=_data_version(args.sources),
        engine=_engine_id(),
    )
    if notes:
        scorecard = replace(scorecard, notes=(*notes, *scorecard.notes))
    return format_scorecard(scorecard)


def _household_fits(folder: Path, requested: Path | None) -> dict[str, SavedFit]:
    """Load the requested fits, the household's own fits, or the built-in UK fits.

    A missing `fits/` folder, or one holding nothing but hidden files, uses the UK fits.
    """
    if requested is not None:
        return load_fits(requested) if Path(requested).is_dir() else load_fits()
    own = folder / "fits"
    if not own.is_dir() or all(path.name.startswith(".") for path in own.iterdir()):
        return load_fits()
    return load_fits(own)


def _market_file(folder: Path) -> Path:
    candidates = [folder / "market.yaml", folder / "example_market.yaml"]
    found = [path for path in candidates if path.exists()]
    if len(found) > 1:
        raise SystemExit(f"{folder}: keep only one of market.yaml and example_market.yaml.")
    if not found:
        raise SystemExit(f"{folder}: no market.yaml or example_market.yaml file.")
    return found[0]


def _engine_id() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _hpi_version(sources: Path) -> str:
    path = find_hpi_file(sources.expanduser())
    return "UKHPI-unknown" if path is None else f"UKHPI-{hpi_release(path)}"


def _data_version(sources: Path) -> str:
    versions = [
        "MM23-D7BT-2026-12-16",
        "MM23-CHAW-2026-12-16",
        "BoE-IUDBEDR-2026-12-01",
        "BoE-IUMBV34-2026-12-07",
        "BoE-IUMB6VL-2026-12-07",
        "BoE-IUDMNZC-2026-12-17",
        _hpi_version(sources),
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
