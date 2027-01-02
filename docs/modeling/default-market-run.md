# Data-driven market run

Status: accepted.

Accepted on 30 December 2026. The accepted rule uses a complete saved-fit set for every
quoted wealth range. The ordinary run uses the UK historical saved fits stored in `fits/uk`.
CI and the golden baseline use a synthetic fit set labeled synthetic. A missing fit stops
the run. Raw investment series stay outside the repository.

## Rule

Every run that quotes a wealth range uses a complete saved-fit set. Inflation, investment
returns, house prices, interest rates, and the correlations between those drivers come from
that set. Fixed uncertainty values do not drive the ordinary run, CI, the golden baseline, or
an advanced comparison.

A complete set holds every driver the engine runs from fits:

| Group | Drivers |
| --- | --- |
| Inflation | `cpi`, `rpi_gap_pre_reform`, `rpi_gap_post_reform` |
| House prices | `house_prices.<area>.<property type>` for the home's series. The default series is `house_prices.K02000001.all`. |
| Interest rates | `bank_rate`, `mortgage_spread`, `ltv_premium`, `savings_spread` |
| Investments | `equity_us_large_cap`, `equity_developed`, `equity_correlation`, `bond_returns`, `usd_gbp` |
| Correlations | `driver_correlations` |

Each file is a saved fit: parameter draws, a source label, and a seed. A CPI path, a return
mean and spread, or a mortgage-rate triangle is not a saved fit.

A missing, incomplete, or invalid set stops the run. The run quotes no wealth range and does
not fall back to fixed uncertainty values. A process given only some of its drivers already
stops. After this rule, a run with no fits also stops.

The ordinary app run uses the UK historical saved fits stored in `fits/uk`. Those files are
parameter draws, source labels, and seeds, including the historical investment fits. They are
not the raw investment series. Public inflation, rate, house-price, and gilt series may be
fitted from `data/`. Investment series are downloaded outside the repository. `fit_all` writes
fits only to a folder outside the repository, and `write_fit` refuses a path inside it.
Refreshing `fits/uk` copies the JSON saved fits from that outside folder. The ordinary run
does not treat the synthetic Models fits as UK history. An external household folder with its
own complete fit set still runs with those fits.

When an external household folder has no `fits/` folder, or an empty one, the app supplies the
complete set in `fits/uk` and names that set with the results. The engine still receives a
complete set. If the folder's own `fits/` folder holds an incomplete or invalid set, the run
stops.

CI and the golden baseline use a complete synthetic saved-fit set stored in the repository and
labeled synthetic. That set is the existing Models example fits in `app/models/example/fits/`,
or a copy of them used only as test fixtures. Each of those files records a synthetic source
and version `synthetic-1`. CI stays offline: it does not download investment data, does not
fit models, and does not need the network. The restricted investment series stay out of the
repository. The synthetic set is not UK history.

Engine and app tests that need a market path use the same synthetic fit set, or supplied
paths. They do not use the old fixed uncertainty values. Checking in those synthetic fixtures
is allowed. The ordinary UK saved fits in `fits/uk` may be stored in the repository. Writing a
user's fits, the raw investment series, or downloaded market data into the repository is not.

Rule settings that are not uncertainty distributions may stay in the market file, such as the
loan-to-value report threshold, the shortest remaining mortgage term, the spillover tax rate,
and the fixed-bills multiplier. Keys that currently supply uncertainty, such as `cpi_path`,
`isa_return_mean`, and `mortgage_rate_triangle`, stop driving a run. Carry-forward of today's
money uses the CPI fit. RSU valuation follows the fitted investment process. Each account's
mix stays a user setting. Developed-market equity in pounds stays the shared equity driver. **Superseded:** the spillover tax rate is retired and ignored. See [Tax on bonuses and share awards](bonus-tax.md). **Superseded:** the fixed uncertainty keys are retired and ignored in older market files.

This slice uses the UK models already accepted. A later country waits until it is added.

## Sources

