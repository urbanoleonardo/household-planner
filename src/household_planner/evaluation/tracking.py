"""Save dated forecast snapshots and compare later actual balances with them.

Snapshots hold the 10th, 50th, and 90th percentiles of each balance at the end of each month,
in the pounds of that month, so they compare directly with statements. Comparisons are
informational and have no pass or miss.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from household_planner.calendar import Calendar, CalendarMonth
from household_planner.config import ConfigError, MarketPriors
from household_planner.config_io import REPOSITORY_ROOT
from household_planner.engine import run_simulation
from household_planner.events.child import ACCOUNT_PREFIX
from household_planner.events.scenario import ResolvedScenario
from household_planner.macro import Fits
from household_planner.monthly import PERCENTILES, WEALTH_METRICS
from household_planner.result import MEMBER_PENSION_PREFIX, member_pension_metric
from household_planner.trace import CASH, HOME_VALUE, MORTGAGE, UNPAID, MonthTrace

FORMAT_VERSION = 1
BASIS = "nominal"
TRACKED = (*WEALTH_METRICS, "home_value", "mortgage_balance")
INSIDE = "inside"
BELOW = "below"
ABOVE = "above"
NOT_COVERED = "outside forecast period"

_ACCOUNT = "account."
_PENSION = "pension."
_CHILD = f"{_ACCOUNT}{ACCOUNT_PREFIX}"


@dataclass(frozen=True)
class Range:
    """The 10th, 50th, and 90th percentiles of one balance in one month."""

    p10: float
    p50: float
    p90: float


@dataclass(frozen=True)
class ScenarioForecast:
    """Monthly ranges of one scenario, by balance name."""

    name: str
    start: CalendarMonth
    balances: Mapping[str, tuple[Range, ...]]

    @property
    def months(self) -> int:
        """Number of forecast months."""
        return len(self.balances["total_wealth"])


@dataclass(frozen=True)
class Snapshot:
    """A dated forecast of one or more scenarios."""

    saved_on: date
    engine: str
    paths: int
    seed: int
    scenarios: tuple[ScenarioForecast, ...]


@dataclass(frozen=True)
class Actual:
    """One balance recorded at the end of one month."""

    month: CalendarMonth
    balance: str
    value: float


@dataclass(frozen=True)
class Comparison:
    """Where one actual balance fell against one scenario's forecast."""

    scenario: str
    actual: Actual
    forecast: Range | None
    position: str


def outside_repository(path: str | Path, what: str) -> Path:
    """Return the resolved path, refusing any path inside the repository."""
    resolved = Path(path).expanduser().resolve()
    if resolved.is_relative_to(REPOSITORY_ROOT.resolve()):
        raise ConfigError(f"{resolved}: {what} cannot be inside the repository.", key="out")
    return resolved


def snapshot_path(folder: Path, saved_on: date, requested: Path | None = None) -> Path:
    """Return a new path outside the repository for a snapshot."""
    default = folder.expanduser() / f"forecast-snapshot-{saved_on.isoformat()}.json"
    path = outside_repository(default if requested is None else requested, "a forecast snapshot")
    if path.exists():
        raise ConfigError(f"{path}: already exists. Choose another path with --out.", key="out")
    _require_parent(path)
    return path


def comparison_path(snapshot: Path, actuals: Path, requested: Path | None = None) -> Path:
    """Return where a comparison may be written, by default beside the snapshot."""
    source = Path(snapshot).expanduser().resolve()
    default = source.with_name(f"{source.stem}-comparison.md")
    path = outside_repository(default if requested is None else requested, "a comparison")
    if path in (source, Path(actuals).expanduser().resolve()):
        raise ConfigError(f"{path}: a comparison cannot overwrite its inputs.", key="out")
    _require_parent(path)
    return path


def _require_parent(path: Path) -> None:
    if not path.parent.is_dir():
        raise ConfigError(f"{path.parent}: folder not found.", key="out")


