"""Tests for the app's engine adapter and output labels."""

import inspect
import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from app import adapter
from app.adapter import ScenarioResult, load_inputs, run_scenarios
from app.outputs import (
    BASIS_HEADINGS,
    SAVINGS_CASH,
    SAVINGS_ISA,
    SAVINGS_OTHER,
    UNPAID_FIELDS,
    Basis,
    Output,
    member_output_key,
)
from household_planner.calendar import CalendarMonth, SimulationPeriod
from household_planner.config import (
    CURRENT_MONTH,
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    ConfigSet,
)
from household_planner.engine import run_simulation
from household_planner.events.base import Timing
from household_planner.events.scenario import ResolvedScenario, resolve_scenarios
from household_planner.result import OUTPUT_BASIS, SimulationResult
from tests.example_fixture import EARLIER_EXAMPLE


def _reported_value(result: SimulationResult, key: str) -> int | float | None:
    """Return the engine figure behind one labeled output."""
    if key in OUTPUT_BASIS:
        return getattr(result, key)
    if key in UNPAID_FIELDS:
        return getattr(result.unpaid, UNPAID_FIELDS[key])
    if result.savings is not None:
        savings = {
            SAVINGS_CASH: result.savings.emergency_cash,
            SAVINGS_ISA: result.savings.isa,
            SAVINGS_OTHER: result.savings.other_savings,
        }
        if key in savings:
            return savings[key]
    for member in result.members:
        figures = {
            member_output_key(member.member, "pension"): member.end_pension,
            member_output_key(member.member, "pension_added"): member.pension_added,
            member_output_key(member.member, "wealth"): member.end_wealth,
            member_output_key(member.member, "savings_share"): member.savings_share,
            member_output_key(member.member, "equity_share"): member.equity_share,
            member_output_key(member.member, "unpaid_share"): member.unpaid_share,
            member_output_key(member.member, "wealth_added"): member.wealth_added,
        }
        if key in figures:
            return figures[key]
    raise AssertionError(f"No reported value for '{key}'.")


HOUSING = (
    "ltv_within_threshold_pct",
    "remortgage_payment_p50",
    "home_budget_1",
    "home_budget_2",
    "home_budget_3",
    "home_price_1",
    "home_price_2",
    "home_price_3",
)
BUDGETS = ("home_budget_1", "home_budget_2", "home_budget_3")


@pytest.fixture(scope="module")
def config() -> ConfigSet:
    """Return the synthetic example inputs."""
    return load_inputs()


def _names(config: ConfigSet) -> list[str]:
    """Return the scenario names in config order."""
    return [scenario.name for scenario in config.household.scenarios]


def _run_first(config: ConfigSet) -> dict[str, Output]:
    """Run the first scenario and return its outputs by key."""
    (run,) = run_scenarios(config, _names(config)[:1], n_paths=10)
    return {output.key: output for output in run.outputs}


def test_load_inputs_defaults_to_examples(config: ConfigSet) -> None:
    """Check that no folder loads the synthetic examples."""
    assert config == load_inputs(DEFAULT_CONFIG_FOLDER)


def test_load_inputs_reads_external_folder(tmp_path: Path, config: ConfigSet) -> None:
    """Check that an external folder's household and market files are loaded."""
    shutil.copy(EARLIER_EXAMPLE, tmp_path / "household.yaml")
    market = (DEFAULT_CONFIG_FOLDER / "example_market.yaml").read_text(encoding="utf-8")
    (tmp_path / "market.yaml").write_text(
        market.replace("ltv_report_threshold: 0.8501", "ltv_report_threshold: 0.75"),
        encoding="utf-8",
    )

    loaded = load_inputs(tmp_path)

    assert loaded.household == config.household
    assert loaded.market.ltv_report_threshold == 0.75


def test_load_inputs_rejects_missing_folder(tmp_path: Path) -> None:
    """Check that a missing folder raises a clear error."""
    with pytest.raises(ConfigError, match="config folder not found"):
        load_inputs(tmp_path / "missing")


def test_load_inputs_rejects_an_earlier_config(tmp_path: Path) -> None:
    """Check that an earlier config names the conversion command."""
    import yaml

    from household_planner.config import load_market_priors
    from household_planner.config_io import market_priors_to_mapping
    from household_planner.config_migration import CONVERT_COMMAND
    from tests.test_config_migration import _earlier

    (tmp_path / "household.yaml").write_text(yaml.safe_dump(_earlier()), encoding="utf-8")
    market = market_priors_to_mapping(
        load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
    )
    del market["usd_to_gbp"]
    (tmp_path / "market.yaml").write_text(yaml.safe_dump(market), encoding="utf-8")

    with pytest.raises(ConfigError, match=CONVERT_COMMAND):
        load_inputs(tmp_path)


def test_results_equal_engine(config: ConfigSet) -> None:
    """Check that chosen scenarios run in order and match `run_simulation`."""
    scenarios = resolve_scenarios(config.household)
    chosen = (scenarios[2], scenarios[0])

    runs = list(run_scenarios(config, [s.name for s in chosen], n_paths=20, seed=7))

    assert [run.name for run in runs] == [s.name for s in chosen]
    for run, scenario in zip(runs, chosen, strict=True):
        expected = run_simulation(
            scenario, config.market, n_paths=20, seed=7, monthly=True, per_path=True
        )
        assert run.result == expected
        assert run.result.per_path is not None
        assert len(run.result.per_path.total_wealth) == 20
        for output in run.outputs:
            if output.key.startswith("home_price_"):
                continue
            assert output.value == _reported_value(run.result, output.key)


