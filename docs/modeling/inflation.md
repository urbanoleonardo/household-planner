# Inflation model

Status: accepted.

## Rule

CPI is a yearly autoregression. Next year's rate is the long-run mean plus a share of this
year's deviation from that mean plus a random shock:

`next = mean + persistence * (current - mean) + shock`

RPI is CPI plus a gap. Before the February 2030 reform the gap is an independent yearly draw.
After the reform the gap follows its own yearly autoregression, because the gap between CPIH
and CPI carries over from year to year.

Shocks are normal. Each fit is computed in closed form with a normal-inverse-gamma update and
produces draws of its parameters. Persistence is limited to between 0 and 0.9.

## Sources

- ONS consumer price indices in `data/inflation/`: D7BT (CPI), CHAW (RPI), L522 (CPIH), and
  CDKO (long-run RPI).
- [OBR on the RPI-CPI gap](https://obr.uk/box/the-long-run-difference-between-rpi-and-cpi-inflation/).
- [Bank of England forecast evaluation](https://www.bankofengland.co.uk/paper/2026/forecast-evaluation-report-january-2026).

## Parameters

Fitting uses one 12-month rate per year since 1997, ending in the latest available month.

| Series | Prior mean | Prior persistence | Prior shock |
| --- | --- | --- | --- |
| CPI | 2.00% ± 0.50% | 0.50 ± 0.25 | 1.50% |
| Gap before reform | 0.90% ± 0.30% | None | 1.00% |
| Gap after reform | 0.40% ± 0.30% | 0.50 ± 0.25 | 0.40% |

The shock prior carries the weight of four years of data. The priors were set before
validation and were not tuned to it. Because the mean is derived from the other parameters,
its implied prior is somewhat wider than the stated spread.

### Prior check

| Series | 95% of long-run means | 80% of yearly rates |
| --- | --- | --- |
| CPI | 0.74% to 3.33% | -0.19% to 4.22% |
| Gap before reform | 0.31% to 1.52% | -0.34% to 2.17% |
| Gap after reform | -0.44% to 1.21% | -0.25% to 1.06% |

The check passes when the yearly range lies within -5% to 10% for CPI and -5% to 5% for a gap.

## Worked example

With a 2.50% mean, 0.45 persistence, and last year's CPI at 4.00%, this year's expected CPI is
2.50% + 0.45 × 1.50% = 3.175%. Adding a 0.90-point gap gives RPI of 4.075%, so a £150.00 charge
becomes £156.11.

## Results on the December 2026 release

| Series | Mean | Persistence | Shock |
| --- | --- | --- | --- |
| CPI | 2.26% | 0.46 | 1.75% |
| Gap before reform | 0.95% | None | 0.94% |
| Gap after reform | 0.07% | 0.52 | 0.39% |

All validation checks pass, apart from 10-year coverage, which is reported as a warning only.
In a rolling backtest over 20 years, the forecast score (CRPS,
averaged over 1 and 5 years) is 1.08 points, against 1.22 for the historical distribution, 1.19
for the historical mean, 1.25 for a random walk, and 1.09 for the synthetic fixed assumptions.

Outcomes fall across the five fifths of the 1-year forecast distribution as 5, 4, 3, 2, and 6,
with no strong U, hump, or slope. Eight of 11 overlapping 10-year windows fall inside the 80%
interval. Those windows cover only about two separate decades.

Evidence strength is moderate because the 30 yearly rates give 29 year-to-year changes.

| Annualized CPI, p10 / p50 / p90 | Model | Since 1997 | RPI since 1950 |
| --- | --- | --- | --- |
| 1 year | -0.41% / 2.28% / 4.81% | 0.72% / 2.07% / 4.33% | 1.53% / 3.93% / 11.71% |
| 5 years | 0.43% / 2.24% / 3.97% | 1.27% / 2.24% / 4.41% | 2.38% / 3.67% / 11.95% |
| 10 years | 0.84% / 2.22% / 3.69% | 1.76% / 2.37% / 3.05% | 2.66% / 3.97% / 11.62% |

## Normal or fat-tailed shocks

A Student-t version fitted in PyMC was compared with the normal version. It is kept only if its
forecast score is at least 5% better and it fails no more checks.

| | Normal | Student-t |
| --- | --- | --- |
| Forecast score | 1.075 | 1.083 |
| Outcomes inside the 50% interval | 7 of 20 | 5 of 20 |
| Outcomes inside the 80% interval | 13 of 20 | 13 of 20 |

The Student-t fit passed its sampler checks (R-hat 1.001, effective sample size 1,947, no
divergences). The normal version is kept.

## In the engine

`run_simulation` runs this process when `fits` holds the `cpi`, `rpi_gap_pre_reform`, and
`rpi_gap_post_reform` fits. Without them it keeps the fixed assumptions. **Superseded:** every run now needs saved fits. See [Data-driven market run](default-market-run.md).

- Each path takes one set of fitted parameters and starts from the latest observed value.
- A new rate is drawn at the start of each simulation year and applied evenly across its
  months. Fitted CPI is not clipped.
- Monthly RPI changes after February 2030 use the post-reform gap, so the trailing 12-month RPI
  phases in and is fully post-reform from February 2031.
- `Inflation.rpi` holds the monthly and trailing 12-month RPI. The estate charge does not use
  it yet.

## Expected effect

With this fit, the range of simulated inflation widens. On the synthetic example, the fixed
assumptions give a 10-year CPI range of 1.94% to 2.84%, against 0.84% to 3.69% here. Runs
without saved fits are unchanged.

## Limits

- It describes a plausible range. It is not a precise forecast, and one-year errors of about
  2 percentage points are typical for any inflation forecast.
- It is fitted on 30 years of data, so its parameters are uncertain.
- Shocks are symmetric. Real UK inflation has had more upward spikes, so about 14% of
  simulated years fall below 0%, while none of the 30 observed years did.
- It assumes the period since 1997 is representative. It does not cover a 1970s-style regime.
- The gap after the reform is learned from history, which ran near zero, below the OBR's
  0.4-point long-run expectation.
- The gap is independent of CPI.
- The backtest has only 20 yearly forecasts, so small differences between models are noise.
  The synthetic fixed assumptions score almost as well.

## Reproducing

`uv run python -m household_planner.inflation_model <folder outside the repository>` fits,
validates, and saves the three fits with 4,000 draws and seed 2026. Add `--compare-fat-tails`
with the `calibration` extra to repeat the comparison.
