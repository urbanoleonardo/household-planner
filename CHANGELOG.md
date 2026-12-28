# Release notes

## v0.1.0

This is the first public release of Household Planner. It simulates a household's wealth under
different scenarios and compares them. Each scenario is a starting household plus a series of
life events, such as a new job, a child, or the budget for a future home. The simulator runs thousands
of possible futures and shows the range of outcomes that could follow.

### What you can do

- Run the local web app, on desktop or mobile, to edit a household, add life events on a
  timeline, and compare scenarios side by side and month by month.
- Run the simulator from Python with a few lines of code.
- Model life events with reusable building blocks: a country, a job, a child, housing with
  remortgaging and a budget for a future home, and spending or savings goals.
- Keep a value fixed, or let pay, spending, childcare costs, and one-off costs grow at a fixed
  rate or follow inflation, with optional personal variation.
- Fit the economic models to historical data for inflation, house prices, interest rates, share
  and bond returns, the US dollar exchange rate, and the correlations between these drivers.
  Without saved fits, the simulation uses the fixed market assumptions in the config.
- With saved investment fits, value share awards with the stock market and the exchange rate,
  and split savings and pensions across investment mixes.
- See how each model works in the app's Models area.
- Save and reload sets of inputs, and export inputs as YAML and results as CSV.
- Keep personal data in a folder outside the repository. The repository contains only synthetic
  examples.

The [README](README.md) explains how to install the tool, run the app, and fit the models.

### Known limitations

- Only UK tax, National Insurance, pension, and stamp duty rules are included. Stamp duty
  leaves out the 12% band above £1.5m, and the pension annual allowance is applied month by
  month.
- Total wealth leaves out the home and children's savings.
- Savings are not drawn down when cash runs out.
- Every household needs a mortgage, and the mortgage payment continues after the loan is paid
  off. The budget for a future home combines a loan in future pounds with a deposit in today's
  money.
- The estate charge is off by default and can be switched on only from Python. The pension
  access and state pension ages are not used yet.
- A household's country is chosen by a life event, and each job has its own exchange rate.
- The results are not financial advice.

### Coming in v0.2.0

v0.2.0 will change the config format. A household's country and current jobs will move into
the starting setup, income caps will move to the child event, and spending goals will become
spending items and savings pots. Configs written for v0.1.0 will need converting. Until then,
v0.1.0 configs keep working as they do now.

### Licence

The code is [MIT licensed](LICENSE). The historical series in `data/` are under the Open
Government Licence v3.0, with attribution in [Data sources](data/README.md).