def test_results_arrive_one_at_a_time(config: ConfigSet, monkeypatch: pytest.MonkeyPatch) -> None:
    """Check that each scenario runs only when its result is requested."""
    calls: list[str] = []

    def counting_run(scenario: ResolvedScenario, *args: Any, **kwargs: Any) -> SimulationResult:
        calls.append(scenario.name)
        return run_simulation(scenario, *args, **kwargs)

    monkeypatch.setattr(adapter, "run_simulation", counting_run)
    runs = run_scenarios(config, n_paths=5)
    assert calls == []

    first: ScenarioResult = next(runs)

    assert calls == [first.name] == _names(config)[:1]
    assert [run.name for run in runs] == _names(config)[1:]


def test_run_defaults() -> None:
    """Check that the app defaults to 10,000 futures and otherwise matches the engine."""
    defaults = inspect.signature(run_simulation).parameters
    assert adapter.DEFAULT_PATHS == 10_000
    assert defaults["n_paths"].default == 50_000
    assert adapter.DEFAULT_SEED == defaults["seed"].default
    assert defaults["months"].default is None
    assert inspect.signature(run_scenarios).parameters["months"].default is None


def test_unknown_or_repeated_scenarios_are_rejected(config: ConfigSet) -> None:
    """Check that an unknown or repeated scenario name fails before any run."""
    with pytest.raises(ConfigError, match="Unknown scenario"):
        run_scenarios(config, ["Missing"])
    with pytest.raises(ConfigError, match="only once"):
        run_scenarios(config, _names(config)[:1] * 2)


def test_outputs_have_labels_and_bases(config: ConfigSet) -> None:
    """Check that every output has a generic label and a basis."""
    outputs = _run_first(config)

    household = {key: output for key, output in outputs.items() if key in OUTPUT_BASIS}
    assert set(household) == set(OUTPUT_BASIS)
    assert set(outputs) > set(OUTPUT_BASIS)
    for key, output in household.items():
        assert output.label and key not in output.label
        assert output.basis in BASIS_HEADINGS
        assert output.basis.value == OUTPUT_BASIS[key].value
    for key, output in outputs.items():
        if key in OUTPUT_BASIS:
            continue
        assert output.label and key not in output.label
        if key.startswith("home_price_"):
            assert output.basis is Basis.NOMINAL
        elif key in UNPAID_FIELDS and key.endswith("_pct"):
            assert output.basis is Basis.PERCENTAGE
        else:
            assert output.basis is Basis.TODAYS_MONEY
    assert "future pounds" in BASIS_HEADINGS[Basis.NOMINAL]


def test_ltv_label_uses_report_threshold(config: ConfigSet) -> None:
    """Check that the LTV label shows the configured threshold."""
    market = replace(config.market, ltv_report_threshold=0.75)

    outputs = _run_first(replace(config, market=market))

    assert (
        outputs["ltv_within_threshold_pct"].label
        == "Chance loan-to-value is at or below 75.00% at the current home's first remortgage"
    )


def test_house_budgets_use_check_months(config: ConfigSet) -> None:
    """Check that house budgets are labeled by their resolved check months."""
    household = config.household
    events = tuple(
        replace(
            event, timing=Timing(114, None), config=replace(event.config, earlier_checks=(78, 90))
        )
        if event.type == "new_home"
        else event
        for event in household.shared_events
    )

    outputs = _run_first(replace(config, household=replace(household, shared_events=events)))

    assert [outputs[key].check_month for key in BUDGETS] == [78, 90, 114]
    assert outputs["home_budget_1"].label == "Next-home budget in Jul 2036"


def test_missing_housing_outputs_are_empty(config: ConfigSet) -> None:
    """Check that a scenario without New home has empty budget outputs."""
    household = config.household
    scenario = replace(household.scenarios[0], remove_events=("home",))

    outputs = _run_first(replace(config, household=replace(household, scenarios=(scenario,))))

    budgets = ("home_budget_1", "home_budget_2", "home_budget_3")
    for key in budgets:
        assert outputs[key].value is None, key
    assert outputs["remortgage_payment_p50"].value is not None
    assert outputs["home_budget_1"].label == "Next-home budget (check 1)"
    assert outputs["home_budget_1"].check_month is None


def test_runs_use_the_configured_period(config: ConfigSet) -> None:
    """Check that a run covers the configured period and marks later housing outputs."""
    household = replace(config.household, start_month=CURRENT_MONTH, simulation_months=12)
    now = CalendarMonth(2031, 3)
    (run,) = run_scenarios(
        replace(config, household=household), _names(config)[:1], n_paths=5, current_month=now
    )
    assert run.period == SimulationPeriod(now, 12)
    late = {output.key for output in run.outputs if output.after_end}
    assert late and late <= set(HOUSING)
