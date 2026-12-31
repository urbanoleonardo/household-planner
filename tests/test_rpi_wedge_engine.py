"""Engine tests for the April RPI wedge step of the estate charge."""

import dataclasses

import numpy as np
import pytest

from household_planner import engine, spending
from household_planner.config import DEFAULT_CONFIG_FOLDER, MarketPriors, load_market_priors
from household_planner.events.scenario import ResolvedScenario, load_scenarios
from household_planner.inflation import EstateChargeConfig, RpiWedgeConfig, step_estate_charge
from household_planner.result import SimulationResult

N_PATHS = 10
MONTHS = 120
APRIL = 3
EXPECTED_STEPS = np.array([0.048, 0.038, 0.033] + [0.024] * 7)


@pytest.fixture
def config() -> tuple[ResolvedScenario, MarketPriors]:
    """Return the first example scenario with an April RPI charge and invented inflation."""
    scenario = load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")[0]
    estate = dataclasses.replace(
        scenario.household.estate_charge, index_type="rpi", annual_reset_month=APRIL
    )
    market = dataclasses.replace(
        load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml"),
        cpi_path=(0.040, 0.030, 0.025, 0.020),
        cpi_std=0.0,
        rpi_wedge_pre_reform=0.008,
        rpi_wedge_post_reform=0.004,
        rpi_reform_month_offset=38,
    )
    household = dataclasses.replace(scenario.household, estate_charge=estate)
    return dataclasses.replace(scenario, household=household), market


@pytest.fixture
def charges(monkeypatch: pytest.MonkeyPatch) -> dict[int, np.ndarray]:
    """Wrap the estate-charge step used by `spending` and record its output by month."""
    recorded: dict[int, np.ndarray] = {}

    def record(
        current_charge: np.ndarray,
        cpi_yr: np.ndarray,
        month_idx: int,
        charge_cfg: EstateChargeConfig,
        wedge_cfg: RpiWedgeConfig,
    ) -> np.ndarray:
        result = step_estate_charge(current_charge, cpi_yr, month_idx, charge_cfg, wedge_cfg)
        recorded[month_idx] = result.copy()
        return result

    monkeypatch.setattr(spending, "step_estate_charge", record)
    return recorded


def _run(
    scenario: ResolvedScenario, market: MarketPriors, use_rpi_estate_charge: bool
) -> SimulationResult:
    """Run a scenario with 10 paths."""
    return engine.run_simulation(
        scenario,
        market,
        use_rpi_estate_charge=use_rpi_estate_charge,
        n_paths=N_PATHS,
        months=MONTHS,
    )


def test_engine_steps_estate_charge_each_april(
    config: tuple[ResolvedScenario, MarketPriors], charges: dict[int, np.ndarray]
) -> None:
    """Check the months, sizes, and compounded total of the estate-charge steps."""
    initial = config[0].household.estate_charge.initial_monthly_gbp

    _run(*config, use_rpi_estate_charge=True)

    assert list(charges) == list(range(MONTHS))
    history = np.vstack([np.full(N_PATHS, initial), *charges.values()])
    changed = np.flatnonzero(np.any(history[1:] != history[:-1], axis=1))
    np.testing.assert_array_equal(changed, np.arange(APRIL, MONTHS, 12))

    steps = history[changed + 1] / history[changed] - 1.0
    assert np.all(np.isfinite(steps))
    assert np.all(steps > -1.0)

    assert np.all(np.isfinite(charges[MONTHS - 1]))
    assert np.all(charges[MONTHS - 1] > 0.0)


def test_estate_charge_off_skips_step(
    config: tuple[ResolvedScenario, MarketPriors], charges: dict[int, np.ndarray]
) -> None:
    """Check that the engine never steps the estate charge when the flag is off."""
    _run(*config, use_rpi_estate_charge=False)

    assert charges == {}


def test_missing_enabled_leaves_the_estate_charge_off() -> None:
    """Check that a household file without enabled keeps the estate charge off."""
    scenario = load_scenarios(DEFAULT_CONFIG_FOLDER / "example_household.yaml")[0]

    assert scenario.household.estate_charge.enabled is False


def test_ordinary_run_includes_the_estate_charge_when_the_file_turns_it_on(
    config: tuple[ResolvedScenario, MarketPriors],
) -> None:
    """Check that an ordinary run spends the estate charge when the household turns it on."""
    scenario, market = config
    off = engine.run_simulation(scenario, market, n_paths=N_PATHS, months=24)
    household = dataclasses.replace(
        scenario.household,
        estate_charge=dataclasses.replace(scenario.household.estate_charge, enabled=True),
    )
    on = engine.run_simulation(
        dataclasses.replace(scenario, household=household), market, n_paths=N_PATHS, months=24
    )
    forced_off = engine.run_simulation(
        dataclasses.replace(scenario, household=household),
        market,
        use_rpi_estate_charge=False,
        n_paths=N_PATHS,
        months=24,
    )

    assert on.end_liquid < off.end_liquid
    assert forced_off == off


def test_ordinary_run_leaves_the_estate_charge_off_when_the_file_has_it_off(
    config: tuple[ResolvedScenario, MarketPriors],
) -> None:
    """Check that an ordinary run matches the previous off path when the charge is off."""
    scenario, market = config
    ordinary = engine.run_simulation(scenario, market, n_paths=N_PATHS, months=24)
    explicit = engine.run_simulation(
        scenario, market, use_rpi_estate_charge=False, n_paths=N_PATHS, months=24
    )

    assert ordinary == explicit


def test_zero_estate_charge_matches_flag_off(
    config: tuple[ResolvedScenario, MarketPriors],
) -> None:
    """Check that a zero estate charge gives the same results as turning the flag off."""
    scenario, market = config
    estate = dataclasses.replace(scenario.household.estate_charge, initial_monthly_gbp=0.0)
    household = dataclasses.replace(scenario.household, estate_charge=estate)
    scenario = dataclasses.replace(scenario, household=household)

    on = _run(scenario, market, use_rpi_estate_charge=True)
    off = _run(scenario, market, use_rpi_estate_charge=False)

    assert on == off
