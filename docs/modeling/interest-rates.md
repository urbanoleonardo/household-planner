# Interest rate models

Status: accepted.

## Rule

Every rate and spread moves once a year. Next year's value is the long-run mean plus a share of
this year's deviation from that mean plus a random shock. Some also respond to another rate in
the same year:

`next = mean + persistence * (current - mean) + response * (driver - center) + shock`

- **Bank Rate** responds to CPI inflation above or below the 2% target. This is a simple
  policy rule with inertia. Its `mean` is the long-run Bank Rate when CPI is at 2%.
- **Mortgage rate** is Bank Rate plus a spread. The 75% LTV spread follows its own path. Each
  other LTV band adds a premium over 75% LTV.
- **LTV premium.** The premiums of the 60%, 85%, 90%, and 95% bands widen and narrow together.
  One level, measured as the 95% premium, scales a fixed profile of the bands. The level is
  floored at zero so the bands keep their order. A loan takes the lowest band at or above its
  LTV.
- **Savings rate** is Bank Rate minus a spread. The spread grows when Bank Rate is above 3% and
  shrinks when it is below, because savings rates follow only part of a change in Bank Rate.

No interest rate falls below 0%. Bank Rate's underlying path may go below zero, and the reported
rate is held at 0% while it does.

Shocks are normal. Each fit is computed in closed form with a normal-inverse-gamma update and
produces draws of its parameters. Persistence is limited to between 0 and 0.95. The inflation
response is limited to between 0 and 1, and the savings response to between -1 and 1.

## Sources

- Bank of England Database series in `data/interest_rates/`, under the Open Government Licence
  v3.0: IUDBEDR (Bank Rate), IUMZICQ, IUMBV34, IUMZICR, IUMB482, and IUM2WTL (2-year fixed
  mortgage rates at 60%, 75%, 85%, 90%, and 95% LTV), and IUMB6VL (variable cash ISA rate).
