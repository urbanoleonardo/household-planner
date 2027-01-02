# Module map

This map lists the modules and folders of Household Planner and what each one takes in and
produces. Add a module here when you add it to `src/household_planner/`.

## Separation of concerns

- **Simulation core:** `engine.py` runs the monthly loop with the market processes, spending,
  the ledger, and settlement. The core reads household values from config, calls country rules
  through the `Jurisdiction` protocol, and applies the scenario's life events.
- **Life events:** `events/` holds reusable kinds of life event. A new kind of event can be
  added without changing the core loop.
- **Country rules:** `jurisdictions/` holds country-specific tax, pension, and property-tax
  rules.
- **Economic models:** the `*_model.py` modules and `correlations.py` fit economic drivers to
  historical data and save the results.
- **Household inputs:** YAML files hold the starting setup and the scenarios. The starting
  setup holds the country, each person's current job, the current home and mortgage, named
  spending items, and savings pots. `config.py` loads them.

A scenario starts from that setup and adds configured life events. Each event has a type, a
timing, and its own config. New job, Child, New home, and Spending change describe changes.
Income caps belong to the Child event. Childcare support depends on each adult's adjusted net
income and on the income limit in the country rules.

| Part | Owner |
| --- | --- |
| Starting setup, including country, current jobs, the current home and mortgage, spending items, and savings pots | `config.py` loads it. `events/job.py` applies each current job. `events/housing.py` remortgages the current home. `spending.py` applies spending items and savings pots. |
| New job | `events/job.py` |
| Child and its income caps | `events/child.py` |
| New home purchase and budget | `events/housing.py` |
| Spending change | `events/spending_change.py` |