def nominal_balances(trace: MonthTrace) -> dict[str, np.ndarray]:
    """Return each tracked balance at the end of a month, in that month's pounds.

    Pensions keep their full balance, without the pension tax rate, to match statements.
    """
    closing = trace.closing
    zero = np.zeros_like(trace.cpi_cum)

    def total(prefix: str, skip: str | None = None) -> np.ndarray:
        values = [
            value
            for name, value in closing.items()
            if name.startswith(prefix) and (skip is None or not name.startswith(skip))
        ]
        return np.sum(values, axis=0) if values else zero

    liquid = closing[CASH] + total(_ACCOUNT, skip=_CHILD)
    pension = total(_PENSION)
    equity = closing[HOME_VALUE] - closing[MORTGAGE]
    unpaid = closing[UNPAID]
    balances = {
        "total_wealth": liquid + pension + equity - unpaid,
        "accessible_savings": liquid,
        "emergency_cash": closing[CASH],
        "pension": pension,
        "home_equity": equity,
        "child_savings": total(_CHILD),
        "unpaid": unpaid,
        "home_value": closing[HOME_VALUE],
        "mortgage_balance": closing[MORTGAGE],
    }
    for name, value in closing.items():
        if name.startswith(_PENSION):
            balances[member_pension_metric(name.removeprefix(_PENSION))] = value
    return balances


def forecast_scenario(
    scenario: ResolvedScenario, priors: MarketPriors, fits: Fits, *, n_paths: int, seed: int
) -> ScenarioForecast:
    """Simulate one scenario and keep its monthly balance ranges."""
    rows: dict[str, list[Range]] = {}

    def record(trace: MonthTrace) -> None:
        for name, values in nominal_balances(trace).items():
            p10, p50, p90 = (float(round(float(p))) for p in np.percentile(values, PERCENTILES))
            rows.setdefault(name, []).append(Range(p10, p50, p90))

    run_simulation(scenario, priors, n_paths=n_paths, seed=seed, fits=fits, trace=record)
    return ScenarioForecast(
        scenario.name, scenario.calendar.start, {name: tuple(r) for name, r in rows.items()}
    )


def write_snapshot(snapshot: Snapshot, path: Path) -> None:
    """Write a snapshot to a new JSON file outside the repository."""
    target = outside_repository(path, "a forecast snapshot")
    payload = {
        "format_version": FORMAT_VERSION,
        "saved_on": snapshot.saved_on.isoformat(),
        "basis": BASIS,
        "engine": snapshot.engine,
        "paths": snapshot.paths,
        "seed": snapshot.seed,
        "scenarios": [
            {
                "name": forecast.name,
                "start": str(forecast.start),
                "balances": {
                    name: [[r.p10, r.p50, r.p90] for r in ranges]
                    for name, ranges in forecast.balances.items()
                },
            }
            for forecast in snapshot.scenarios
        ],
    }
    with target.open("x", encoding="utf-8") as file:
        json.dump(payload, file, allow_nan=False)
        file.write("\n")