- [Inflation model](inflation.md), [house price model](house-prices.md),
  [interest rate models](interest-rates.md), [investment models](investment.md), and
  [correlations between drivers](correlations.md).
- [Data sources](../../data/README.md): public series stored in the repository, and the
  investment and long-record series downloaded locally.
- `uv run python -m household_planner.fit_all` fits every model into a folder outside the
  repository.
- The ordinary UK saved fits in `fits/uk`.
- The synthetic Models example fits in `app/models/example/fits/`.

## Parameters

The ordinary UK set uses the accepted models, their saved draws, and seed 2026, fitted with
the commands in those notes. The fit identity is the driver, model, seed, and data provenance
of each file.

The synthetic fixture set uses the same driver names and the saved-fit format. Its sources
are synthetic, its window is 2010 to 2029, and its seed is 2026. Those draws are test
fixtures. They are not estimates from UK history.

The golden baseline, once recorded from the synthetic set, keeps the path count, period,
seed, and NumPy version recorded today, and also records the fit-set identity.

## Worked examples

These examples use invented figures. They do not quote a household wealth range.

- **Complete synthetic set.** CI loads the synthetic household and every driver in the table
  above from the synthetic fixtures. The run can quote a range. The range is labeled as
  coming from synthetic fits, not from UK history.
- **Missing driver.** The same household is given every required fit except `usd_gbp`. The
  run stops and quotes no range. It does not fill the missing driver from
  `configs/example_market.yaml`.
- **Ordinary run with the stored UK fits.** The app is opened with no external folder. It
  loads the complete UK historical set in `fits/uk` and can quote a range. The results
  identify those fits. The synthetic Models fits stay available to inspect how a model works.
  They are not used as UK history for that run.
- **Ordinary run with a missing or invalid stored set.** If `fits/uk` is missing, incomplete,
  invalid, or labeled synthetic, the ordinary run quotes no range and says to restore that
  stored set.
- **External folder with its own fits.** A complete fit set in an external household folder
  still runs with those fits.
- **External folder without fits.** An external household folder has no `fits/` folder. The
  app loads the complete set in `fits/uk`, can quote a range, and says that it used the
  built-in UK fits.
- **Synthetic CPI draw.** One synthetic path draws a 2.50% mean, 0.45 persistence, and last
  year's CPI at 4.00%. This year's expected CPI is 2.50% + 0.45 × 1.50% = 3.175%, the same
  arithmetic as the inflation note. The figures are invented. They are not a UK fitted mean.

## Expected effect

Every quoted range comes from a complete saved-fit set. The ordinary UK range follows the
accepted driver notes. Those notes already describe direction: fitted inflation and house
prices widen their own ranges relative to the earlier fixed assumptions, fitted investment
returns change the account-return range, and correlated shocks mostly narrow the joint range.
This note does not quote a new household wealth range. The ordinary UK saved fits are stored
in `fits/uk`. CI and the golden baseline use the synthetic fit set.

A missing fit produces no range, so there is no size to report for that case.

## Limits

- A synthetic fixture range is reproducible in CI. It is not a UK historical range, and it
  should not be read as one.
- UK historical fits depend on the data release used to fit them. A later release can change
  the ordinary range. The repository stores the UK saved fits in `fits/uk`. It does not store
  the restricted investment series.
- The accepted driver notes keep their own limits, including normal shocks and the length of
  each history.
- Supplied paths can replace simulated drivers for a later stress case. They do not restore a
  fixed uncertainty path, and they do not replace a missing fit set for the Monte Carlo range.
- This note does not refit the economic models.

## Reproducing

The synthetic fixtures are already in `app/models/example/fits/`. They can be read without
the network.

The ordinary run loads the UK saved fits already stored in `fits/uk`. To refresh that set,
fit outside the repository:

```bash
uv run python -m household_planner.fit_all ~/household-planner-data
```

The command downloads the restricted investment series into that folder, fits every model,
and writes `fits/`. It refuses a folder inside the repository. Copy only the JSON saved fits
into `fits/uk`. Do not copy the downloaded investment series. This note does not run that
command, and it does not quote a range from it.
