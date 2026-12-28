# Module map

This map defines the repository's modules and folders. Each entry is created by its owning
workstream. Owners are listed in order: the first workstream introduces the entry, and later
ones take it over.

## Separation of concerns

- **General simulation core:** `engine.py` runs the monthly loop. `draws.py`, `macro.py`,
  `investments.py`, `rates.py`, `spending.py`, `ledger.py`, `settlement.py`, and `result.py` hold
  the shared simulation parts, and `tax_and_mortgage.py`, `inflation.py`, and
  `calibration_pymc.py` hold supporting logic. The core reads household values from config,
  calls country rules through the `Jurisdiction` protocol, and applies the scenario's life
  events.
- **Jurisdiction rules:** `jurisdictions/` holds country-specific tax, pension, and property-tax
  rules.
- **Life-event primitives:** `events/` holds reusable kinds of life event. A new kind of event
  can be added without changing the core loop.
- **Household-specific inputs:** YAML files hold a household's members, spending, assets, and
  debts, and its scenarios. `config.py` loads them.

A scenario is a series of configured life events defined in YAML. It starts from a household's
state, and each event has a type, a timing, and its own config.

## Data and privacy

`configs/` holds only synthetic examples. Personal data is loaded from an external path outside
the repository. See the [README](../README.md#private-data) for how to point the tool at it.

## Two stages

Stage 1 (`calibration_pymc.py`) writes saved draws. Stage 2 (`engine.py`) only reads them.

## General simulation core

### `src/household_planner/engine.py`

Stage 2 Monte Carlo. `run_simulation` checks its inputs and runs the core loop: each month it draws
inflation, calls the event timeline at each phase, records baseline spending, amortizes the
mortgage, and settles the ledger. It never imports PyMC.

- **Owner:** B3 Engine and baseline, then C1 General engine core, C12 Life-event primitives, and
  C8 Shared random paths and richer outputs.
- **Inputs:** a `ResolvedScenario`, market assumptions, an optional `Jurisdiction` override, a
  path count, a horizon, and a seed. Optionally, saved fits by economic driver in `fits`.
- **Outputs:** a `SimulationResult`.

### `src/household_planner/draws.py`

The single source of random draws for a run. Each draw is requested with a source name, such as
`job.bonus`.

- **Owner:** C1 General engine core.
- **Inputs:** a seed, a path count, and named draw requests.
- **Outputs:** one random value per path.

### `src/household_planner/macro.py`

CPI inflation, cumulative CPI, the cash ISA rate, and ISA and pension returns. With saved
inflation fits, `InflationProcess` runs the yearly CPI and RPI processes described in
`docs/modeling/inflation.md`. With saved investment fits, ISA and pension returns come from
`investments.py`. Later fitted processes join `FITTED_PROCESSES`. `Macro.inflation` also
advances the fitted interest rates.

- **Owner:** C1 General engine core, then C9 Market and inflation dynamics and C5 Calibration.
- **Inputs:** market assumptions and the draw source. Optionally, saved fits and the simulation
  calendar.
- **Outputs:** monthly inflation and returns for each path, with monthly and trailing 12-month
  RPI when inflation fits are given, and `Macro.interest_rates` when interest rate fits are
  given.

### `src/household_planner/rates.py`

Yearly Bank Rate, mortgage rates, and savings rate from saved fits, as described in
`docs/modeling/interest-rates.md`. `InterestRatesProcess` is registered in
`macro.FITTED_PROCESSES` and reuses the formulas in `interest_rates_model.py`.

- **Owner:** C9 Market and inflation dynamics.
- **Inputs:** the four interest rate fits, the draw source, and each month's simulated CPI.
- **Outputs:** Bank Rate, the mortgage rate for a loan's LTV, and the savings rate for each path.

### `src/household_planner/investments.py`

Equity, bond, and USD/GBP returns from saved investment fits, as described in
`docs/modeling/investment.md`. It converts each holding to pounds unless hedged, subtracts its
fee, and combines holdings into the ISA's and each pension's mix. Without a chosen mix, the ISA
and RSUs follow 100% developed-market equity, and pensions follow 70% developed-market equity
and 30% bonds, all unhedged and without fees. `ShareAward` values RSUs from an equity index and
the exchange rate.

- **Owner:** C9 Market and inflation dynamics.
- **Inputs:** the saved investment fits, the draw source, and the household's investment mixes.
- **Outputs:** monthly index returns, gilt yield, and USD/GBP for each path, and the returns of
  the ISA and each pension.

### `src/household_planner/house_prices.py`

House price growth from saved fits. With a `house_prices.<area>.<property_type>` fit,
`HousePriceProcess` runs the yearly real growth described in `docs/modeling/house-prices.md`,
and the engine applies it to the home value every month.

- **Owner:** C9 Market and inflation dynamics.
- **Inputs:** saved house price fits, the draw source, the home's area and property type, and
  monthly inflation.
- **Outputs:** yearly real and monthly nominal house price growth for each path.

### `src/household_planner/spending.py`

Baseline spending: fixed bills, the estate charge, living costs, discretionary spending, and
one-off shocks.

- **Owner:** C1 General engine core, then C3 Childcare and spending.
- **Inputs:** spending and estate charge settings, inflation, and the draw source.
- **Outputs:** monthly spending amounts for each path.

### `src/household_planner/ledger.py`

Household balances and the monthly ledger. `HouseholdState` holds cash, accounts, each member's
pension, the mortgage, and the home value. `Ledger` records one month's flows, facts, and reports.

- **Owner:** C1 General engine core.
- **Inputs:** starting balances, declared accounts, and monthly flows.
- **Outputs:** current balances and the month's recorded flows.

### `src/household_planner/settlement.py`

Settles one month's ledger into the household's balances. With saved investment fits, each
pension grows with its own mix.

- **Owner:** C1 General engine core.
- **Inputs:** the household state, the month's ledger, emergency fund settings, and returns.
- **Outputs:** updated balances and the cash stress flag.

### `src/household_planner/result.py`

The typed result of a run. `OUTPUT_BASIS` labels each output as nominal, today's money, or a
percentage.

- **Owner:** C1 General engine core.
- **Inputs:** summary values from the engine.
- **Outputs:** a `SimulationResult` with wealth percentiles, liquid and pension balances,
  mortgage outcomes, cash stress, and house budgets.

### `src/household_planner/tax_and_mortgage.py`

Mortgage payment, the loan a payment repays, LTV spreads, and house budget. Payments and loans
handle a 0% rate.

- **Owner:** B2 Domain modules, then C4 Mortgage and housing.
- **Inputs:** loan principal, rate, and remaining term; LTV; maximum loan, available deposit,
  fees, and a `Jurisdiction`.
- **Outputs:** monthly mortgage payment, loan for a payment, rate spread for an LTV, and maximum
  house price.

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

### `src/household_planner/model_helpers.py`

Fitting, validation, and command-line helpers shared by the economic model modules and
`correlations.py`. Every fitting command uses it to refuse an output folder inside the
repository before fitting starts.

- **Inputs:** observed series, priors, simulated histories, backtest results, and command-line
  arguments.
- **Outputs:** parameter draws, validation results, and saved fits outside the repository.

## Jurisdiction rules

### `src/household_planner/jurisdictions/`

Tax, pension, and property-tax rules behind the `Jurisdiction` protocol. `load_jurisdiction`
creates the rules registered under a key, such as `uk`.

- **Owner:** B2 Domain modules, then C2 Tax and pension.
- **Inputs:** gross pay, pension contributions, and property price.
- **Outputs:** net pay, pension contributions, property transaction tax, and pension limits.

## Life-event primitives

### `src/household_planner/events/`

Reusable life-event primitives, each with its own config. The same primitive can appear in
several scenarios, or more than once in one scenario, with different configs.

- **Owner:** C12 Life-event primitives.
- **Inputs:** an event's timing and config, and the household's current state.
- **Outputs:** flows, facts, and reports on the monthly ledger.

| File | Purpose | Owner |
| --- | --- | --- |
| `events/__init__.py` | Registry of event types | C12 |
| `events/base.py` | Event envelope, phases, and the primitive protocol | C12 |
| `events/timing.py` | Resolution of event timing and milestones | C12 |
| `events/timeline.py` | Scenario validation and the monthly timeline | C12 |
| `events/scenario.py` | Loading and resolution of scenarios | C12 |
| `events/country.py` | Active jurisdiction | C12 |
| `events/job.py` | Pay, bonuses, RSUs, pensions, and the income cap | C12, then C2 Tax and pension |
| `events/child.py` | Parental leave, childcare, and child savings | C12, then C3 Childcare and spending |
| `events/spending_goal.py` | Monthly spending and savings goals | C12, then C3 Childcare and spending |
| `events/housing.py` | Home value, remortgaging, and the house budget | C12, then C4 Mortgage and housing |

## Household-specific inputs

### `src/household_planner/config.py`

Frozen dataclasses, YAML loading, and range checks for an example or external path. It has no
simulation logic and no personal defaults, and it receives the event config types from its
caller. Optional `isa_mix` and `pension_mix` lists of `Holding` set each account's investments.

- **Owner:** B1 Config, then C1 General engine core, C12 Life-event primitives, and C13 Calendar
  and config export.
- **Inputs:** a path to a YAML file or folder in `configs/` or outside the repository.
- **Outputs:** frozen config objects.

### `configs/`

Synthetic example household inputs, scenarios made of life events, and market assumptions.

- **Owner:** B1 Config, then C1 General engine core and C12 Life-event primitives.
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

### `app/models/`

The read-only Models area. It shows how each economic driver is modeled, with an Overview and a
reusable driver page. It never fits a model.

- **Owner:** UM.2 Models area and Inflation tab.
- **Inputs:** the saved fits in the `fits/` folder of the config folder, including fits the
  engine does not run yet, the public series in `data/`, and the engine's fitted processes.
- **Outputs:** driver pages and links from the inputs that follow each driver.

### `docs/modeling/`

Reserved for modeling notes and the list of approved assumptions. Each workstream that adds or
changes an assumption keeps its note here.
