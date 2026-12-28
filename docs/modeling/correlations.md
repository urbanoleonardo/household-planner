# Correlations between drivers

Status: accepted.

## Rule

**Correlated shocks.** Each driver's yearly shock is the part of its move over a year that its
own model does not expect. Shocks of seven drivers in the same year are drawn together from a
multivariate normal distribution with a fitted correlation matrix:

| Driver | Shock |
| --- | --- |
| CPI | CPI inflation beyond its expected value |
| Bank Rate | Bank Rate beyond its expected value, after its response to CPI |
| Mortgage spread | The 75% LTV spread beyond its expected value |
| House prices | Real UK house price growth beyond its expected value |
| Equity | The year's developed-market log return in USD beyond its mean |
| Bond yield | The 10-year gilt yield beyond its expected value, after its response to Bank Rate |
| USD/GBP | The year's log change in pounds per dollar |

The correlation matrix is fitted in closed form with a normal-inverse-Wishart update on the
standardized yearly shocks. The prior treats the shocks as independent.

**Monthly drivers.** Equity, the bond yield, and USD/GBP move monthly. Each month's shock is
`yearly shock / √12` plus a monthly deviation whose average over the year is removed. Each
monthly shock then has unit variance and is independent of other months, and the year's twelve
shocks add up to the yearly shock times √12. The monthly deviations of these three drivers share
the same correlations, so they also move together within a month.

**Bond yield.** The 10-year gilt yield reverts toward a level that moves with Bank Rate:

`level = mean + pass_through * (Bank Rate - 3%)`

`next yield = level + persistence * (yield - level) + shock`

The yield is fitted yearly with a normal-inverse-gamma update and stepped monthly toward that
year's level. Bond returns keep the existing rule: one month of the starting yield minus the
duration times the change in yield.

## Sources

The overlapping histories of the existing models, one observation per year from October 1997 to
October 2026:

- ONS CPI D7BT in `data/inflation/`.
- Bank of England IUDBEDR and IUMBV34 in `data/interest_rates/`.
- UK House Price Index for the United Kingdom in `data/house_prices/`.
- Bank of England IUDMNZC in `data/investment/`.
- Developed-market equity from the Kenneth French data library and Bank of England XUDLUSS,
  downloaded locally as described in [the investment note](investment.md).
- The long record of bond returns from the Jordà-Schularick-Taylor Macrohistory Database R6.