def read_snapshot(path: Path) -> Snapshot:
    """Read a snapshot written by `write_snapshot`."""
    source = outside_repository(path, "a forecast snapshot")
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
        if raw["format_version"] != FORMAT_VERSION or raw["basis"] != BASIS:
            raise ValueError("unsupported format")
        scenarios = tuple(_read_forecast(item) for item in raw["scenarios"])
        if not scenarios:
            raise ValueError("no scenarios")
        return Snapshot(
            date.fromisoformat(raw["saved_on"]),
            str(raw["engine"]),
            int(raw["paths"]),
            int(raw["seed"]),
            scenarios,
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise ConfigError(f"{source}: cannot read forecast snapshot ({error}).") from error


def _read_forecast(raw: Mapping[str, Any]) -> ScenarioForecast:
    balances = {
        str(name): tuple(Range(*(_number(value) for value in row)) for row in rows)
        for name, rows in raw["balances"].items()
    }
    forecast = ScenarioForecast(str(raw["name"]), _month(raw["start"]), balances)
    if not forecast.months or any(len(r) != forecast.months for r in balances.values()):
        raise ValueError("balances must cover the same months")
    return forecast


def _month(value: object) -> CalendarMonth:
    match = re.fullmatch(r"(\d{4})-(\d{2})", str(value))
    if match is None:
        raise ValueError(f"month must be written as YYYY-MM, got {value!r}")
    return CalendarMonth(int(match[1]), int(match[2]))


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise ValueError(f"expected a number, got {value!r}")
    return float(value)


def load_actuals(path: Path) -> tuple[Actual, ...]:
    """Load actual balances from a YAML file outside the repository."""
    source = outside_repository(path, "actual balances")
    try:
        raw = yaml.safe_load(source.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or set(raw) != {"actuals"}:
            raise ValueError("expected one top-level key, actuals")
        entries = raw["actuals"]
        if not isinstance(entries, list) or not entries:
            raise ValueError("actuals must be a non-empty list")
        actuals: list[Actual] = []
        seen: set[CalendarMonth] = set()
        for entry in entries:
            if not isinstance(entry, dict) or "month" not in entry or len(entry) < 2:
                raise ValueError("each entry needs a month and at least one balance")
            month = _month(entry["month"])
            if month in seen:
                raise ValueError(f"month {month} is listed twice")
            seen.add(month)
            for name, value in entry.items():
                if name == "month":
                    continue
                if name not in TRACKED and not str(name).startswith(MEMBER_PENSION_PREFIX):
                    raise ValueError(f"unknown balance {name!r}. Known: {', '.join(TRACKED)}")
                actuals.append(Actual(month, str(name), _number(value)))
    except (OSError, ValueError, yaml.YAMLError) as error:
        raise ConfigError(f"{source}: cannot read actual balances ({error}).") from error
    return tuple(sorted(actuals, key=lambda actual: actual.month))


def _position(value: float, forecast: Range) -> str:
    if value < forecast.p10:
        return BELOW
    if value > forecast.p90:
        return ABOVE
    return INSIDE


def compare(
    forecasts: Sequence[ScenarioForecast], actuals: Sequence[Actual]
) -> tuple[Comparison, ...]:
    """Place each actual balance below, inside, or above each forecast's range."""
    rows: list[Comparison] = []
    for forecast in forecasts:
        calendar = Calendar(forecast.start)
        for actual in actuals:
            ranges = forecast.balances.get(actual.balance)
            if ranges is None:
                raise ConfigError(
                    f"Scenario {forecast.name!r} has no forecast for {actual.balance!r}. "
                    f"Available: {', '.join(forecast.balances)}."
                )
            offset = calendar.offset_of(actual.month)
            if not 0 <= offset < forecast.months:
                rows.append(Comparison(forecast.name, actual, None, NOT_COVERED))
                continue
            rows.append(
                Comparison(
                    forecast.name, actual, ranges[offset], _position(actual.value, ranges[offset])
                )
            )
    return tuple(rows)


def _money(value: float) -> str:
    return f"-£{-value:,.0f}" if value < 0 else f"£{value:,.0f}"


def format_comparison(snapshot: Snapshot, rows: Sequence[Comparison]) -> str:
    """Return the comparison as Markdown, with one table per scenario."""
    lines = [
        "# Forecast comparison",
        "",
        (
            f"Snapshot saved on {snapshot.saved_on.isoformat()} "
            f"({snapshot.paths:,} futures, seed {snapshot.seed}, engine {snapshot.engine})."
        ),
        "",
        (
            "The range runs from the 10th to the 90th percentile at the end of each month, in the "
            "pounds of that month. A well-calibrated range holds about 80% of outcomes."
        ),
        "",
        (
            "This comparison is informational. One household follows a single path, so its months "
            "and balances move together and a run of misses is weak evidence about the model."
        ),
    ]
    for name in dict.fromkeys(row.scenario for row in rows):
        chosen = [row for row in rows if row.scenario == name]
        covered = sum(row.forecast is not None for row in chosen)
        inside = sum(row.position == INSIDE for row in chosen)
        lines += [
            "",
            f"## {name}",
            "",
            f"{inside} of {covered} compared balances fell inside the range.",
            "",
            "| Month | Balance | Actual | 10th | Median | 90th | Gap to median | Position |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for row in chosen:
            f = row.forecast
            cells = (
                ["–"] * 4
                if f is None
                else [_money(v) for v in (f.p10, f.p50, f.p90, row.actual.value - f.p50)]
            )
            values = [str(row.actual.month), row.actual.balance, _money(row.actual.value)]
            lines.append("| " + " | ".join([*values, *cells, row.position]) + " |")
    lines.append("")
    return "\n".join(lines)
