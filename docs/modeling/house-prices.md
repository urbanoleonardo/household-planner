# House price model

Status: accepted.

## Rule

House prices follow yearly real growth for an area and a property type. Real growth is the
12-month change in the area's average price after CPI inflation.

Next year's real growth is the long-run mean plus a share of this year's deviation from that
mean plus a random shock:

`next = mean + persistence * (current - mean) + shock`

Nominal growth is `(1 + real) * (1 + CPI) - 1`.

Shocks are normal. The fit is a closed-form normal-inverse-gamma update that produces draws of
`mean`, `persistence`, and `shock_scale`. Persistence is limited to between 0 and 0.9.
Simulated growth is floored at -99%, which no UK path reaches.

Every series other than the United Kingdom as a whole is blended with a broader group. The
group's fitted parameters become the center of the series' prior, and that prior counts as
15 years of data. More local data gives the local series more weight.

- England, Wales, Scotland, and Northern Ireland are blended with the United Kingdom.
- The English regions are blended with England.
- Each property type is blended with all properties in the same area.
- Any other area can be read from a downloaded UK HPI full file and blended with a stored area.

## Sources

- UK House Price Index, HM Land Registry, in `data/house_prices/uk_hpi.csv`: the United
  Kingdom, its four nations, and the nine English regions, for all properties and for
  detached, semi-detached, terraced, and flat properties.
- CPI D7BT and long-run RPI CDKO in `data/inflation/`.
- The long record splices ONS Table 22 (1950 to 1969) onto the UK HPI annual average and
  deflates it with long-run RPI.
