# Module map

This map defines the repository's modules and folders. Each entry is created by its owning
workstream. Owners are listed in order: the first workstream introduces the entry, and later
ones take it over.

## Separation of concerns

- **General simulation core:** `engine.py`, `tax_and_mortgage.py`, `inflation.py`, and
  `calibration_pymc.py` hold the simulation and calibration logic. The core reads household
  values from config, calls country rules through the `Jurisdiction` protocol, and applies the
  scenario's life events.
- **Jurisdiction rules:** `jurisdictions/` holds country-specific tax, pension, and property-tax
  rules.
- **Life-event primitives:** `events/` holds reusable kinds of life event. A new kind of event
  can be added without changing the core loop.
- **Household-specific inputs:** YAML files hold a household's starting income, spending, assets,
  and debts, and its scenarios. `config.py` loads them.

A scenario is a series of configured life events defined in YAML. It starts from a household's
state, and each event has a type, a timing, and its own config.

## Data and privacy

`configs/` holds only synthetic examples. Personal data is loaded from an external path outside
the repository. See the [README](../README.md#private-data) for how to point the tool at it.

## Two stages

Stage 1 (`calibration_pymc.py`) writes saved draws. Stage 2 (`engine.py`) only reads them.

## General simulation core

### `src/household_planner/engine.py`

Stage 2 Monte Carlo. It depends on `config.py`, `jurisdictions/`, `tax_and_mortgage.py`, and
`inflation.py`, and never imports PyMC.

- **Owner:** B3 Engine and baseline, then C1 Split the engine, C12 Life-event primitives, and
  C8 Shared random paths and richer outputs.
- **Inputs:** config objects for a scenario, a `Jurisdiction`, a path count, a horizon, and a
  seed. Optionally, saved Stage 1 draws.
- **Outputs:** wealth percentiles, liquid and pension balances, mortgage outcomes, cash-stress
  measures, and house budgets.

### `src/household_planner/tax_and_mortgage.py`

Mortgage payment, LTV spreads, and house budget.

- **Owner:** B2 Domain modules, then C4 Mortgage and housing.
- **Inputs:** loan principal, rate, and remaining term; LTV; maximum loan, available deposit,
  fees, and a `Jurisdiction`.
- **Outputs:** monthly mortgage payment, rate spread for an LTV, and maximum house price.

### `src/household_planner/inflation.py`

Estate-charge escalation.

- **Owner:** B2 Domain modules, then C3 Childcare and spending.
- **Inputs:** current charge, inflation rate, month index, and escalation settings.
- **Outputs:** the charge for that month.

### `src/household_planner/calibration_pymc.py`

Stage 1 calibration. It produces saved draws for the engine and needs the `calibration` extra.

- **Owner:** B5 Calibration import, then C5 Calibration.
- **Inputs:** observed market and macro series, sampling settings, and a seed.
- **Outputs:** saved posterior draws for Stage 2.

## Jurisdiction rules

### `src/household_planner/jurisdictions/`

Tax, pension, and property-tax rules behind the `Jurisdiction` protocol.

- **Owner:** B2 Domain modules, then C2 Tax and pension.
- **Inputs:** gross pay, pension contributions, and property price.
- **Outputs:** net pay, pension contributions, property transaction tax, and pension limits.

## Life-event primitives

### `src/household_planner/events/`

Reserved for reusable life-event primitives, each with its own config. The same primitive can
appear in several scenarios, or more than once in one scenario, with different configs.

- **Owner:** C12 Life-event primitives.
- **Inputs:** an event's timing and config, and the household's current state.
- **Outputs:** the event's effects on the household's income, spending, assets, and debts.

C12 introduces the primitives. Afterwards, each primitive file has its own owner:

| File | Later owner |
| --- | --- |
| `events/job.py` | C2 Tax and pension |
| `events/child.py` | C3 Childcare and spending |
| `events/spending_goal.py` | C3 Childcare and spending |
| `events/housing.py` | C4 Mortgage and housing |

## Household-specific inputs

### `src/household_planner/config.py`

Frozen dataclasses and YAML loading from an example or external path. It has no simulation logic
and no personal defaults.

- **Owner:** B1 Config, then C1 Split the engine and C12 Life-event primitives.
- **Inputs:** a path to a YAML file in `configs/` or outside the repository.
- **Outputs:** frozen config objects for the engine.

### `configs/`

Synthetic example household inputs, scenarios made of life events, and market assumptions.

- **Owner:** B1 Config, then C1 Split the engine and C12 Life-event primitives.
- **Inputs:** invented example values.
- **Outputs:** YAML files read by `config.py`.

## Evaluation and reference data

### `src/household_planner/evaluation/`

Checks simulation realism against evidence and writes the scorecard. It changes no simulation
outputs.

- **Owner:** C11 Evaluation (C11.1 to C11.7).
- **Inputs:** engine results, public reference data from `data/`, and approved thresholds. Live
  tracking reads household actuals from the external private folder.
- **Outputs:** a scorecard with each check's value, threshold, status, and data version.

### `data/`

Versioned public reference data.

- **Owner:** C11.1 Evaluation plan and data.
- **Inputs:** public datasets whose licences allow committing them.
- **Outputs:** reference series with source, retrieval date, and version.

## Reserved folders

### `app/`

The user interface for defining, running, and comparing scenarios on desktop and mobile. The app
uses only the engine's public interface and holds no simulation logic.

- **Owner:** C7 First app, then C10 Richer results and private access.
- **Inputs:** user edits and scenarios from `configs/` or an external path.
- **Outputs:** simulation results and comparisons, and saved inputs outside the repository.

### `docs/modeling/`

Reserved for modeling notes and the list of approved assumptions. Each workstream that adds or
changes an assumption keeps its note here.