The energy score is the multivariate form of CRPS
([Gneiting and Raftery, 2007](https://doi.org/10.1198/016214506000001437)).

## Parameters

| Model | Prior |
| --- | --- |
| Correlations | Independent shocks, with the weight of 4 years |
| Bond yield | Mean 4.00% ± 1.50%, persistence 0.85 ± 0.10, shock 1.00%, as for the unlinked gilt yield |
| Bank Rate response | 0.10 ± 0.10 in the same year, with long-run pass-through between 0 and 1 |

Before fitting, 95% of correlations lie between -0.71 and 0.71, and 95% of pass-throughs
between 0.04 and 0.97.

## Worked examples

- **Correlated shocks.** With a correlation of 0.6, a first shock of 1 and an independent second
  draw of 0 give a second shock of 0.6.
- **Monthly shocks.** A yearly shock of 1 with no monthly deviations gives 1 / √12 = 0.29 in
  each month.
- **Bond yield.** With a 4.00% mean, 0.5 pass-through, and 0.8 persistence, Bank Rate at 5.00%
  sets the level to 5.00%. A yield of 4.00% is then expected to reach 4.20% a year later.

## Results on the December 2026 data

The fit uses 29 yearly shocks. Evidence is moderate. Fitted correlations are posterior medians
with 90% ranges.

| Drivers | Observed | Fitted |
| --- | --- | --- |
| CPI and Bank Rate | -0.13 | -0.11 (-0.38 to 0.17) |
| CPI and mortgage spread | 0.42 | 0.37 (0.12 to 0.59) |
| CPI and house prices | -0.35 | -0.31 (-0.53 to -0.05) |
| CPI and equity | -0.30 | -0.27 (-0.51 to 0.00) |
| CPI and bond yield | 0.61 | 0.54 (0.32 to 0.71) |
| CPI and USD/GBP | 0.36 | 0.32 (0.05 to 0.54) |
| Bank Rate and mortgage spread | -0.72 | -0.64 (-0.78 to -0.45) |
| Bank Rate and house prices | 0.13 | 0.11 (-0.16 to 0.38) |
| Bank Rate and equity | 0.07 | 0.06 (-0.21 to 0.33) |
| Bank Rate and bond yield | 0.07 | 0.06 (-0.22 to 0.33) |
| Bank Rate and USD/GBP | -0.15 | -0.14 (-0.41 to 0.14) |
| Mortgage spread and house prices | -0.08 | -0.07 (-0.34 to 0.21) |
| Mortgage spread and equity | -0.18 | -0.16 (-0.42 to 0.12) |
| Mortgage spread and bond yield | 0.30 | 0.27 (-0.02 to 0.50) |
| Mortgage spread and USD/GBP | 0.27 | 0.24 (-0.04 to 0.49) |
| House prices and equity | 0.37 | 0.34 (0.06 to 0.56) |
| House prices and bond yield | -0.11 | -0.09 (-0.36 to 0.18) |
| House prices and USD/GBP | -0.40 | -0.35 (-0.57 to -0.08) |
| Equity and bond yield | -0.00 | -0.01 (-0.27 to 0.27) |
| Equity and USD/GBP | -0.64 | -0.57 (-0.73 to -0.35) |
| Bond yield and USD/GBP | 0.02 | 0.01 (-0.27 to 0.29) |

| Bond yield parameter | Median (90% range) |
| --- | --- |
| Mean at 3% Bank Rate | 3.64% (2.72% to 4.52%) |
| Persistence | 0.79 (0.70 to 0.88) |
| Shock | 0.69% (0.58% to 0.86%) |
| Pass-through | 0.58 (0.23 to 0.90) |

## Validation

No blocking check fails.

- **Shock correlations.** All 21 simulated correlations have the observed sign and are within
  0.3 of it. The largest gap is 0.09.
- **Parameter recovery.** A known correlation of 0.50 is recovered inside its 90% interval.
- **Joint score.** Rolling backtests refit every model on earlier years only and score 20 yearly
  forecasts of the seven drivers together at 1 and 5 years. The energy score is 0.66 times that
  of resampled historical years. It is 1.005 times that of the same models with independent
  shocks, so the correlations do not improve these forecasts.
- **Drivers themselves.** 17 of 21 correlations between the yearly drivers match history. The
  misses are CPI and Bank Rate (-0.05 observed, 0.15 simulated) and three pairs near zero. With
  independent shocks, 11 of 21 match.
- **Bonds.** The forecast score is 0.65 times that of the historical distribution and 0.94 times
  that of the unlinked gilt yield on the same years. Spread, persistence, monthly
  autocorrelation, and the 1- and 5-year ranges pass. The largest monthly move and fat tails
  carry the accepted limit of the investment models. The 10-year median and width warn.

- **Each driver.** The simulated-history checks of each driver's own model are rerun on
  histories simulated together. CPI, Bank Rate, and house prices pass all of them. Equity and
  USD/GBP pass apart from their accepted fat-tail limits. The mortgage rate passes its spread
  and persistence checks.
- **Largest yearly mortgage rate jump.** This is an accepted limit, saved as a warning. The
  observed 4.70-point rise to October 2022 lies above the 1.61 to 4.10 points seen in 95% of
  simulated histories. Bank Rate and mortgage spread shocks usually offset each other, so
  correlating them shrinks the largest simulated jumps. With independent shocks the range is
  2.35 to 5.51 points. The standard deviation of yearly mortgage rate changes is 1.13 points
  in the correlated model and 1.09 observed, against 1.55 with independent shocks. The
  2022 rise is the one year in which both rose sharply, and the next largest yearly change is
  1.51 points. Sampled in January to September, the largest jump is 2.25 to 3.50 points.

| Annualized bond return, p10 / p50 / p90 | Model | Since 1997 |
| --- | --- | --- |
| 1 year | -5.20% / 3.22% / 11.71% | -4.35% / 4.06% / 11.20% |
| 5 years | -0.86% / 3.54% / 6.81% | -3.42% / 4.53% / 7.10% |
| 10 years | 0.24% / 3.58% / 5.85% | -0.24% / 5.10% / 6.06% |

## In the engine

`run_simulation` uses this model when `fits` holds `driver_correlations` beside the inflation,
investment, house price, and interest rate fits. Without it, each process keeps its own
independent shocks and bonds keep the unlinked gilt yield.

- Each path takes one correlation matrix and one set of bond yield parameters.
- The seven drivers' shocks are drawn together for each simulation year. Other drivers keep
  their own shocks.
- Developed-market equity leads the equity shocks, and the other equity index follows it
  through the existing equity correlation.
- Every house price series uses the correlations fitted on the United Kingdom.
- The bond yield follows each year's Bank Rate. Its starting yield and duration come from the
  `bond_returns` fit.
- The shared macro shock is not drawn.
- The linked drivers need fits with normal shocks.

## Expected effect

Correlated shocks mostly narrow the range of outcomes. When equity falls, the dollar tends to
rise against the pound, which cushions unhedged equity in pounds. The mortgage spread tends to
widen when Bank Rate falls, which narrows the mortgage rate range. The linked bond yield gives
bond returns close to those of the unlinked yield.

On the first synthetic example scenario with the saved fits, 20,000 paths, 120 months, and seed
2026:

| Output | Without correlations | With correlations |
| --- | --- | --- |
| Year-10 wealth, p10 / p50 / p90 | £637k / £976k / £1,535k | £681k / £981k / £1,402k |
| 10-year ISA return a year | 0.59% / 8.20% / 16.46% | 2.62% / 8.28% / 14.29% |
| 10-year bond return a year | 4.10% / 5.30% / 6.50% | 4.12% / 5.33% / 6.54% |
| 75% LTV mortgage rate in year 10 | 1.23% / 4.18% / 7.63% | 1.65% / 4.15% / 7.11% |

Since 1997, the yearly volatility of developed-market equity was 18.06% in dollars and 14.17% in
pounds. Treating the two shocks as independent would imply 19.96%.

## Limits

- The correlations rest on 29 years and are uncertain. Many 90% ranges include zero.
- Correlations are constant over time and only link shocks in the same year. Delayed effects,
  such as house prices responding to earlier rate changes, are not modeled.
- Correlations near zero can change sign with a little more data.
- The RPI gaps, the savings spread, and the LTV premium keep independent shocks. The savings
  spread and LTV premium have too short a history to join.
- Monthly correlations between equity, the bond yield, and USD/GBP reuse the yearly values.
- The mortgage rate rarely jumps as far as it did in 2022, because Bank Rate and mortgage spread
  shocks usually offset each other.
- The bond yield's pass-through is uncertain, and its 10-year range from today's yield stays
  narrow.
- The backtest has 20 yearly forecasts.

## Reproducing

`uv run python -m household_planner.correlations <folder outside the repository> <local
investment data folder>` fits, validates, and saves `driver_correlations` with 4,000 draws, 500
backtest paths, and seed 2026. The matrix follows the order CPI, Bank Rate, mortgage spread,
house prices, developed-market equity, bond yield, and USD/GBP.
