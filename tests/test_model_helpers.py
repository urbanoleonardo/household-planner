"""Tests for the helpers shared by the economic model modules, on synthetic data."""

import ast
from datetime import date
from pathlib import Path
from types import ModuleType, SimpleNamespace

import numpy as np
import pytest

from household_planner import (
    correlations,
    house_prices_model,
    inflation_model,
    interest_rates_model,
    investment_model,
)
from household_planner.calendar import CalendarMonth
from household_planner.config_io import REPOSITORY_ROOT
from household_planner.fits import read_fit
from household_planner.model_helpers import (
    ACCEPTED_LIMIT,
    Backtest,
    RateNoise,
    Scores,
    accept_limit,
    accepted_draws,
    add_score,
    ar1_parameters,
    average_scores,
    calibration_checks,
    check_result,
    data_source,
    draw_means,
    evidence_level,
    fit_parser,
    format_range,
    history_checks,
    info_result,
    inside_interval,
    inverse_gamma,
    median_check,
    parse_fit_args,
    print_backtests,
    range_percentiles,
    save_and_report,
    saved_fit,
)

COMMANDS = (
    (inflation_model, "fit_inflation", []),
    (house_prices_model, "fit_house_prices", []),
    (interest_rates_model, "fit_interest_rates", []),
    (investment_model, "fit_investments", ["data"]),
    (correlations, "fit_driver_correlations", ["data"]),
)


def _source() -> SimpleNamespace:
    return SimpleNamespace(source="Synthetic", release_date=date(2100, 1, 1), version="v1")


def test_accepted_draws_keeps_only_accepted_sets() -> None:
    """Check that rejected coefficient sets are redrawn and the result is trimmed."""
    batches = iter(
        [
            (np.array([[0.0, 0.5], [1.0, 2.0]]), np.array([0.1, 0.2])),
            (np.array([[2.0, 0.25], [3.0, 0.75]]), np.array([0.3, 0.4])),
        ]
    )
    parameters = accepted_draws(lambda: next(batches), lambda coef: coef[:, 1] < 1.0, 2, "none")

    np.testing.assert_array_equal(parameters, [[0.0, 2.0], [0.5, 0.25], [0.1, 0.3]])
    draws = ar1_parameters(0.02, parameters)
    np.testing.assert_allclose(draws["mean"], [0.02, 0.02 + 2.0 / 0.75])
    np.testing.assert_array_equal(draws["shock_scale"], [0.1, 0.3])


def test_accepted_draws_refuses_a_fully_rejected_batch() -> None:
    """Check that a batch with no accepted set raises the given error."""
    batch = (np.zeros((2, 2)), np.ones(2))
    with pytest.raises(ValueError, match="nothing fits"):
        accepted_draws(lambda: batch, lambda coef: np.zeros(2, dtype=bool), 2, "nothing fits")


def test_inverse_gamma_and_rate_noise() -> None:
    """Check the inverse-gamma update and that gamma draws are repeatable."""
    assert inverse_gamma(0.5, 4.0, 2.0, 6) == (6.0, 2.0)
    first = RateNoise(1, "test").gamma(3.0, 1.0, 500)
    np.testing.assert_array_equal(first, RateNoise(1, "test").gamma(3.0, 1.0, 500))
    assert first.mean() == pytest.approx(3.0, rel=0.15)


def test_validation_results_and_evidence() -> None:
    """Check the result builders and how they set the evidence level."""
    passed = check_result("A", True, "Fine.", 1.0)
    failed = check_result("B", False, "Off.", 2.0, 1.0)
    limited = accept_limit(failed, "Known.")

    assert (passed.status, failed.status, limited.status) == ("pass", "fail", "warn")
    assert limited.detail == f"Off. {ACCEPTED_LIMIT} Known."
    assert info_result("C", "Seen.", 3.0).detail == "Seen. For information only."
    assert evidence_level(10, [passed]) == "limited"
    assert evidence_level(20, [passed]) == "moderate"
    assert evidence_level(30, [passed]) == "strong"
    assert evidence_level(30, [failed]) == "moderate"
    assert evidence_level(30, [limited]) == "moderate"
    assert evidence_level(30, [passed], capped=True) == "moderate"
    assert evidence_level(360, [passed], per_year=12) == "strong"


