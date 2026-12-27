"""Engine tests for the April RPI wedge step of the estate charge."""

import dataclasses

import numpy as np
import pytest

from household_planner import engine, spending
from household_planner.config import ConfigSet, HouseholdConfig, load_config_set
from household_planner.inflation import EstateChargeConfig, RpiWedgeConfig, step_estate_charge
from household_planner.result import SimulationResult

N_PATHS = 10
MONTHS = 120
APRIL = 3
EXPECTED_STEPS = np.array([0.048, 0.038, 0.033] + [0.024] * 7)


@pytest.fixture
def config() -> ConfigSet:
    """Return the example household with an April RPI charge and invented inflation inputs."""
    example = load_config_set()
    estate = dataclasses.replace(
        example.household.estate_charge, index_type="rpi", annual_reset_month=APRIL
    )
    market = dataclasses.replace(
        example.market,
        cpi_path=(0.040, 0.030, 0.025, 0.020),
        cpi_std=0.0,
        rpi_wedge_pre_reform=0.008,
        rpi_wedge_post_reform=0.004,
        rpi_reform_month_offset=38,
    )
    return ConfigSet(dataclasses.replace(example.household, estate_charge=estate), market)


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
    config: ConfigSet, household: HouseholdConfig, use_rpi_estate_charge: bool
) -> SimulationResult:
    """Run the first example scenario with 10 paths."""
    return engine.run_10y_sim(
        household,
        household.scenarios[0],
        config.market,
        use_rpi_estate_charge=use_rpi_estate_charge,
        n_paths=N_PATHS,
        months=MONTHS,
    )


def test_engine_steps_estate_charge_each_april(
    config: ConfigSet, charges: dict[int, np.ndarray]
) -> None:
    """Check the months, sizes, and compounded total of the estate-charge steps."""
    initial = config.household.estate_charge.initial_monthly_gbp

    _run(config, config.household, use_rpi_estate_charge=True)

    assert list(charges) == list(range(MONTHS))
    history = np.vstack([np.full(N_PATHS, initial), *charges.values()])
    changed = np.flatnonzero(np.any(history[1:] != history[:-1], axis=1))
    np.testing.assert_array_equal(changed, np.arange(APRIL, MONTHS, 12))

    steps = history[changed + 1] / history[changed] - 1.0
    np.testing.assert_allclose(steps, np.repeat(EXPECTED_STEPS[:, None], N_PATHS, axis=1))

    final = initial * np.prod(1.0 + EXPECTED_STEPS)
    np.testing.assert_allclose(charges[MONTHS - 1], np.full(N_PATHS, final))


def test_estate_charge_off_skips_step(config: ConfigSet, charges: dict[int, np.ndarray]) -> None:
    """Check that the engine never steps the estate charge when the flag is off."""
    _run(config, config.household, use_rpi_estate_charge=False)

    assert charges == {}


def test_zero_estate_charge_matches_flag_off(config: ConfigSet) -> None:
    """Check that a zero estate charge gives the same results as turning the flag off."""
    estate = dataclasses.replace(config.household.estate_charge, initial_monthly_gbp=0.0)
    household = dataclasses.replace(config.household, estate_charge=estate)

    on = _run(config, household, use_rpi_estate_charge=True)
    off = _run(config, household, use_rpi_estate_charge=False)

    assert on == off
