# Household Planner

[![Project Status: WIP – Initial development is in progress, but there has not yet been a stable, usable release suitable for the public.](https://www.repostatus.org/badges/latest/wip.svg)](https://www.repostatus.org/#wip)

Household Planner is a general household wealth simulator for running and comparing scenarios
built from life events. The starting setup describes the household today: its country, each
person's current job, the current home and mortgage, named spending items, and savings pots.
A scenario adds life events that change that setup. A New job replaces one person's job. A
Child event covers birth, childcare, and income caps. A New home buys a home at a set price,
selling the current home if the household owns one. A future that cannot afford the price
stays where it is. A Spending change adds, changes, or stops a named spending item. Each kind
of event is reusable and has its own config. Amounts for a later New job, New home, or
Spending change are entered in today's money and carried forward with inflation, except the New home price, which follows house prices. The simulator runs thousands of
possible futures and shows the range of outcomes that could follow.

The current examples cover a UK household and its UK taxes. In the local web app you can:

- Edit the starting setup and create, rename, duplicate, or delete scenarios.
- Add and edit New job, Child, New home, and Spending change events on a timeline, for one
  scenario or for all of them.
- Choose which scenarios to run and simulate 10,000 futures (the default) or 50,000 for each.
- Start with a decision summary that shows, for each scenario, how often it ends ahead of a
  chosen scenario on the same futures and the typical gap between them, with its range. The
  summary lists events that start after the run ends, offers to extend the run to include
  them, and shows how often the household could not buy a New home.
- Compare each scenario's typical wealth and its range of outcomes against a chosen scenario.
- Open the breakdown by person and account, and charts that are the same in every scenario,
  when you need them. Housing checks after the run ends are summed up in one line.
- Run four stress cases on request at the end of the results: a 2008-style crash, 2022-style
  inflation, job loss, and a Bank of England stress path.
- Follow total wealth and other measures over time in one chart, with a shaded range of
  outcomes, optional sample futures, and exact values for each month.
- See which economic drivers a run used and inspect the economic models in the Models area.
- Save and reload sets of inputs, and export inputs as YAML and results as CSV. Saved sets go
  in `~/.household-planner/saved-sets`, or in the folder named by
  `HOUSEHOLD_PLANNER_SAVED_SETS`.
- Reload the page without losing unsaved edits and results while the app is running. Restarting
  the app discards them, and changes to a config folder on disk need a restart. One tab is
  active at a time.
- Use the same features on desktop and on mobile.

<p>
  <img src="docs/screenshots/app-desktop.png" width="66%" alt="Household Planner on a desktop screen. The left side shows the life events of the Change jobs and stay scenario. The right side shows a decision summary and compares the three example scenarios' wealth from January 2030 to December 2034.">
  <img src="docs/screenshots/app-mobile.png" width="29%" alt="Household Planner on a mobile screen. The Results view shows how often moving home and changing jobs end ahead of staying in the current home, with Inputs, Results, Models, and Run buttons along the bottom.">
</p>

*Desktop and mobile views of the synthetic example household. Both compare staying in the
current home, moving to a larger home, and changing jobs over the default 5-year run, from
January 2030 to December 2034. On mobile, the Inputs, Results, Models,
and Run buttons sit along the bottom.*

> Household Planner is an experimental simulation tool. Its results are not financial advice.

## Install

You need [uv](https://docs.astral.sh/uv/). Clone the repository and, from its root, install the
package with the app and development tools:

```bash
uv sync --locked --extra dev --extra app
```

The `app` extra provides the web app, and the `dev` extra provides the test and lint tools. Add
`--extra calibration` for the optional PyMC and ArviZ fitting code. Run everything from a
checkout, because the app, example configs, and data live in the repository.

## Run the app

Start the app with the synthetic example household:

```bash
./scripts/run-app.sh
```

The script installs the `app` extra from the lockfile, keeps extras already in the environment,
and starts the server. You can also run `uv run --extra app python -m app.main` from the
repository root.

It opens at `http://127.0.0.1:8080`. Choose **Run simulation**, or **Run** on mobile, to see the
results. The **Models** area shows how the economic models work. Every run needs a complete
set of saved fits. The ordinary run uses the UK historical saved fits in `fits/uk`. Those
files hold parameter draws, not the raw investment series. An external config folder uses the
same set unless it has its own, as [Private data](#private-data) explains.
A household file without `simulation_months` runs for 60 months. The app can still set a longer
length, up to 600 months.

To use your own household, pass the folder that holds your config files:

```bash
./scripts/run-app.sh ~/household-planner-data
```

[Private data](#private-data) explains how to set up that folder. Add `--port` to change the
port or `--no-browser` to start without opening a browser.

To open the app privately from your phone, follow [Private access](docs/private-access.md).

The job loss case pauses the highest-paid job for the first six months. The three market
stress cases need market data kept outside the repository. Download it once:

```bash
uv run python -m household_planner.stress_download
```

The command saves the files in `~/.household-planner/stress-data`, where the app looks by
default. To use another folder, add its path to the command. The app reads the folder named by
`HOUSEHOLD_PLANNER_STRESS_SOURCES` first, then stress data kept with an external config folder
(its `stress-data/` folder, or files in the config folder itself), then the default folder.
When files are missing, the app skips those cases and shows the command. See
[Evaluate the simulator](#evaluate-the-simulator) for the files.

## Run from Python

Save this as `example.py` in the repository root and run `uv run python example.py`:

```python
from pathlib import Path

from household_planner.config import load_market_priors
from household_planner.engine import run_simulation
from household_planner.events.scenario import load_scenarios
from household_planner.fits import read_fit

market = load_market_priors("configs/example_market.yaml")
fits = {fit.driver: fit for fit in map(read_fit, Path("fits/uk").glob("*.json"))}

for scenario in load_scenarios("configs/example_household.yaml"):
    result = run_simulation(scenario, market, n_paths=10_000, fits=fits)
    print(scenario.name, result.end_wealth_p10, result.end_wealth_p50, result.end_wealth_p90)
```

This prints each scenario's 10th, 50th, and 90th percentile wealth at the end of the simulation,
in today's money. A run needs a complete saved-fit set. This example uses the UK historical
fits in `fits/uk`. Without `n_paths`, the engine simulates 50,000 futures.

## Private data

`configs/` contains only synthetic examples. Keep personal data in a folder outside this
repository:

1. Create a private folder outside the repository, for example `~/household-planner-data`.
2. Copy `configs/example_household.yaml` and `configs/example_market.yaml` into that folder as
   `household.yaml` and `market.yaml`, and replace the example values with your own, keeping the
   same format.
3. Start the app with that folder:

```bash
./scripts/run-app.sh ~/household-planner-data
```

In the Python example above, use these two paths in place of the example files:

```python
market = load_market_priors("~/household-planner-data/market.yaml")
scenarios = load_scenarios("~/household-planner-data/household.yaml")
```

The folder may also keep the `example_` file names. Never commit personal data.

Configs written for the earlier format, including v0.1.0, convert into a new folder. Keep the
original folder as a backup:

```bash
uv run python -m household_planner.config_migration ~/household-planner-data ~/household-planner-data-current
```

The command writes `household.yaml` and `market.yaml` in the new folder and leaves the source
folder unchanged. Start the app with the new folder. A household with no jobs also needs
`--usd-to-gbp`.

You do not need to fit any models for your own household. When the config folder has no
`fits/` folder, or an empty one, the app runs with the UK historical fits in `fits/uk` and
says so in the **Economic drivers used for these results** panel above the results.

To use your own fitted models, [fit them](#fit-economic-models) into a `fits/` folder inside
that config folder. A complete set there is used instead of the committed UK historical fits.
An incomplete or invalid set stops the run. The Python example always uses the fits folder
named in its code.

## Fit economic models

The app loads the UK historical fits stored in `fits/uk` by default. To fit every model again,
or to give a personal config folder its own fits, run this command with a folder outside the repository:

```bash
uv run python -m household_planner.fit_all ~/household-planner-data
```

It downloads the investment data into `investment-data/` inside that folder, then fits and
validates the investment, inflation, house price, interest rate, and driver correlation models.
It saves one JSON file per driver in `fits/`, replacing earlier fits of the same drivers. The
downloaded data has terms that restrict redistribution, so the config folder must be outside the
repository. [Data sources](data/README.md) lists every series and its terms, and the
[modeling notes](docs/modeling/) describe each model and its options.

The command fits house prices for the United Kingdom as a whole. To fit one group of models or
use its options, such as another house price area, run that group's own command:

```bash
uv run python -m household_planner.inflation_model ~/household-planner-data/fits
uv run python -m household_planner.house_prices_model ~/household-planner-data/fits
uv run python -m household_planner.interest_rates_model ~/household-planner-data/fits
uv run python -m household_planner.investment_model \
  ~/household-planner-data/fits ~/household-planner-data/investment-data --download
uv run python -m household_planner.correlations \
  ~/household-planner-data/fits ~/household-planner-data/investment-data
```

Fitting a single group into an empty `fits/` folder leaves an incomplete set, which stops the
run, so fit every model first. The app uses a folder's own complete set when you start it with
that config folder. Fitting writes only
outside the repository. Refreshing the committed UK set is a separate copy of the JSON fits
into `fits/uk`; do not copy the downloaded investment series. In Python, pass fits to the engine:

```python
from pathlib import Path

from household_planner.config import load_market_priors
from household_planner.engine import run_simulation
from household_planner.events.scenario import load_scenarios
from household_planner.fits import read_fit

folder = Path("~/household-planner-data").expanduser()
market = load_market_priors(folder / "market.yaml")
scenario = load_scenarios(folder / "household.yaml")[0]
fits = {fit.driver: fit for fit in map(read_fit, (folder / "fits").glob("*.json"))}
result = run_simulation(scenario, market, n_paths=10_000, fits=fits)
```

## Architecture

Fitting economic models and simulating households are separate stages. The `*_model.py` modules
fit economic drivers to historical data and save each fit as a JSON file of parameter draws.
`engine.py` then runs a vectorized NumPy Monte Carlo simulation with a deterministic seed, using
those saved fits. Each month it advances the market, applies the starting setup and the
scenario's life events, and settles the household's balances.

`config.py` loads the starting setup. `events/job.py` applies a current job and a New job,
including an optional sign-on bonus, marginal tax on bonuses and share awards, and the yearly
pension allowance. `events/child.py` applies a Child, its income caps, and childcare support based on each
adult's income.
`events/housing.py` remortgages the current home, buys a New home, and reports its budget.
`events/spending_change.py` adds, changes, or stops a named spending item. `spending.py` applies
the named spending items and savings pots. The web app in `app/` runs this engine locally.
The [module map](docs/modules.md) names every module.

## Limits

- Only UK tax, National Insurance, pension, and stamp duty rules are implemented. Stamp duty
  omits the 12% band above £1.5m, and each simulation year is one tax year for
  bonuses, share awards, and the pension annual allowance, with no carry-forward.
- Total wealth is accessible savings plus pensions plus home equity, minus any unpaid balance.
  Pensions are reported after one flat [tax rate](docs/modeling/pension-tax.md) for later
  withdrawals, 15% unless the household file sets `pension_tax_rate`. Home equity is the
  home's value minus the mortgage still owed. It is not cash. A rent start adds zero home
  equity until a New home buys. Child savings stay separate.
- By default, living costs vary from month to month around a level that follows CPI.
- When spending exceeds income and cash runs out, savings pots are spent first, then the ISA.
  The remortgage pot, pensions, and child savings are not drawn. Spending they cannot cover is
  carried as an interest-free unpaid balance. Later surplus repays it first, fixed transfers
  pause while it is owed, and a New home purchase deducts it from available funds.
- A household starts with either a mortgage or rent. Until a New home buys, a rent start pays
  the entered rent, adjusted for CPI, as housing spending, with no mortgage, no home-value
  growth, and no home equity. The mortgage payment stops when the loan is paid off. When the payment is smaller
  than that month's interest, the unpaid interest is added to the balance.
- A scenario holds at most one New home, and each future tries to buy once, in its start
  month. The highest monthly mortgage payment, 4.5 times household base salary, and 95% of the
  price [limit borrowing](docs/modeling/new-home-limits.md). The optional `max_loan_to_income`
  and `max_ltv` keys change the last two. A New home
  budget compares the loan, the deposit, and the costs on one price basis: the money of the
  month in which the budget is checked.
- The estate charge is off by default. A household file turns it on with
  `estate_charge.enabled`. Pension access and state pension ages are not used yet.
- Each [modeling note](docs/modeling/) lists the limits of its own model.

## Run the checks

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

App tests are skipped without the `app` extra, and the PyMC tests are skipped without the
`calibration` extra.

Tests that take a few seconds are marked `slow`. For a quicker run, skip them with
`uv run pytest -m "not slow"`.

## Evaluate the simulator

The evaluation command checks the simulator against historical market data and prints a
scorecard. It replays past periods, compares wealth with resampled history, checks scenario
ranking and sensitivity, and runs the stress cases:

```bash
uv run python -m household_planner.stress_download
uv run python -m household_planner.evaluation --sources ~/.household-planner/stress-data
```

The `--sources` folder sits outside the repository and holds these files, which
`household_planner.stress_download` fetches:

- `Developed_3_Factors_CSV.zip`, `Portfolios_Formed_on_ME_CSV.zip`, and `XUDLUSS.csv`. See
  [sources downloaded locally](data/README.md#sources-downloaded-locally).
- `UK-HPI-full-file-YYYY-MM.csv`, any monthly release of the full UK House Price Index file.
  The latest release in the folder is used.
- `variable-paths-for-the-2025-bank-capital-stress-test.xlsx`, the Bank of England stress
  paths.

The [stress cases note](docs/modeling/stress-cases.md#sources) names their publishers. The
command uses the example household and `fits/uk` by default. Add `--fits`, `--paths`, or
`--seed` to change the run, and `--out` to write the scorecard to a file. Add `--scenario NAME`
to check chosen scenarios only, and repeat it to choose several.

To run the same checks on your own household, add `--household-check`. The scorecard is then
written in that household's folder:

```bash
uv run python -m household_planner.evaluation \
  --household-check ~/household-planner-data --sources ~/household-planner-market-data
```

If that folder holds `household-check.yaml`, the command also compares the household with its
own records. Each group of records in that file is optional, and a missing group is skipped.
Use `--household-check` alone to run only those [household checks](docs/household-checks.md).

`--save-snapshot FOLDER` saves a dated forecast, and `--compare-snapshot FILE --actuals FILE`
shows whether later balances fell inside its range. See
[forecast tracking](docs/household-checks.md#forecast-tracking).

## How it's built

Household Planner is developed with AI coding agents. Changes land as pull requests that each
cover one concern and stay reviewable, and dependent changes are stacked so each one can be
reviewed on its own. A pull request is reviewed before it merges. Routine app and documentation
changes get one combined product and code review, with a further review when a screen changes.
Engine, modeling, tax, tooling, and dependency changes get separate product and code reviews
and an independent check of behavior.

## Documentation

- [CONTRIBUTING.md](CONTRIBUTING.md): setup, checks, and the pull request process.
- [AGENTS.md](AGENTS.md): architecture and coding conventions.
- [Modeling notes](docs/modeling/): the rules, sources, and limits of the modeling assumptions.
- [Data sources](data/README.md): historical series, their provenance, and their licences.
- [UK averages](docs/uk-averages.md): published figures and the command that recomputes them.
- [Module map](docs/modules.md): module boundaries, inputs, and outputs.
- [Household sheet](docs/household-sheet.md): how to fill the private workbook and export a
  snapshot of today. Keep the filled sheet, the export, and the converted config outside this
  repository.
- [Household checks](docs/household-checks.md): comparing an entered household with its
  records.
- [Private access](docs/private-access.md): reaching the app from your own devices with
  Tailscale Serve.
- [SECURITY.md](SECURITY.md): how to report a security problem.
- [CHANGELOG.md](CHANGELOG.md): release notes for each version.

## Licence

The code is MIT licensed. See [LICENSE](LICENSE).

The historical series in `data/` are licensed under the
[Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/).
See [Data sources](data/README.md) for their attribution.