- ONS CPI D7BT in `data/inflation/`.
- The long record since 1950 comes from the Bank of England's
  [A millennium of macroeconomic data](https://www.bankofengland.co.uk/statistics/research-datasets),
  version 3.1: end-of-month Bank Rate (sheet M9, column C), the spliced variable mortgage rate
  (M12, column Q), and the spliced sight deposit rate (M9, column AC). The Bank's website terms
  do not allow redistribution, so this record is downloaded locally and kept outside the
  repository. Each series is extended to today with the matching Database series.
- [Taylor (1993)](https://doi.org/10.1016/0167-2231(93)90009-L) on policy rules that respond to
  inflation.

## Parameters

Fitting uses one observation per year since 1997, in the latest month that Bank Rate and CPI
share. Series that start later use their full history. The LTV premium uses the years since
2013, when all five bands were published.

| Series | Prior mean | Prior persistence | Prior shock | Prior response |
| --- | --- | --- | --- | --- |
| Bank Rate | 3.00% ± 1.00% | 0.80 ± 0.15 | 1.00% | 0.25 ± 0.20 to CPI |
| Mortgage spread | 1.00% ± 0.75% | 0.50 ± 0.25 | 1.00% | None |
| Savings spread | 0.50% ± 1.00% | 0.70 ± 0.20 | 0.50% | 0.00 ± 0.50 to Bank Rate |
| LTV premium | 1.00% ± 1.00% | 0.50 ± 0.25 | 0.50% | None |

The Bank Rate prior is the 2% inflation target plus a 1% real rate. The shock prior carries the
weight of four years of data. The priors were set before validation and were not tuned to it.

Before fitting, 95% of the prior's long-run means lie between 0.52% and 5.51% for Bank Rate,
-1.00% and 3.08% for the mortgage spread, -2.16% and 3.40% for the savings spread, and -1.57%
and 3.77% for the LTV premium.

## Worked example

With a 2.00% mean, 0.8 persistence, last year's Bank Rate at 4.00%, and an inflation response of
0.2, a year with CPI at 4.00% has an expected Bank Rate of
2.00% + 0.8 × 2.00% + 0.2 × 2.00% = 4.00%.

A 1.20-point mortgage spread and a 0.20-point LTV premium give a mortgage rate of 5.40%.

With a 1.50% mean savings spread, 0.5 persistence, last year's spread at 2.00%, and a response
of 0.25 to Bank Rate above 3%, the expected savings spread is
1.50% + 0.5 × 0.50% + 0.25 × 1.00% = 2.00%, so the savings rate is 2.00%.

## Results on the December 2026 release

| Series | Years | Mean | Persistence | Shock | Response | Evidence |
| --- | --- | --- | --- | --- | --- | --- |
| Bank Rate | 30 | 2.02% | 0.85 | 0.96% | 0.21 | Moderate |
| Mortgage spread | 30 | 1.25% | 0.55 | 0.86% | None | Moderate |
| Savings spread | 16 | 1.60% | 0.60 | 0.39% | 0.26 | Moderate |
| LTV premium | 14 | 1.20% | 0.59 | 0.55% | None | Limited |

The LTV profile is -0.12 at 60%, 0.22 at 85%, 0.52 at 90%, and 1.00 at 95% of the premium level.
Evidence is capped at moderate for Bank Rate and the mortgage spread because each has an
accepted limit.

### Model choice

Each spread was fitted plainly and with a response to Bank Rate. The linked version is kept only
if it fails fewer checks with no worse forecast score, or scores at least 5% better with no more
failures. A model that does not beat the historical distribution falls back to a simpler one.

| Spread | Plain score | Linked score | Failed checks, plain / linked | Kept |
| --- | --- | --- | --- | --- |
| Mortgage | 0.668 | 0.795 | 0 / 1 | Plain |
| Savings | 0.400 | 0.371 | 1 / 0 | Linked |

Without the inflation response, Bank Rate scores 0.864 against 0.849 with it.

### Backtest

Forecast scores (CRPS, in percentage points, averaged over 1 and 5 years; lower is better):

| Rate | Model | Random walk | Historical distribution | Historical mean | Fixed assumptions |
| --- | --- | --- | --- | --- | --- |
| Bank Rate | 0.85 | 0.93 | 2.02 | 2.05 | 2.33 |
| Mortgage rate | 0.67 | 0.79 | 1.56 | 1.57 | 1.71 |
| Savings rate | 0.37 | 0.67 | 0.54 | 0.52 | 1.77 |

The random walk is the realistic benchmark for interest rates, and the models beat it by a
modest margin. The comparison with the synthetic fixed assumptions is for information only.
The 50% and 80% intervals hold about as many outcomes as expected.

### Ranges

| Average rate, p10 / p50 / p90 | Model | History | Long record |
| --- | --- | --- | --- |
| Bank Rate, 1 year | 0.00% / 2.56% / 5.76% | 0.37% / 3.68% / 5.65% | 0.50% / 5.45% / 11.79% |
| Bank Rate, 5 years | 0.11% / 2.55% / 5.56% | 0.45% / 2.13% / 4.77% | 0.50% / 5.41% / 11.69% |
| Bank Rate, 10 years | 0.32% / 2.51% / 5.38% | 0.48% / 1.82% / 4.80% | 1.12% / 5.77% / 11.55% |
| Mortgage, 1 year | 0.95% / 3.82% / 7.37% | 1.59% / 4.35% / 6.13% | 2.82% / 6.29% / 12.02% |
| Mortgage, 5 years | 1.33% / 3.77% / 6.97% | 1.67% / 3.85% / 5.38% | 2.92% / 6.46% / 12.37% |
| Mortgage, 10 years | 1.51% / 3.77% / 6.67% | 2.10% / 3.55% / 5.39% | 2.83% / 6.85% / 12.13% |
| Savings, 1 year | 0.00% / 1.23% / 2.97% | 0.36% / 1.04% / 2.54% | 0.76% / 3.04% / 9.06% |
| Savings, 5 years | 0.26% / 1.27% / 2.65% | 0.56% / 0.89% / 1.65% | 0.87% / 3.05% / 8.59% |
| Savings, 10 years | 0.41% / 1.27% / 2.51% | 0.80% / 1.01% / 1.17% | 0.98% / 3.39% / 8.62% |

### Checks

No check fails. As for inflation, history's p10 to p90 width at 1 and 5 years must lie inside
the 95% range of widths from simulated histories of the same length:

| Width | History | 95% of simulated histories |
| --- | --- | --- |
| Bank Rate, 1 year | 5.30% | 2.48% to 7.99% |
| Bank Rate, 5 years | 4.24% | 1.35% to 7.32% |
| Mortgage, 1 year | 4.54% | 2.85% to 8.39% |
| Mortgage, 5 years | 3.61% | 1.54% to 7.40% |
| Savings, 1 year | 1.94% | 1.04% to 3.67% |
| Savings, 5 years | 1.18% | 0.34% to 2.79% |

The spread across the forecast is uneven for Bank Rate, whose outcomes fall in the five fifths
3, 8, 6, 0, and 3 times, and for mortgages, at 0, 12, 5, 2, and 1. This is accepted as a stated
limit and recorded as a warning.

Starting rates match the latest release, and the starting LTV spreads are within 0.08 points of
it. Observed spread, largest yearly jump, and persistence lie inside simulated histories, and
persistence is within 0.2 of history. The 10-year widths pass.

The share of simulated years at the 0% floor is 17.02% for Bank Rate, 3.17% for mortgages,
13.85% for savings, and 4.09% for the LTV premium. Bank Rate was at or below 0.50% in 38% of
months since 1997.

## In the engine

`run_simulation` runs this process when `fits` holds the `bank_rate`, `mortgage_spread`,
`ltv_premium`, and `savings_spread` fits. Without them it keeps the fixed assumptions. **Superseded:** every run now needs saved fits. See [Data-driven market run](default-market-run.md).

- Each path takes one set of fitted parameters for each fit and starts from the latest observed
  value.
- New rates are drawn at the start of each simulation year and held for its months. Fitted
  rates use the 0% floor in place of the fixed assumptions' mortgage rate bounds and cash ISA
  floor.
- Bank Rate responds to that year's simulated CPI. Without inflation fits, this is the CPI drawn
  from the fixed assumptions in the year's first month.
- Each remortgage takes that year's mortgage rate for the loan's LTV. A 0% rate repays the loan
  in equal amounts.
- Accounts that grow at the cash ISA rate earn the savings rate. Today this is the LTV pot.
- `Macro.interest_rates` holds this year's Bank Rate, 75% LTV mortgage rate, and savings rate.
  With the `driver_correlations` fit, bond returns follow Bank Rate, as described in
  [the correlations note](correlations.md).

## Expected effect

With these fits, rates move from year to year and stay tied to their previous level. Starting
from November 2026, the 75% LTV mortgage rate ten years ahead has a p10 to p90 range of 1.21% to
7.60% around a median of 4.16%, and the savings rate 0.00% to 3.07% around 1.29%. Runs without
saved fits are unchanged.

## Limits

- The models give a plausible range. They are not precise forecasts.
- They rest on 14 to 30 years of data. Bank Rate's long-run mean is uncertain, with 90% of
  draws between -0.24% and 3.69%.
- The inflation response comes mostly from 2021 and 2022. Before then the data showed almost
  no response.
- Normal shocks understate rare jumps. Sampled in most other months, the 2008 to 2009 cut of
  about 4.5 points is larger than simulated histories produce.
- A mean-reverting model overshoots slightly during a long decline. After 2008, outcomes sat
  about 0.3 to 0.5 points below the forecast median in most years. Fitting that decline more
  closely would overfit one episode.
- The mortgage spread moves independently of Bank Rate, although in history it widened when
  Bank Rate fell. This makes the mortgage range wider than history. The
  [correlations between drivers](correlations.md) link the two shocks.
- Savings rates are the average quoted variable cash ISA rate, which is below the best rates on
  offer. The linked savings model is chosen in 11 of the 12 possible sampling months.
- The LTV premium reverts toward its average since 2013, which is wider than today's premiums.
- Mortgage rates are 2-year fixed rates. Other fixed terms are not modeled.
- The models assume the period since 1997 is representative and do not cover the double-digit
  rates of the 1970s and 1980s.
- The backtests have 20 yearly forecasts, and 8 for savings.

## Reproducing

`uv run python -m household_planner.interest_rates_model <folder outside the repository>
--long-record <folder>` fits, validates, and saves `bank_rate`, `mortgage_spread`,
`savings_spread`, and `ltv_premium` with 4,000 draws and seed 2026. Without `--long-record`, the
10-year width check is a warning.

To simulate, pass standard normal shocks to `next_rate` or `simulate`. Give Bank Rate that
year's CPI and the savings spread that year's Bank Rate. Combine them with `bank_rate`,
`mortgage_rate`, `ltv_premium`, and `savings_rate`.

### Building the long-record folder

1. Download the workbook of
   [A millennium of macroeconomic data](https://www.bankofengland.co.uk/statistics/research-datasets)
   from the Bank of England. Version 3.1 is the one used here.
2. Create a folder outside the repository and save one CSV file in it for each series:

   | Series id | Sheet | Column | Extended with |
   | --- | --- | --- | --- |
   | `LONG_BANK_RATE` | `M9. Mthly short-term rates` | C | IUDBEDR |
   | `LONG_MORTGAGE_RATE` | `M12. Mthly HH loan rates 1939+` | Q | IUMBV34 |
   | `LONG_SAVINGS_RATE` | `M9. Mthly short-term rates` | AC | IUMB6VL |

3. On each sheet, column A is the year and column B is the month name. Take every month from
   January 1950 through the last value in the series' column. Write each CSV with the header
   `month,rate`, one row per month in date order, the month as `YYYY-MM`, and the rate in
   percent a year as the workbook gives it, rounded to 4 decimals. For example, a 2% rate in
   January 1950 is the row `1950-01,2.0000`.
4. Add a `metadata.yaml` file that lists all three series ids under `series`. Each entry needs
   `file`, `source.publisher`, `source.series_id`, a quoted `release_date`, and `version`. The
   source, date, and version record where the series came from:

   ```yaml
   series:
     LONG_BANK_RATE:
       file: long_bank_rate.csv
       source:
         publisher: Bank of England
         series_id: M9. Mthly short-term rates, column C
       release_date: '2017-04-30'
       version: BoE-millennium-3.1-LONG_BANK_RATE
     # LONG_MORTGAGE_RATE and LONG_SAVINGS_RATE follow the same layout.
   ```

5. Pass the folder to the fitting command with `--long-record <folder>`.

The command itself appends the matching Database series after each long series ends, so the CSV
files hold only the workbook's values.