- [OBR housing market forecasts](https://obr.uk/forecasts-in-depth/the-economy-forecast/housing-market/)
  and [OBR Working Paper No. 6](http://obr.uk/docs/dlm_uploads/WP06-final-v2.pdf).
- [Bank of England Independent Evaluation Office, Evaluating forecast performance (2015)](https://www.bankofengland.co.uk/-/media/boe/files/independent-evaluation-office/2015/evaluating-forecast-performance-november-2015.pdf).

## Parameters

Fitting uses one yearly value since 1997, ending in the latest available month. Series that
start later use their full history.

| Parameter | Prior | Reason |
| --- | --- | --- |
| Mean real growth | 2.00% ± 2.00% | Between the OBR's current outlook, near 1% real income growth, and its 2014 model's 3.3% steady state |
| Persistence | 0.50 ± 0.25 | House price growth tends to carry over between years |
| Shock | 6.00% | Yearly house price growth typically swings by several points |

The shock prior carries the weight of four years of data. For blended series the persistence
prior has a spread of 0.20. The priors in the table were set before validation and were not
tuned to it. The 15-year blend weight was chosen after a first look showed that a fixed 2-point
spread on the blended mean left every region mostly borrowed from its group.

Before fitting, 95% of prior draws give a mean of -3.04% to 7.33%, persistence of 0.11 to 0.84,
a shock of 3.16% to 10.27%, and one-year real growth of -13.48% to 16.89%.

## Worked examples

With a 2.00% mean, 0.50 persistence, and last year's real growth at 6.00%, this year's expected
real growth is 2.00% + 0.50 × 4.00% = 4.00%. With CPI at 2.00%, nominal growth is
1.04 × 1.02 - 1 = 6.08%, so a £300,000 home becomes £318,240.

A local series with 15 year-to-year changes gets about half of its fitted mean from its own
data. With 30 changes it gets about two thirds.

## Results on the December 2026 release

The United Kingdom fit uses 30 yearly values from October 1997 to October 2026.

| Parameter | Estimate | 90% interval |
| --- | --- | --- |
| Mean real growth | 2.31% | -0.37% to 4.94% |
| Persistence | 0.48 | 0.25 to 0.71 |
| Shock | 6.17% | 5.05% to 7.55% |

| Annualized real growth, p10 / p50 / p90 | Model | Since 1997 | Long record since 1950 |
| --- | --- | --- | --- |
| 1 year | -7.29% / 2.18% / 11.92% | -2.91% / 2.25% / 11.36% | -7.20% / 1.31% / 11.20% |
| 5 years | -4.18% / 2.39% / 8.55% | -2.12% / 1.76% / 10.92% | -3.44% / 1.88% / 8.73% |
| 10 years | -3.14% / 2.20% / 7.24% | -0.34% / 1.20% / 6.81% | -0.70% / 2.35% / 6.09% |

## Validation

The candidates were fixed before testing: the autoregression, and independent yearly draws as
the fallback if the autoregression does not beat the historical distribution. The rolling
backtest starts after 10 years and covers 20 yearly forecasts.

| Forecast | Score (CRPS, points) | One-year error (RMSE) |
| --- | --- | --- |
| Model | 2.64 | 5.67% |
| Historical distribution | 4.28 | 8.46% |
| Historical mean | 4.12 | 7.92% |
| Random walk | 3.99 | 6.62% |
| Synthetic fixed assumptions | 2.45 | 5.30% |

The Bank of England's one-year house price forecasts from 1998 to 2014 had errors only about
17% smaller than a random walk's, and the difference was not statistically significant. The
model's one-year error is 14% smaller than the random walk's here.

These checks pass: the prior check, parameter recovery, spread, largest yearly jump,
persistence, the 1-, 5-, and 10-year medians, the 1- and 5-year widths, the backtest against
the historical distribution, and 80% interval coverage (19 of 20). At 10 years, 11 of 11
overlapping windows fell inside the 80% interval, which is reported only.

No check fails. The following results are recorded as warnings:

- **Fixed assumptions (for information).** The model's score is 1.07 times that of the
  synthetic fixed assumptions. Those assumptions are invented examples that imply real growth
  near -1% with a narrow spread, which happens to match the backtest years. Real growth averaged
  9.70% a year from 1997 to 2006 and -0.13% from 2007 to 2026.
- **50% interval coverage (accepted limit).** 16 of 20 outcomes fell inside, against 6 to 14
  expected.
- **Spread across the forecast distribution (accepted limit).** Outcomes per fifth were 3, 5,
  9, 2, and 1. Forecasts trained on the boom and the 2008 crash were too wide for the calmer
  years since. Narrowing the range to fit those years would overfit.
- **10-year width.** The model's 10-year range is 10.4 points wide, against 7.2 since 1997 and
  6.8 in the long record.

Across the 12 possible starting months, with 2,000 backtest paths, the model beats the
historical distribution every time (0.59 to 0.68) and trails the fixed assumptions every time
(1.05 to 1.14). The 50% coverage result appears in three of those months.

Evidence strength is moderate. A fit with an accepted limit is capped at moderate.

Of the 69 blended series, 62 keep the autoregression and 7 property-type series that start in
2004 or 2005 fall back to independent draws. 35 of them fail at least one check, most often the
1-year width (20 series). Review these series before the engine or the Models area offers them.

## In the engine

`run_simulation` runs this process when `fits` holds a `house_prices.<area>.<property_type>` fit.
Without one it keeps the fixed assumptions. **Superseded:** every run now needs saved fits. See [Data-driven market run](default-market-run.md).

- The optional `mortgage.area` and `mortgage.property_type` settings choose the fit. When unset
  they are `K02000001` (United Kingdom) and `all`. If house price fits are given but none
  matches, the run stops with an error.
- Each path takes one set of fitted parameters and starts from the latest observed growth.
- A new real growth rate is drawn at the start of each simulation year and applied evenly across
  its months, combined with that month's simulated CPI.
- The home value starts at `mortgage.purchase_price_gbp` and follows this process for the whole
  run, before and after the remortgage. The fixed remortgage valuation and yearly growth draws
  are skipped.

## Expected effect

With this fit, simulated home values rise faster and spread more widely than under the synthetic
example. Over 10 years from the latest observed growth, the real value of a home has a p10 to
p90 range of 0.70x to 1.89x its starting value, with a median of 1.19x. The synthetic fixed
assumptions give 0.77x to 1.06x and a median of 0.91x. Runs without saved fits are unchanged.

## Limits

- It describes a plausible range. It is not a precise forecast, and one-year errors of about
  6 percentage points are typical.
- It is fitted on 30 years that include one boom and one crash, so its parameters are
  uncertain and its forecasts were too wide for recent years.
- Growth reverts to its mean, but the price level does not. Over 10 years the simulated range
  is wider than history.
- It models an area's average. A single home can move quite differently.
- It has no link to interest rates or incomes.
- Shocks are symmetric and constant in size.
- Blending assumes a local area resembles its broader group. The group includes the local area,
  so the blend slightly overstates the evidence.
- The long record before 1969 is a rough simple average, and the whole long record is deflated
  with RPI.
- The backtest has only 20 yearly forecasts, so small differences between models are noise.

## Reproducing

`uv run python -m household_planner.house_prices_model <folder outside the repository>` fits,
validates, and saves the United Kingdom fit with 4,000 draws and seed 2026. Add `--area` and
`--type` for another stored series. For another area, add `--hpi-file`, `--broader-group`,
`--release-date`, and `--version` with a downloaded UK HPI full file.