`configs/` holds only synthetic examples. Personal data is loaded from a folder outside the
repository. See [Private data](../README.md#private-data).

## Fitting and simulation

Fitting economic models and simulating households are separate stages.

1. **Fitting.** `inflation_model.py`, `house_prices_model.py`, `interest_rates_model.py`,
   `investment_model.py`, and `correlations.py` fit economic drivers with closed-form Bayesian
   updates. Each update combines a prior with the observed history and produces draws of the
   model's parameters. Each module then validates the fit against history and out-of-sample
   backtests and saves one JSON file per driver through `fits.py`. `model_helpers.py` holds the
   code they share. `calibration_pymc.py` is optional and is used only for comparisons.
2. **Running every fit.** `fit_all.py` runs these fitting commands for one config folder outside
   the repository. It downloads the investment data into the folder's `investment-data/`
   directory and saves every fit in its `fits/` directory.
3. **Simulation.** `run_simulation` in `engine.py` requires a complete saved-fit set in `fits`
   for every process in `macro.FITTED_PROCESSES`. Each simulated path takes one set of
   parameter draws from each fit, and drivers that carry over from one period to the next start
   from their latest observed value. A missing, incomplete, or invalid set stops the run with an
   error. Fixed uncertainty values do not drive the run.

| Driver group | Fitted by | Saved fits | Run in the engine by |
| --- | --- | --- | --- |
| Inflation | `inflation_model.py` | `cpi`, `rpi_gap_pre_reform`, `rpi_gap_post_reform` | `InflationProcess` in `macro.py` |
| House prices | `house_prices_model.py` | `house_prices.<area>.<property_type>` | `HousePriceProcess` in `house_prices.py` |
| Interest rates | `interest_rates_model.py` | `bank_rate`, `mortgage_spread`, `ltv_premium`, `savings_spread` | `InterestRatesProcess` in `rates.py` |
| Investments | `investment_model.py` | `equity_us_large_cap`, `equity_developed`, `equity_correlation`, `bond_returns`, `usd_gbp` | `InvestmentProcess` in `investments.py` |
| Correlations | `correlations.py` | `driver_correlations` | `CorrelationProcess` in `correlations.py` |

The [modeling notes](modeling/README.md) describe each model.

## Config and time

### `src/household_planner/__init__.py`

The package root of the simulator and the economic models.

### `src/household_planner/config.py`

Frozen dataclasses, YAML loading, and range checks for household and market inputs. It has no
simulation logic and no personal defaults, and it receives the event config types from its
caller. The household holds the starting setup: country, current jobs, the current home and
mortgage, spending items, and savings pots. Optional `GrowthSetting` values set how pay and
spending grow, and optional `isa_mix` and `pension_mix` lists of `Holding` set each account's
investments. A file without `simulation_months` simulates 60 months. A file can still set a
length from 1 to 600 months. The optional `pension_tax_rate` defaults to 0.15.
`MarketPriors` holds rule settings only. `RETIRED_MARKET_KEYS` lists keys from older market
files, such as the fixed uncertainty values, which loading ignores.

- **Inputs:** a path to a YAML file or folder in `configs/` or outside the repository.
- **Outputs:** frozen config objects, such as `EventHousehold`, `MarketPriors`, and `ConfigSet`.

### `src/household_planner/config_io.py`

Converts config objects back to plain mappings and writes them as YAML. `write_config_set`
refuses a folder inside the repository.

- **Inputs:** a `ConfigSet` and a folder outside the repository.
- **Outputs:** `household.yaml` and `market.yaml` in that folder.

### `src/household_planner/config_migration.py`

Converts household and market configs written in an earlier format to the current one with
`migrate_household` and `migrate_market`. It refuses inputs that the current format cannot
represent. The command `python -m household_planner.config_migration SOURCE DESTINATION`
converts a config folder and writes `household.yaml` and `market.yaml` into a new folder
outside the repository. The source folder is left unchanged.

- **Inputs:** the plain mappings of an earlier household file and market file, or a config
  folder and a new destination folder.
- **Outputs:** new plain mappings in the current format, or the converted files in the
  destination folder.

### `src/household_planner/calendar.py`

Maps simulation month offsets to calendar months. `Calendar` converts between the two, and
`SimulationPeriod` holds a run's start month and length.

- **Inputs:** a start month and a number of months.
- **Outputs:** calendar months for offsets and offsets for calendar months.

### `src/household_planner/household_sheet.py`

Reads a folder of exported household-sheet snapshot tables and merges a Mortgage payment
or Rent snapshot into a household file. It starts from a given household file, or from the
synthetic example when none is given. Today and Income must be present. A Rent snapshot
writes rent and does not need the loan fields. A Rent snapshot that also carries those loan
fields is an error. The sheet updates the fields it holds. Scenarios, shared events, and
fields the sheet leaves empty stay as they are. The one exception is a merge with no given
file, where a person with no Income row gets no job from the example. The command
`python -m household_planner.household_sheet SNAPSHOT DESTINATION` writes only outside the
repository.

- **Inputs:** a snapshot folder, a destination outside the repository, and an optional
  household file.
- **Outputs:** a household YAML file that the current loader can read.

### `src/household_planner/uk_averages.py`

Computes synthetic household figures from published UK averages and prints each figure
with its source, date, and calculation. The command
`python -m household_planner.uk_averages DATA_FOLDER` downloads published files into a
folder outside the repository and reads the stored UK House Price Index. See
[UK averages](uk-averages.md).

- **Inputs:** a download folder outside the repository, published source files, and
  `data/house_prices/uk_hpi.csv`.
- **Outputs:** the printed household figures. It does not write configs.

## Simulation core

### `src/household_planner/engine.py`

The vectorized Monte Carlo simulation. `run_simulation` checks its inputs and runs the core
loop. Each month it advances the market processes, calls the event timeline at each phase,
records baseline spending, amortizes the mortgage, and settles the ledger. It never imports
PyMC.

- **Inputs:** a `ResolvedScenario`, market assumptions, a complete saved-fit set in `fits`, an
  optional `Jurisdiction` override, a path count, a number of months, and a seed. Optional
  inputs are the estate charge switch `use_rpi_estate_charge`, and market drivers in
  `supplied_paths` that replace simulated ones.
- **Outputs:** a `SimulationResult`. The `monthly`, `per_path`, and `market_paths` arguments add
  the monthly metrics, each future's final results, and the market drivers to that result. The
  `trace` argument is a callback that receives each month's balances and flows for every future
  as a `MonthTrace` from `trace.py`.

### `src/household_planner/draws.py`

The single source of random draws for a run. `DrawSource` derives an independent stream from
the seed, a source name such as `job.bonus`, the household member if any, and the month.

- **Inputs:** a seed, a path count, and named draw requests.
- **Outputs:** one random value per path.

### `src/household_planner/macro.py`

CPI inflation, cumulative CPI, the cash ISA rate, and ISA and pension returns. A simulation
run builds every fitted process in `FITTED_PROCESSES` from a complete saved-fit set.
`InflationProcess` runs the yearly CPI and RPI processes described in the
[inflation note](modeling/inflation.md). `Macro.inflation` also advances the fitted interest
rates. A draw without its saved fits raises an error.

- **Inputs:** market assumptions, the draw source, the saved-fit set, and the simulation
  calendar.
- **Outputs:** monthly inflation and returns for each path, with monthly and trailing 12-month
  RPI, and the fitted processes that are running.

### `src/household_planner/rates.py`

Yearly Bank Rate, mortgage rates, and savings rate from saved fits, as described in the
[interest rates note](modeling/interest-rates.md). `InterestRatesProcess` reuses the formulas in
`interest_rates_model.py`.

- **Inputs:** the four interest rate fits, the draw source, and each month's simulated CPI.
- **Outputs:** Bank Rate, the mortgage rate for a loan's LTV, and the savings rate for each path.

### `src/household_planner/investments.py`

Equity, bond, and USD/GBP returns from saved investment fits, as described in the
[investment note](modeling/investment.md). It converts each holding to pounds unless hedged,
subtracts its fee, and combines holdings into the ISA's and each pension's mix. Without a chosen
mix, the ISA and RSUs follow 100% developed-market equity, and pensions follow 70%
developed-market equity and 30% bonds, all unhedged and without fees. `ShareAward` values RSUs
from an equity index and the exchange rate.

- **Inputs:** the saved investment fits, the draw source, and the household's investment mixes.
- **Outputs:** monthly index returns, gilt yield, and USD/GBP for each path, and the returns of
  the ISA and each pension.

### `src/household_planner/house_prices.py`

House price growth from saved fits. `HousePriceProcess` runs the yearly real growth described in
the [house prices note](modeling/house-prices.md), and the engine applies it to the home value
and to a house price index every month. `typical_house_price_index` gives a typical index for
the app.

- **Inputs:** saved house price fits, the draw source, the home's area and property type, and
  monthly inflation.
- **Outputs:** yearly real and monthly nominal house price growth for each path.

### `src/household_planner/growth.py`

Fixed and driver-linked growth of pay and spending, with optional personal variation, as
described in the [linked growth note](modeling/linked-growth.md).

- **Inputs:** a `GrowthSetting`, the month, the simulated inflation, and the draw source.
  `typical_carry_forward_factor` also takes the market assumptions, a start month, and the
  saved CPI fit.
- **Outputs:** growth factors and yearly raises for each path, and the typical CPI factor that
  carries today's money to a start month.

### `src/household_planner/spending.py`

Baseline spending: fixed bills, the estate charge, living costs, discretionary spending, rent,
named spending items, savings pots, and one-off shocks. Rent follows cumulative CPI. Without
its own growth setting, living costs vary around a level that follows cumulative CPI. A
Spending change can take over a named item from its start month.

- **Inputs:** spending and estate charge settings, rent, savings pots, inflation, and the draw
  source.
- **Outputs:** monthly spending amounts for each path, and each pot's saving.

### `src/household_planner/inflation.py`

Estate-charge escalation. `step_estate_charge` raises the charge once a year by RPI, CPI, or a
fixed rate. RPI here is CPI plus a configured wedge.

- **Inputs:** current charge, inflation rate, month index, and escalation settings.
- **Outputs:** the charge for that month.

### `src/household_planner/ledger.py`

Household balances and the monthly ledger. `HouseholdState` holds cash, accounts, each member's
pension, the mortgage, the home value, and the unpaid balance. `reported_pension` gives pensions
after the effective tax rate, while the stored balances stay before tax. `Ledger` records one month's flows, facts, and reports.

- **Inputs:** starting balances, declared accounts, and monthly flows.
- **Outputs:** current balances and the month's recorded flows.

### `src/household_planner/settlement.py`

Settles one month's ledger into the household's balances. Fixed transfers are skipped when a
path owes an unpaid balance or would end the month short. Surplus repays the unpaid balance,
then fills surplus savings, the emergency fund, and the ISA. When cash cannot cover the month,
savings pots are spent first, then the ISA, and the rest joins the unpaid balance. Each account and pension then grows. Each pension grows with its own
mix.

- **Inputs:** the household state, the month's ledger, emergency fund settings, and returns.
- **Outputs:** updated balances, the unpaid balance, and the cash stress flag.

## Life events

`src/household_planner/events/` holds reusable life-event primitives, each with its own config.
The same primitive can appear in several scenarios, or more than once in one scenario, with
different configs.

- **Inputs:** an event's timing and config, and the household's current state.
- **Outputs:** flows, facts, and reports on the monthly ledger.

| Module | Purpose |
| --- | --- |
| `src/household_planner/events/__init__.py` | `REGISTRY`, which maps event type names to primitives |
| `src/household_planner/events/base.py` | Event envelope, the order of `Phase`, and the primitive protocol |
| `src/household_planner/events/timing.py` | Resolution of event timing and milestones |
| `src/household_planner/events/timeline.py` | Scenario validation and the monthly `Timeline` |
| `src/household_planner/events/scenario.py` | Loading and resolution of scenarios and the simulation period |
| `src/household_planner/events/job.py` | Pay, bonuses, sign-on bonus, RSUs, and pensions for a current job or a New job, each member's yearly tax totals, and the base salaries and adjusted net income published for later events |
| `src/household_planner/events/child.py` | Parental leave, childcare and its income-tested support, income caps, and child savings |
| `src/household_planner/events/housing.py` | Current-home remortgaging, the New home purchase at a price that follows house prices, and its budget checks, with lending limits and funds net of the unpaid balance |
| `src/household_planner/events/spending_change.py` | Adding, changing, or stopping a named spending item |

## Country rules and mortgages

`src/household_planner/jurisdictions/` holds tax, pension, and property-tax rules behind the
`Jurisdiction` protocol.

- **Inputs:** gross pay, pension contributions, and property price.
- **Outputs:** net pay, the net value of extra pay at marginal rates, pension contributions, property transaction tax, and pension limits.

| Module | Purpose |
| --- | --- |
| `src/household_planner/jurisdictions/__init__.py` | `load_jurisdiction`, which creates the rules registered under a key such as `uk` |
| `src/household_planner/jurisdictions/base.py` | The `Jurisdiction` protocol |
| `src/household_planner/jurisdictions/uk.py` | UK income tax, National Insurance, stamp duty, pension rules, and the childcare income limit |

### `src/household_planner/tax_and_mortgage.py`

Mortgage payment, the cash charged in a month, the loan a payment repays, LTV spreads, and
house budget. The budget takes the loan, savings, and fees in the same month's money, and an optional loan-to-value limit.
Payments and loans handle a 0% rate. The cash charged in a month is capped at
the amount still owed, so a paid-off loan charges nothing. A payment smaller than that
month's interest adds the unpaid interest to the balance.

- **Inputs:** loan principal, rate, and remaining term; LTV; maximum loan, available deposit,
  fees, and a `Jurisdiction`.
- **Outputs:** monthly mortgage payment, cash charged this month, loan for a payment, rate
  spread for an LTV, and maximum house price.

## Results

### `src/household_planner/result.py`

The typed result of a run. `OUTPUT_BASIS` labels each summary output as nominal, today's money,
or a percentage.

- **Inputs:** summary values and optional detailed outputs from the engine.
- **Outputs:** a `SimulationResult` with percentiles of total wealth (accessible savings,
  pensions after tax, and home equity, minus the unpaid balance), liquid and pension balances, ending home equity, mortgage
  outcomes, cash stress, house budgets, and the share of futures that could not buy. `members` holds each adult's pension,
  savings share, and wealth. `savings` splits accessible savings into cash, the ISA, and other
  savings. `unpaid` summarizes the unpaid balance and the shares of futures that had one. `home_prices` holds the median New home price at each budget check. When the run asks for them, `monthly` holds monthly metrics, including each member's
  pension and home equity, `per_path` holds each future's final results, and `market_paths`
  holds the market drivers. The trace output is delivered during the run by `trace.py` and is not stored in the
  result.

### `src/household_planner/monthly.py`

`MonthlyRecorder` summarizes wealth, monthly flows, the home, and low cash for each month. It
also records each member's pension and home equity. Total wealth is accessible savings plus
pensions after tax plus home equity minus the unpaid balance, in today's money. The `unpaid` metric
holds that balance. It keeps percentiles and shares and no per-path
values.

- **Inputs:** the household state, cumulative CPI, and the ledger of each month.
- **Outputs:** monthly metrics by name.

### `src/household_planner/comparison.py`

Builds each future's final results and compares two runs future by future with
`compare_results`, with pensions after tax. It also summarizes each adult's pension and wealth, including an equal
share of home equity and of the unpaid balance, splits accessible savings into cash, the ISA,
and other savings, and summarizes the unpaid balance.

- **Inputs:** the final household state, or two results run with `per_path=True`.
- **Outputs:** `PerPathResults`, a `PairedDifference` for each wealth metric, including `ahead_pct`, the share
  of futures in which the scenario ends ahead; each adult's
  reporting figures, the savings breakdown, or the `UnpaidSummary`.

### `src/household_planner/market_paths.py`

Records the market drivers a run uses each month, and supplies given paths in place of
simulated ones. `DRIVERS` names each driver and its unit.

- **Inputs:** the market processes and the month's inflation, or supplied market paths.
- **Outputs:** each driver's values for every future, or their percentiles, by month.

### `src/household_planner/stress_cases.py`

Runs the four named stress cases beside the Monte Carlo wealth range. A market case replays
the accepted path through `supplied_paths`. Job loss pauses the highest-paid job held in month 0 for six months. Each case
returns ending typical total wealth in today's money.

- **Inputs:** a resolved scenario, market assumptions, a complete saved-fit set, the same
  path count and seed as the quoted range, and, for a market case, either supplied paths or a
  folder of market series outside the repository.
- **Outputs:** each case's name and ending typical total wealth.

### `src/household_planner/stress_download.py`

Downloads the market data for the stress cases and checks that each file can be read and
covers the months the cases need. Run it with `python -m household_planner.stress_download`.

- **Inputs:** an optional folder outside the repository.
- **Outputs:** five source files in that folder, by default `~/.household-planner/stress-data`.

### `src/household_planner/evaluation/__init__.py`

The whole-engine evaluation package. It re-exports the scorecard types and the check runner.

### `src/household_planner/evaluation/history.py`

Builds replay windows and a circular block bootstrap from public monthly market series.

- **Inputs:** monthly inflation, rate, house-price, equity, and exchange-rate series.
- **Outputs:** supplied market paths for one historical window or for resampled futures.

### `src/household_planner/evaluation/whole_engine.py`

Runs the whole-engine checks: historical replay at 12, 60, and 120 months from 1997-01,
with independent windows reported separately from overlapping windows, wealth against
resampled history, scenario ranking, one-at-a-time sensitivity, and the four stress cases.

- **Inputs:** scenarios, market assumptions, a complete saved-fit set, and the historical series.
- **Outputs:** a scorecard with each check's value, threshold, status, and data version.

### `src/household_planner/evaluation/household_check.py`

Compares an entered household with statements, payslips, spending, a mortgage, holdings,
and published tax examples. Each record group is optional, and a missing group is reported as
skipped. See [Household checks](household-checks.md).

- **Inputs:** a household folder with the household file and `household-check.yaml`.
- **Outputs:** a scorecard with each check's value, band, status, and data version.

### `src/household_planner/evaluation/tracking.py`

Saves dated forecast snapshots and compares later actual balances with them, with pensions at their full balance. The comparison
is informational. See [Forecast tracking](household-checks.md#forecast-tracking).

- **Inputs:** scenarios, market assumptions, and saved fits for a snapshot; a snapshot and a
  YAML file of actual balances for a comparison.
- **Outputs:** a JSON snapshot of monthly balance percentiles in nominal pounds, and a report
  that places each actual balance below, inside, or above the forecast range.

### `src/household_planner/evaluation/__main__.py`

Writes the whole-engine scorecard, the household-check scorecard, or both. The command
`python -m household_planner.evaluation --sources DATA_FOLDER` runs the whole-engine checks,
and `--household-check FOLDER` runs the household checks. With both, the whole-engine checks
run on that household and `household-check.yaml` is optional. `--scenario NAME` chooses the
scenarios for the whole-engine checks. A household
folder outside the repository keeps its scorecard in that folder. The market series folder
must sit outside the repository. `--save-snapshot FOLDER` saves a forecast snapshot, and
`--compare-snapshot FILE --actuals FILE` compares actual balances with it.

### `src/household_planner/trace.py`

Hands each month's ledger for every future to a callback. The run does not keep earlier months.

- **Inputs:** the household state and the month's flows.
- **Outputs:** one `MonthTrace` per month with opening and closing balances and the flows
  between them. The `unpaid` balance rises with carried shortfalls and falls with repayments.

## Economic models

### `src/household_planner/fits.py`

The saved format for fitted models. A `SavedFit` holds one driver's parameter draws, data
sources, validation results, and starting values in one JSON file. Reading and writing need only
NumPy. `write_fit` refuses a path inside the repository.

- **Inputs:** a `SavedFit` or a JSON file.
- **Outputs:** a JSON file or a `SavedFit`.

### `src/household_planner/model_helpers.py`

Fitting, validation, and command-line helpers shared by the economic model modules and
`correlations.py`. Every fitting command uses it to refuse an output folder inside the
repository before fitting starts. `FixedAssumptions` and `FixedDraws` hold the earlier fixed
market assumptions that backtests report as a comparison.

- **Inputs:** observed series, priors, simulated histories, backtest results, and command-line
  arguments.
- **Outputs:** parameter draws, validation results, and saved fits outside the repository.

### `src/household_planner/inflation_model.py`

Fits and validates yearly CPI and the RPI gap in closed form. `--compare-fat-tails` compares a
Student-t version fitted with `calibration_pymc.py`. See the
[inflation note](modeling/inflation.md).

- **Inputs:** the ONS price indices in `data/inflation/`.
- **Outputs:** the `cpi`, `rpi_gap_pre_reform`, and `rpi_gap_post_reform` fits.

### `src/household_planner/house_prices_model.py`

Fits and validates yearly real house price growth for an area and property type in closed form.
Local or short series are blended with a broader group. See the
[house prices note](modeling/house-prices.md).

- **Inputs:** the series in `data/house_prices/`, CPI, and optionally a downloaded UK HPI file.
- **Outputs:** one `house_prices.<area>.<property_type>` fit.

### `src/household_planner/interest_rates_model.py`

Fits and validates yearly Bank Rate, mortgage spreads, and the savings spread in closed form.
See the [interest rates note](modeling/interest-rates.md).

- **Inputs:** the series in `data/interest_rates/`, CPI, and an optional long-record folder.
- **Outputs:** the `bank_rate`, `mortgage_spread`, `ltv_premium`, and `savings_spread` fits.

### `src/household_planner/investment_model.py`

Fits and validates equity returns, the gilt yield behind bond returns, and the USD/GBP exchange
rate in closed form. See the [investment note](modeling/investment.md).

- **Inputs:** the gilt yield in `data/investment/` and series downloaded to a folder outside the
  repository.
- **Outputs:** the `equity_us_large_cap`, `equity_developed`, `equity_correlation`,
  `bond_returns`, and `usd_gbp` fits.

### `src/household_planner/correlations.py`

Fits and validates the correlations between drivers' yearly shocks and a gilt yield linked to
Bank Rate. It also holds `CorrelationProcess`, which the engine uses to draw those shocks
together. See the [correlations note](modeling/correlations.md).

- **Inputs:** the stored series and the downloaded investment series.
- **Outputs:** the `driver_correlations` fit, and correlated shocks during a run.

### `src/household_planner/fit_all.py`

Runs every fitting command with one command. Investments go first, so a failed download stops
the run before any fitting.

- **Inputs:** an existing config folder outside the repository.
- **Outputs:** downloaded data in `investment-data/` and every saved fit in `fits/`.

### `src/household_planner/calibration_pymc.py`

Optional Bayesian fitting with PyMC and ArviZ. It needs the `calibration` extra.
`fit_fat_tailed_ar1` provides the fat-tailed comparison for inflation.

- **Inputs:** observed series, sampling settings, and a seed.
- **Outputs:** posterior draws and sampler diagnostics.

## App

`app/` is the local NiceGUI web app for defining, running, and comparing scenarios on desktop
and mobile. It holds no simulation logic.

- **Inputs:** user edits and a config folder in `configs/` or outside the repository.
- **Outputs:** simulation results and comparisons, and saved inputs outside the repository.

| Module | Purpose |
| --- | --- |
| `app/__init__.py` | The app package. Puts `src/` on `sys.path` so a checkout can import `household_planner`. |
| `app/main.py` | Starts the app on localhost with one shared workspace |
| `app/layout.py` | The shell: top bar, status banner, columns, and mobile tabs. Hands state to a reloaded page and warns before leaving with unsaved edits |
| `app/state.py` | The state of one app session, kept across reloads |
| `app/adapter.py` | Loads config sets and runs their scenarios on the engine, keeping each future's final wealth so scenarios can be compared on the same futures, and a few futures of total wealth for the wealth-over-time chart. Also runs stress cases and finds those with missing market data |
| `app/fits.py` | Reads saved fits. `load_run_fits` picks the set for a run: the config folder's own `fits/` folder, or the UK historical set in `fits/uk` when there is no external folder or its `fits/` folder is missing or empty |
| `app/run.py` | Run controls, progress, and cancellation for the simulation and for stress cases run on request |
| `app/edits.py` | Tracking and resetting edits to config objects |
| `app/outputs.py` | Labels, groups, and money bases for the engine's outputs |
| `app/wealth_path.py` | Keeps a few simulated futures of total wealth for the wealth-over-time chart |
| `app/storage.py` | Saved sets in `~/.household-planner/saved-sets` or the folder named by `HOUSEHOLD_PLANNER_SAVED_SETS`, and YAML and CSV exports |
| `app/save_dialog.py` | The Save & export dialog |
| `app/style.py` | The palette and styles |

### `app/inputs/`

The inputs column. Shared setup holds Starting setup and Shared events. Starting setup edits
the country, current jobs, the current home and mortgage, spending items, and savings pots.
A scenario's timeline adds New job, Child, New home, and Spending change events. A current job
and a New job use the same job form. Validation problems appear where they can be fixed.

| Module | Purpose |
| --- | --- |
| `app/inputs/__init__.py` | The inputs column and the Starting setup and Shared events tabs |
| `app/inputs/household.py` | Starting setup and market assumptions |
| `app/inputs/job.py` | The shared form for a current job and a New job |
| `app/inputs/entries.py` | Spending items and savings pots in Starting setup |
| `app/inputs/editor.py` | The editor of one life event |
| `app/inputs/timing.py` | Setting an event's timing to a fixed month or a link to another event |
| `app/inputs/shared.py` | Changing or leaving out shared events in one scenario |
| `app/inputs/overrides.py` | Per-scenario overrides of starting values |
| `app/inputs/events.py` | Adding and removing life events |
| `app/inputs/timeline.py` | The life-event timeline |
| `app/inputs/amounts.py` | Today's-money tags for later New job, New home, and Spending change amounts |
| `app/inputs/fields.py` | Labels, units, groups, and visibility of input fields |
| `app/inputs/form.py` | Form controls driven by the config dataclasses |
| `app/inputs/growth.py` | Growth and personal variation controls |
| `app/inputs/mixes.py` | Investment mixes and the house price series a home follows |
| `app/inputs/period.py` | The simulation period |
| `app/inputs/scenarios.py` | Creating, renaming, duplicating, and deleting scenarios |
| `app/inputs/validation.py` | Checks before a run |

### `app/results/`

The results column. It opens with a decision summary from `app/results/summary.py`, which
shows how often each scenario ends ahead of the reference on the same futures, the typical
paired gap and its range, how often the household could not buy a New home, and, when any
future runs short, how often savings run out. The summary
also lists events that start after the run ends and offers to extend the run and rerun it.
The column then compares scenarios against the reference scenario and shows total wealth and
the other monthly metrics in one chart across the simulation period. That chart can add a few
simulated futures of total wealth. A side-by-side table and further charts follow, with the
four stress cases at the end. `app/results/fold.py` folds away exact monthly values, the
breakdown by person and account, and charts that are the same in every scenario. Housing
checks after the run ends are summed up in one line. Pensions are labeled after tax, and the
unpaid balance rows appear when some future has one.

### `app/models/`

The read-only Models area. It shows how each economic driver is modeled, with an Overview, tabs
for inflation, investments, and rates and housing, and a Links and checks tab. It never fits a
model.

- **Inputs:** the saved fits chosen for the run, the public series in
  `data/`, and the engine's fitted processes. `app/models/example/` holds synthetic example fits.
- **Outputs:** driver pages and links from the inputs that follow each driver.

## Other folders

| Folder | Contents |
| --- | --- |
| `configs/` | Synthetic example household, market assumptions, and an example of the saved-fit format |
| `data/` | Openly licensed historical series with their provenance, listed in [Data sources](../data/README.md) |
| `fits/uk/` | UK historical saved fits that the app uses by default. Parameter draws only; raw investment series stay outside the repository |
| `docs/modeling/` | Modeling notes, indexed in the [modeling notes index](modeling/README.md) |
| `docs/screenshots/` | Screenshots of the app used in the README |
| `tests/` | Simulator tests, with app tests in `tests/app/` and evaluation checks in `tests/evaluation/` |
