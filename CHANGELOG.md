# Release notes

## v0.1.0

Household Planner simulates a household's wealth under different scenarios and compares them.
The starting setup describes the household today: its country, each person's current job, the
current home and mortgage or rent, named spending items, and savings pots. A scenario adds
life events that change that setup. The simulator runs thousands of possible futures and shows
the range of outcomes that could follow.

This is unfinished first-version work. The package version is 0.1.0. There is no stable
release yet.

### What you can do

- Run the local web app, on desktop or mobile, to edit the starting setup, add life events on
  a timeline, and compare scenarios side by side and month by month.
- Reach the app privately from your own phone or other devices through Tailscale Serve.
- Start with a decision summary that shows, for each scenario, how often it ends ahead of a
  chosen scenario on the same futures and the typical gap between them, with its range. The
  summary lists events that start after the run ends, offers to extend the run to include
  them, and shows how often the household could not buy a New home.
- Edit the market inputs that still affect a run. The app hides the unused ones, and the home
  input is labeled **Home value today**.
- Change or leave out a shared event in one scenario, and override starting values there.
- Link an event's start or end, or an income cap's timing, to a milestone of another event.
- Simulate 10,000 futures by default in the app, or choose 50,000.
- Scan a shorter results page. The breakdown by person and account and charts that are the
  same in every scenario fold away, housing checks after the run ends take one line, and the
  decision summary leads with how often each scenario ends ahead.
- Run four stress cases on request at the end of the results, and cancel them: a 2008-style
  crash, 2022-style inflation, a six-month job loss for the highest earner, and a Bank of
  England stress path. One command downloads the market data they need, and the app says how
  to run it when that data is missing.
- Follow total wealth and other measures over time in one chart, with optional sample futures
  and exact monthly values on request.
- Reload the page and keep edits and results. The app warns before you leave with unsaved
  edits and keeps one tab active.
- Try an example household that compares staying in its home, moving to a larger home after
  three years, and changing jobs, all within a five-year run.
- Start a household from a household sheet. Without a `--household` file, a person with no
  Income row gets no job from the example.
- Add an income cap to a Child. The first cap starts at the childcare support income limit,
  £100,000 in the UK.
- Run the simulator from Python. A run needs a complete saved-fit set. The example in the
  README uses the UK historical fits in `fits/uk`.
- Model life events with reusable building blocks: a New job that replaces one person's
  current job, a Child with childcare and income caps, a New home that buys a home at a set
  price in each future that can afford it, and a Spending change that adds, changes, or stops a named spending item.
  Country, current jobs, the current home, spending items, and savings pots belong in the
  starting setup.
- Keep a value fixed, or let pay, spending, childcare costs, and one-off costs grow at a fixed
  rate or follow inflation, with optional personal variation. Amounts for a later New job,
  New home, or Spending change are entered in today's money and carried forward with inflation.
- Fit the economic models to historical data for inflation, house prices, interest rates, share
  and bond returns, the US dollar exchange rate, and the correlations between these drivers.
  Every quoted wealth range uses a complete saved-fit set. The ordinary app run uses the UK
  historical fits stored in `fits/uk`. An external config folder with no `fits/` folder, or an
  empty one, uses the same set. A complete set in that folder replaces it, and an incomplete
  or invalid set stops the run. The market file keeps only rule settings. Older market files
  still load, and their fixed uncertainty keys, such as `cpi_path`, are ignored.
- Tax bonuses and share awards at the marginal Income Tax and National Insurance rates. An
  income cap moves only income above the cap into the pension, and the pension allowance
  applies per simulation year. The retired `spillover_tax_rate` market key is ignored.
- Pay childcare support while every adult holds a job and has adjusted net income at or
  below the country's limit, £100,000 in the UK, with or without an income cap.
- Report pensions after an effective tax rate for later withdrawals, 15% by default. The
  optional `pension_tax_rate` household key changes it, and 0 shows full balances.
- Carry a New home price in today's money forward with house prices, and cap the new loan at
  4.5 times household salary and 95% of the price. The optional `max_loan_to_income` and
  `max_ltv` keys change those limits.
- See the unpaid balance and the chance of one in the app, with pensions labeled after tax.
- Value share awards with the stock market and the exchange rate,
  and split savings and pensions across investment mixes.
- See how each model works in the app's Models area.
- Save and reload sets of inputs, and export inputs as YAML and results as CSV. Saved sets go
  in `~/.household-planner/saved-sets`, or in the folder named by
  `HOUSEHOLD_PLANNER_SAVED_SETS`.
- Check the simulator against historical market data with
  `uv run python -m household_planner.evaluation --sources DATA_FOLDER`. Add `--scenario NAME`
  to choose scenarios, or `--household-check FOLDER` to check your own household.
- Compare a household with its own records. Each group of records is optional, and the
  whole-engine checks run on a household that has no records file.
- Save a dated forecast snapshot and later see whether actual balances fell inside its range.
- Keep personal data in a folder outside the repository. The repository contains only synthetic
  examples. A household file without `simulation_months` runs for 60 months.

The [README](README.md) explains how to install the tool, run the app, and fit the models.

### Known limitations

- Only UK tax, National Insurance, pension, and stamp duty rules are included. Stamp duty
  leaves out the 12% band above £1.5m, and each simulation year is one tax year for
  bonuses, share awards, and the pension annual allowance, with no carry-forward.
- Total wealth is accessible savings plus pensions plus home equity, minus any unpaid balance. Home equity is the home's
  value minus the mortgage still owed. It is not cash. A rent start adds zero home equity
  until a New home buys. Child savings stay separate.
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
  month. The highest monthly mortgage payment is the only limit on borrowing. A New home
  budget compares the loan, the deposit, and the costs on one price basis: the money of the
  month in which the budget is checked.
- The estate charge is off by default. A household file turns it on with
  `estate_charge.enabled`. Pension access and state pension ages are not used yet.
- The results are not financial advice.

### Licence

The code is [MIT licensed](LICENSE). The historical series in `data/` are under the Open
Government Licence v3.0, with attribution in [Data sources](data/README.md).
