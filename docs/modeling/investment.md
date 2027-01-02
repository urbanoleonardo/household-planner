# Investment models

Status: accepted.

## Rule

**Equity.** Each month's log return of an index is independent and normal around a long-run
mean. The mean is anchored on the long history of many countries. Indices are fitted together,
so their shocks are correlated. Returns are in the index's own currency.

**Bonds.** A month's bond return is one month of the starting yield minus the bond's duration
times the change in yield:

`return = yield / 12 - duration * (next yield - yield)`

The yield is a mean-reverting 10-year gilt yield, fitted yearly and stepped monthly. With the
`driver_correlations` fit, it instead reverts toward a level that moves with Bank Rate, as
described in [the correlations note](correlations.md). `bond_returns` accepts any yield path.

**Exchange rate.** The value of one US dollar in pounds is a random walk with no trend. Each
month's log change is normal around zero.

**Conversion and fees.** A foreign return in the home currency is
`(1 + foreign return) * (1 + change in the home value of the foreign currency) - 1`. A fund's
annual fee is then subtracted month by month.

All fits are closed-form conjugate Bayesian updates and produce parameter draws. Saved draws
are annual decimals: `mean` is the yearly log return or the long-run yield, and `shock_scale`
is the yearly volatility.

## Sources

| Series | Source | Period used | Licence |
| --- | --- | --- | --- |
| US large-cap equity, a proxy for an S&P 500 fund | [Kenneth French data library](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html), largest 30% of US stocks by size, value-weighted | 1990-07 to 2026-10 | Copyright Fama and French; downloaded locally |
| Developed-market equity | Kenneth French data library, developed markets in USD | 1990-07 to 2026-10 | Copyright Fama and French; downloaded locally |
| 10-year gilt yield | Bank of England IUDMNZC, in `data/investment/` | 1990-01 to 2026-11 | Open Government Licence v3.0 |
| USD/GBP | Bank of England XUDLUSS | 1990-01 to 2026-11 | Third-party content; downloaded locally |
| Long record | [Jordà-Schularick-Taylor Macrohistory Database](https://www.macrohistory.net/database/) R6 | 1950 to 2020 | CC BY-NC-SA 4.0; downloaded locally |

## Parameters

| Model | Prior mean | Prior shock | Other |
| --- | --- | --- | --- |
| Equity | Anchor ± 2.00% | 15.00%, weight of 24 months | Prior correlation 0.7 between indices |
| Gilt yield | 4.00% ± 1.50% | 1.00%, weight of 4 years | Yearly persistence 0.85 ± 0.10, at most 0.98; duration 8 years |
| USD/GBP | 0, fixed | 9.00%, weight of 24 months | |

The equity anchor is the average real equity log return across 16 countries from 1950 to 1989,
plus 2% inflation. It is 7.86% a year. Stopping in 1989 keeps the anchor separate from the
fitting data and available at every backtest date.

Before fitting, the priors imply these ranges:

| Model | Mean, 95% | Shock, 95% | One year, p10 / p50 / p90 |
| --- | --- | --- | --- |
| Equity | 4.04% to 11.72% | 11.38% to 19.67% | Return -10.75% / 8.15% / 30.41% |
| Gilt yield | -0.66% to 8.34% | 0.52% to 1.73% | Yield 1.73% / 4.02% / 6.30% |
| USD/GBP | 0 | 6.80% to 11.92% | Change -11.51% / -0.31% / 11.59% |

## Worked examples

- **Equity.** With a 6.00% mean, 12.00% volatility, and a one-standard-deviation shock, the
  month's return is exp(0.06 / 12 + 0.12 / √12) - 1 = 4.04%.
- **Bonds.** With a 4.00% yield rising to 4.50% and a duration of 8, the month's return is
  0.33% - 8 × 0.50% = -3.67%.
- **Conversion.** A 10.00% US return while the dollar falls 5.00% against the pound is
  1.10 × 0.95 - 1 = 4.50% in pounds.
- **Fees.** A 0.12% annual fee costs about 0.01% a month.

## Results on the December 2026 data

Posterior medians and 90% ranges:

| Driver | Mean | Shock | Other |
| --- | --- | --- | --- |
| US large-cap equity | 8.86% (6.36% to 11.38%) | 14.80% (14.03% to 15.69%) | |
| Developed equity | 7.91% (5.37% to 10.49%) | 15.09% (14.29% to 15.96%) | Correlation with US large-cap 0.90 |
| Gilt yield | 3.55% (1.92% to 4.72%) | 0.77% (0.65% to 0.93%) | Persistence 0.85; starts at 5.17% |
| USD/GBP | 0 | 8.99% (8.52% to 9.50%) | Starts at £0.77 per dollar |

Annualized returns, p10 / p50 / p90:

| Driver | Years | Model | Since 1990 | Long record | Model against long record |
| --- | --- | --- | --- | --- | --- |
| US large-cap | 1 | -10.08% / 9.45% / 31.79% | -11.46% / 14.60% / 31.14% | -20.68% / 8.38% / 36.15% | -11.85% / 7.31% / 29.21% |
| US large-cap | 5 | 0.28% / 9.16% / 18.97% | -0.70% / 12.42% / 19.86% | -5.89% / 6.09% / 19.98% | -1.68% / 7.02% / 16.64% |
| US large-cap | 10 | 2.69% / 9.15% / 16.21% | 2.94% / 9.87% / 15.29% | -2.93% / 6.41% / 13.33% | 0.67% / 7.01% / 13.93% |
| Developed | 1 | -11.10% / 8.32% / 32.51% | -12.10% / 12.99% / 27.75% | -20.68% / 8.38% / 36.15% | -12.85% / 6.20% / 29.91% |
| Developed | 5 | -0.85% / 8.53% / 18.59% | 0.08% / 9.60% / 15.08% | -5.89% / 6.09% / 19.98% | -2.79% / 6.40% / 16.26% |
| Developed | 10 | 1.41% / 8.45% / 15.60% | 4.41% / 8.18% / 11.33% | -2.93% / 6.41% / 13.33% | -0.58% / 6.33% / 13.33% |
| Bonds | 1 | -5.13% / 5.14% / 17.34% | -3.77% / 5.51% / 17.66% | -8.10% / 2.22% / 13.66% | -6.99% / 3.08% / 15.04% |
| Bonds | 5 | -0.71% / 4.58% / 12.00% | -3.15% / 5.34% / 11.75% | -3.65% / 2.68% / 8.78% | -2.66% / 2.53% / 9.81% |
| Bonds | 10 | 0.55% / 4.30% / 9.44% | -0.02% / 5.54% / 9.84% | -3.04% / 3.19% / 8.06% | -1.42% / 2.25% / 7.30% |
| USD/GBP | 1 | -10.89% / 0.11% / 12.39% | -9.01% / 0.06% / 12.18% | -12.58% / 0.00% / 12.74% | Same as model |
| USD/GBP | 5 | -5.07% / -0.06% / 5.12% | -3.50% / 1.03% / 4.64% | -5.49% / 0.03% / 6.04% | Same as model |
| USD/GBP | 10 | -3.59% / -0.05% / 3.64% | -1.70% / 1.18% / 3.07% | -3.32% / 0.07% / 3.68% | Same as model |

The long record for equity and bonds is after inflation, and the model is compared with it
after removing 2% inflation. The bond ranges start from yields seen since 1990.

Evidence is moderate for both equity indices, bonds, and USD/GBP. Each has over 30 years of
data, but each also has an accepted limit, which counts as a failed check for evidence strength.
US large-cap equity also stands in for the S&P 500.

## Validation

Rolling backtests fit on earlier data only and score 26 yearly forecasts. The forecast score
(CRPS, averaged over 1 and 5 years, in percentage points) is lower when better.

| Driver | Model | Historical distribution | Historical mean | Fixed assumptions |
| --- | --- | --- | --- | --- |
| US large-cap | 6.83 | 7.23 | 7.24 | 7.14 |
| Developed | 6.80 | 7.15 | 7.18 | 7.06 |
| Bonds | 2.19 | 4.21 | 4.20 | 3.29 |
| USD/GBP | 3.53 | 3.69 | 3.69 | 4.78 |

The fixed assumptions are the synthetic ISA return for equity, the synthetic pension return for
bonds, and an unchanged exchange rate. They are reported for information only. The gains are
small for equity and the exchange rate, as expected: the historical average is hard to beat for
equity returns ([Welch and Goyal, 2008](https://doi.org/10.1093/rfs/hhm014)), and a random walk
is hard to beat for exchange rates
([Meese and Rogoff, 1983](https://doi.org/10.1016/0022-1996(83)90017-X)). For bonds the realistic
benchmark is a random-walk yield, which scores 2.21, almost level with the model.

No blocking check fails.

- **Equity medians** are judged after inflation against the long record, within 3 points at 5
  years and 1.5 points at 10 years. US large-cap is 0.93 and 0.61 points away, and developed
  equity 0.31 and 0.08 points. This supersedes the earlier rule of 1.5 points against history
  since 1990, which was tighter than the noise in 36 years of equity returns. The 1-year median
  and the comparison since 1990 are reported for information. Recent yearly returns are skewed,
  so their median sits above their average: the US large-cap average compound return since 1990
  is 11.12%, while its 1-year median is 14.60%.
- **Accepted limits** are saved as warnings: the largest monthly move and fat tails on every
  driver, and the spread across the forecast distribution for US large-cap equity. Bond kurtosis
  of 3.00 is treated as the same limit, since it passes only by chance.
- **10-year checks** other than the equity median only warn. Of 17 overlapping 10-year windows,
  the 80% interval holds 14 for US large-cap, 17 for developed, 10 for bonds, and 15 for USD/GBP.
  These are reported only.

## Changes after the first validation run

Two choices changed after the first validation run. Both are kept for reasons that do not
depend on passing a check.

- **Prior correlation between equity indices, from 0 to 0.7.** A prior of 0 assumes broad equity
  indices move independently. From 1950 to 1989, before the fitting data, US equity returns had
  a correlation of 0.64 with the average of the other Macrohistory countries and 0.68 with the
  average of all of them. The fitted correlation is 0.90, against 0.87 with a prior of 0 and
  0.92 observed. Both priors pass the correlation check.
- **Bond ranges start from yields seen since 1990.** Each historical window starts at the yield
  of its time, and a bond's return depends on its starting yield. Starting simulated paths from
  the same set of yields compares like with like. Starting from the long-run yield instead gives
  -5.20% / 3.37% / 12.47% at 1 year, -0.52% / 3.35% / 7.29% at 5 years, and
  0.56% / 3.37% / 6.06% at 10 years, which would fail the 1- and 5-year medians and the 5-year
  width.

## Normal or fat-tailed shocks

A Student-t version with the same variance was compared for equity and the exchange rate. It is
kept only if its forecast score is at least 5% better and it fails no more checks.

| Driver | Normal | Student-t |
| --- | --- | --- |
| US large-cap | 6.832 | 6.820 |
| Developed | 6.804 | 6.815 |
| USD/GBP | 3.534 | 3.542 |

The Student-t versions pass the largest-move and fat-tail checks and the US large-cap forecast
spread, with nearly the same forecast score. The normal versions are kept.

## In the engine

`run_simulation` runs these processes when `fits` holds the `equity_us_large_cap`,
`equity_developed`, `equity_correlation`, `bond_returns`, and `usd_gbp` fits. Without them it
keeps the fixed assumptions. **Superseded:** every run now needs saved fits. See [Data-driven market run](default-market-run.md).

- Each path takes one set of fitted parameters. The three equity fits share one joint draw.
- The ISA's mix is `starting_balances.isa_mix`, and each member's pension mix is
  `pension_mix`. Each holding names an index, its weight, an optional `annual_fee`, and whether
  it is `hedged`. Weights add up to 1 and are rebalanced monthly.
- Equity indices are in USD and bonds in GBP. Unhedged equity holdings are converted to pounds
  with that month's change in USD/GBP. A hedged holding keeps the foreign return. The fee is
  then subtracted.
- Accounts that hold the same index share its draws. Child savings follow the ISA's return.
  The shared macro shock does not move these returns.
- RSUs grow with an equity index from the start of the job, chosen by `rsu_index`. They are
  valued at the start of the vesting month. The job's `usd_to_gbp` is the rate at the start of
  the simulation and moves with the simulated USD/GBP. `rsu_company_std` optionally adds
  yearly company-specific variation and is off by default.

When no mix is set, these defaults apply, unhedged and with no fees:

| Account | Default |
| --- | --- |
| ISA | 100% developed-market equity |
| Pension | 70% developed-market equity and 30% bonds |
| RSUs | 100% developed-market equity |

The ISA's fixed assumption is equity-like and RSUs are shares, so both default to equity.
Pensions default to a 70/30 mix, which is steadier and closer to the fixed pension assumption.
Set each account's mix to its actual holdings where they are known.

## Expected effect

With these fits, the 10-year range of equity returns narrows. The synthetic ISA assumption gives
-6.70% / 5.88% / 19.45% a year over 10 years. US large-cap equity converted to pounds gives
1.22% / 9.42% / 17.94%, before fees. Accounts that share an index now move together. Runs
without saved fits are unchanged.

## Limits

- The models describe plausible ranges. They do not forecast the next year.
- US large-cap equity stands in for the S&P 500, whose own history is licensed.
- **Accepted limit:** shocks are normal and symmetric, so extreme months, crashes in a single
  month, and clusters of volatile months are understated for equity, bonds, and USD/GBP.
- **Accepted limit:** US large-cap outcomes leaned above the forecast center during a strong
  period for US stocks. Outcomes by fifth of the forecast are 4, 0, 9, 9, and 4, while both
  coverage checks pass.
- The equity anchor depends on the 1950 to 1989 record and a 2% inflation assumption.
- Bond returns are derived from one gilt yield with a fixed duration. They leave out credit
  risk, the shape of the yield curve, and convexity.
- From today's 5.17% yield, the bond model's 10-year range is 4.10% / 5.29% / 6.46% a year. Mean
  reversion makes long bond ranges from a single starting yield narrow. The
  [yield linked to Bank Rate](correlations.md) gives a similar range. Yields can go slightly
  below zero, in
  about 0.2% of months simulated from today's yield and about 1% in the validation simulations.
- Equity, bonds, and the exchange rate are independent of each other unless the
  [correlations between drivers](correlations.md) are in use. In history, developed equity and the dollar's value in pounds have a
  monthly correlation of about -0.40.
- The backtest has 26 yearly forecasts, so differences of a few percent are noise.
- A currency-hedged holding keeps the foreign return and leaves out the interest-rate
  difference between the two currencies.
- RSUs grow with a total-return index, which includes dividends.
- The default mixes charge no fees.

## Reproducing

`uv run python -m household_planner.investment_model <fits folder> <data folder> --download`
downloads the local series, fits and validates the models, and saves five fits with 4,000 draws
and seed 2026. Both folders must be outside the repository. Backtests use 2,000 paths. The
command writes the provenance of the local series to `provenance.yaml` in the data folder.

Both equity fits are in USD. The correlation matrix follows the order of its data sources, and
the same draw index across the three equity fits is one joint draw.