def test_history_and_range_checks() -> None:
    """Check the simulated-history and range helpers."""
    simulated = {"Spread": np.linspace(0.0, 1.0, 101)}
    inside = history_checks({"Spread": np.array([0.5])}, simulated)
    outside = history_checks({"Spread": np.array([2.0])}, simulated)

    assert inside[0].status == "pass" and outside[0].status == "fail"
    assert range_percentiles(np.arange(11.0)) == (1.0, 5.0, 9.0)
    assert format_range((0.01, 0.02, 0.03)) == "1.00% / 2.00% / 3.00%"
    assert median_check(5, 0.01, "Close.").status == "pass"
    assert median_check(5, 0.02, "Far.").status == "fail"


def test_backtest_scores_and_checks() -> None:
    """Check score averaging, interval membership, and the calibration checks."""
    scores: Scores = {}
    add_score(scores, "model", 1, 1.0)
    add_score(scores, "model", 1, 3.0)
    add_score(scores, "model", 5, 4.0)
    sample = np.arange(101.0)
    positions = tuple(np.linspace(0.0, 0.99, 20))
    checks = calibration_checks(Backtest({}, {0.5: 10, 0.8: 16}, 20, positions, (2, 3)))

    assert average_scores(scores) == {"model": 3.0}
    assert inside_interval(sample, 50.0, 0.5) and not inside_interval(sample, 90.0, 0.5)
    assert [check.status for check in checks] == ["pass", "pass", "pass", "warn"]
    assert checks[-1].name == "10-year coverage"


def test_saved_fit_and_command_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Check that a fit is saved under its driver and reported."""
    source = data_source(_source(), ("2000-01", "2001-01"))
    draws = {"mean": np.array([0.01, 0.03]), "matrix": np.ones((2, 2))}
    fit = saved_fit(
        "driver",
        "model",
        (source,),
        draws,
        [check_result("A", True, "Fine.", 1.0)],
        {},
        1,
        "limited",
    )

    print_backtests({"model": Backtest({"model": 0.01}, {0.5: 1}, 1)}, coverage=True)
    save_and_report(fit, tmp_path, (fit.driver, draw_means(fit, scalars_only=True)))

    assert source.start == CalendarMonth(2000, 1) and source.observations == 2
    assert read_fit(tmp_path / "driver.json") == fit
    assert draw_means(fit) == {"mean": 0.02, "matrix": 1.0}
    assert capsys.readouterr().out.splitlines() == [
        "model {'model': 1.0} {0.5: 1}",
        "driver {'mean': 0.02}",
        "  pass: A. Fine.",
    ]


def test_parse_fit_args_accepts_an_outside_folder(tmp_path: Path) -> None:
    """Check that a folder outside the repository passes."""
    args = parse_fit_args(fit_parser("Fit."), [str(tmp_path)])
    assert args.output == tmp_path


@pytest.mark.parametrize(("module", "fitter", "extra"), COMMANDS)
def test_commands_refuse_the_repository_before_fitting(
    module: ModuleType,
    fitter: str,
    extra: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Check that every fitting command stops before fitting into the repository."""

    def fail(*args: object, **kwargs: object) -> None:
        raise AssertionError("fitting started")

    monkeypatch.setattr(module, fitter, fail)
    with pytest.raises(SystemExit):
        module.main([str(REPOSITORY_ROOT / "fits"), *extra])
    assert "must be outside the repository" in capsys.readouterr().err


@pytest.mark.parametrize("module", [module for module, _, _ in COMMANDS])
def test_models_import_no_private_inflation_helpers(module: ModuleType) -> None:
    """Check that model modules take shared helpers from `model_helpers`."""
    tree = ast.parse(Path(str(module.__file__)).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "household_planner.inflation_model":
            assert not [alias.name for alias in node.names if alias.name.startswith("_")]
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id in ("inflation", "inflation_model")
        ):
            assert not node.attr.startswith("_")
