# Stress cases

Status: accepted.

Accepted on 30 December 2026. The accepted rule places four named stress cases beside the
wealth range: a 2008-style crash, 2022-style inflation, job loss, and a Bank of England
stress path. Each case stays separate from the Monte Carlo 10th percentile.

## Rule

Four named stress cases sit beside the Monte Carlo wealth range. Each case is a separate run
of the same household, scenarios, simulation period, path count, and seed. Each case uses the
same data-driven market mode as the quoted range. A stress case is not the 10th percentile,
and it does not replace Pessimistic.

The quoted range and the stress cases use saved fits for inflation, investment returns, house
prices, interest rates, and the correlations between those drivers. Uncertainty comes from
those fits. Fixed uncertainty values are not used. A missing or incomplete required fit blocks
the quoted range, and the stress cases are not run in its place.

Each case returns ending typical total wealth in today's money. Typical means the median
across simulated paths. Every returned wealth figure and every supplied market value is
finite. A case that cannot produce a finite result is not quoted.

The ordinary Monte Carlo run is unchanged. The cases do not enter the 10th, 50th, or 90th
percentile of that run.

| Case | What changes |
| --- | --- |
| 2008-style crash | Supplied market paths that apply the October 2007 to September 2010 changes. |
| 2022-style inflation | Supplied market paths that apply the January 2022 to December 2023 changes. |
| Job loss | Every current job is removed from month 0. Market paths stay on the ordinary run. **Superseded:** see [Temporary job loss](temporary-job-loss.md). |
| Bank of England stress path | Supplied market paths from the 2025 Bank Capital Stress Test. |

The cases are not combined. A market case does not end jobs. Job loss does not apply a crash
or inflation path. A scenario that already contains a New job keeps that event. **Superseded:** job loss now pauses the highest-paid job held in month 0, including a New job, for six months. See [Temporary job loss](temporary-job-loss.md).

### Market cases

A market case supplies a path for each driver below. It does not fit a new crisis model, and
it does not redraw those drivers from the fitted distributions.

The historical cases apply observed changes from a reference month. The reference month is
September 2007 for the 2008-style crash and December 2021 for 2022-style inflation. Simulation
month 0 uses the first month after that reference month.

- **Rates and yields.** Bank Rate, the 75% loan-to-value mortgage rate, the cash ISA rate when
  that series exists, and the 10-year gilt yield each start from the run's own starting value.
  Each later month adds the historical change since the reference month. A rate is floored at
  0%.
- **Inflation.** CPI is the historical 12-month rate of the matching historical month. RPI is
  the historical monthly change of that month.
- **House prices.** Monthly nominal growth is the change in the United Kingdom average price
  for all properties.
- **Equity.** Each equity index uses that month's historical return in the index's own
  currency. Developed-market equity and US large-cap equity keep their own series.
- **Exchange rate.** USD/GBP uses the historical monthly change in pounds per dollar, applied
  to the run's starting rate.

The 2008-style window is 36 months, October 2007 to September 2010. The cash ISA series starts
in January 2011, so that case does not supply the savings rate. The savings rate follows the
supplied Bank Rate and the fitted savings spread.

The 2022-style window is 24 months, January 2022 to December 2023. That case supplies the cash
ISA rate as well as the mortgage rate.

The Bank of England case uses the published quarterly path of the 2025 Bank Capital Stress
Test. The scenario starts at the end of 2024 and runs for 20 quarters, which is 60 simulation
months. Quarterly values are turned into months as follows.

- Bank Rate and the 10-year gilt yield hold the quarter's published change from the end-2024
  starting level, added to the run's starting value, and floored at 0%.
- CPI is the four-quarter change in the published CPI index, held for the three months of that
  quarter. Monthly RPI is the monthly rate implied by that CPI rate plus the fitted RPI gap of
  the ordinary run: `(1 + CPI + gap) ** (1 / 12) - 1`. The supplied `rpi` path uses that
  monthly change.
- House prices and equity prices use the published index. The three monthly changes in a
  quarter compound to that quarter's change.
- UK equity prices supply developed-market equity. US equity prices supply US large-cap
  equity.
- The published sterling-dollar index stays at 100, so USD/GBP stays at the run's starting
  rate.

The published scenario includes a rise in unemployment. This case does not apply that rise.
Job loss is the separate household case.

A market case supplies these drivers for the whole simulation:

`cpi`, `rpi`, `bank_rate`, `reference_mortgage_rate` where the case defines it, `savings_rate`
where the case defines it, `gilt_yield`, `house_prices_nominal`, `equity_developed`,
`equity_us_large_cap`, and `usd_to_gbp`.

The loan-to-value premium still applies on top of the reference mortgage rate. After the
stress window, each supplied driver follows the month-by-month median path of the same
household's ordinary data-driven run. If the simulation is shorter than the window, the case
uses only the months the simulation needs.

Drivers the case does not supply stay on the ordinary fitted process of that run.

### Job loss

**Superseded:** job loss now pauses the highest-paid job held in month 0, including a New job, for six months. See [Temporary job loss](temporary-job-loss.md).

Job loss removes every current job from the starting setup. A current job starts at month 0,
and a job's end must be after its start, so the case removes the job rather than setting its
end to month 0. The removed job is absent from the first month, so it pays nothing in the
simulation. The case does not add a New job, a return-to-work date, or unemployment benefit.
The simulator has no unemployment benefit.

A member with no current job is unchanged. A New job already written in a scenario still
starts and ends as that scenario says. Spending, housing, savings, and the market mode stay
as in the ordinary run.

A later scenario can add a New job if the household wants to show a return to work. That
scenario is separate from this stress case.

## Sources

- ONS CPI D7BT and RPI CHAW in `data/inflation/`, versions `MM23-D7BT-2026-12-16` and
  `MM23-CHAW-2026-12-16`.
- Bank of England Bank Rate IUDBEDR, version `BoE-IUDBEDR-2026-12-01`, 2-year fixed mortgage
  rate at 75% loan-to-value IUMBV34, version `BoE-IUMBV34-2026-12-07`, and cash ISA rate
  IUMB6VL, version `BoE-IUMB6VL-2026-12-07`, in `data/interest_rates/`.
- Bank of England 10-year gilt yield IUDMNZC, version `BoE-IUDMNZC-2026-12-17`, in
  `data/investment/`.
- HM Land Registry UK House Price Index monthly average price for the United Kingdom, all
  properties, from the October 2026 full file. **Superseded:** any monthly release is accepted. See [Temporary job loss](temporary-job-loss.md). That monthly file is downloaded for the path
  and is not stored in the repository. The stored `data/house_prices/uk_hpi.csv` holds October
  prices only.
- Kenneth French developed-market returns, and US large-cap returns from the value-weighted
  Hi 30 series in the first monthly table of Portfolios Formed on ME, plus Bank of England
  XUDLUSS, downloaded outside the repository. The investment loader reads that first monthly
  table. XUDLUSS is published as US dollars per pound and is converted to pounds per dollar.
  The French files used here were created from the October 2026 data. Those investment series
  are not stored in the repository.
- [Bank of England, key elements of the 2025 Bank Capital Stress Test](https://www.bankofengland.co.uk/stress-testing/2025/key-elements-bank-capital),
  published 24 March 2025, and the
  [variable paths](https://www.bankofengland.co.uk/-/media/boe/files/stress-testing/2025/variable-paths-for-the-2025-bank-capital-stress-test)
  workbook for that test. The Bank states that the scenario is a severe tail risk for banks,
  not a forecast.
- Current jobs and their optional end are defined in the starting setup. A job is active from
  its start month up to, but not including, its end month.

## Parameters

| Input | Value |
| --- | --- |
| Cases | 2008-style crash, 2022-style inflation, job loss, Bank of England stress path |
| Market mode | The same complete saved-fit set as the quoted range |
| Path count and seed | The same as the quoted range. The engine defaults are 50,000 paths and seed 2026 |
| Reported figure | Ending typical total wealth, in today's money |
| 2008 reference month | September 2007 |
| 2008 window | October 2007 to September 2010, 36 months |
| 2022 reference month | December 2021 |
| 2022 window | January 2022 to December 2023, 24 months |
| Bank of England start | End-2024 published levels, indexed at 100 for prices |
| Bank of England window | 20 quarters, 60 months |
| Job loss | Every current job is removed. **Superseded:** see [Temporary job loss](temporary-job-loss.md). |
| Rate floor | 0% |

No new config field is added by this note. The cases are named runs beside the range.

### Landmark moves in the source windows

These figures describe the source paths. A household run applies the changes to its own
starting levels, so the stressed rates are not the historical levels themselves.

| Move | 2008-style | 2022-style | Bank of England path |
| --- | --- | --- | --- |
| Bank Rate | 5.75% in September 2007 to 0.50% in March 2009, a fall of 5.25 points | 0.25% in December 2021 to 5.25% in December 2023, a rise of 5.00 points | 4.85% at end-2024 to a peak of 8.00%, a rise of 3.15 points |
| 75% mortgage rate | 6.05% to 3.98% by March 2009, a fall of 2.07 points | 1.57% to 5.99% in October 2022, a rise of 4.42 points | Not published. Bank Rate plus the fitted spread |
| 10-year gilt yield | 4.95% to 3.30% by March 2009 | 0.98% to 4.10% in September 2022 | 4.32% to a peak of 6.41%, a rise of 2.09 points |
| CPI, 12-month | 5.13% in September 2008 | 11.09% in October 2022 | 10.00% at the end of the first scenario year |
| UK average house price | £175,052 in September 2007 to £142,278 in March 2009, a fall of 18.72% | £245,189 in December 2021 to £256,177 in December 2023, a rise of 4.48%. CPI rose 14.86% over those two years | Index 100 to a trough of 72, a fall of 28.00% |
| Developed equity in pounds | Trough of 31.39% below September 2007, in February 2009 | Trough of 11.92% below December 2021, in June 2022 | UK equity index 100 to 51.70, a fall of 48.30% |
| US large-cap equity in dollars, value-weighted Hi 30 | Trough of 48.74% from October 2007 to February 2009 | 2022 calendar return of −19.44% | US equity index 100 to 43.40, a fall of 56.60% |

The Bank of England key-elements note rounds the UK equity fall to 48% and the US equity fall
to 57%. The path uses the workbook levels.

## Worked examples

Figures are invented except where they follow the synthetic example in
`configs/example_household.yaml` or the source series named above. Rates are percentages with
2 decimals.

### 2008-style Bank Rate

The run starts with Bank Rate at 4.00%. September 2007 Bank Rate was 5.75%, and March 2009
Bank Rate was 0.50%, a fall of 5.25 points. The stressed Bank Rate in the matching month is
4.00% − 5.25% = −1.25%, which the floor raises to 0.00%. The case does not set Bank Rate to
the historical 0.50%.

### 2008-style house price

The synthetic example starts with a home bought for £272,566.00. From September 2007 to March
2009 the UK average price fell from £175,052.00 to £142,278.00. The stressed home value at
that point is £272,566.00 × 142,278.00 / 175,052.00 = £221,535.00, before the loan-to-value
and equity accounting of the run. CPI rose from 81.90 to 85.80 over the same span, so the
real fall is 22.42%.

### 2008-style equity in pounds

From October 2007 to February 2009 the developed-market return in dollars reached a trough of
52.00%. Pounds per dollar rose over the same span, from 0.4908 in September 2007 to 0.7015 in
February 2009. The sterling return reached a trough of 31.39%. The case supplies the dollar
return and the exchange-rate change separately, so an unhedged holding feels both moves.

### 2022-style inflation and mortgage rate

The month that matches October 2022 supplies CPI of 11.09% and a monthly RPI change of 2.47%.
That monthly change is the CHAW index rising from 347.60 in September 2022 to 356.20 in
October 2022. December 2021 CPI was 5.40%. A run that starts with CPI at 2.00% still receives
11.09% in that stress month, because the case supplies the historical inflation rate itself.

The same case supplies the mortgage-rate change. December 2021's 75% rate was 1.57%, and
October 2022's rate was 5.99%, a rise of 4.42 points. A run that starts with a 4.50%
reference mortgage rate has a stressed reference rate of 4.50% + 4.42% = 8.92% in that month,
before the loan-to-value premium.

UK average prices were higher in December 2023 than in December 2021, by 4.48%. CPI rose
14.86%, so the real house price fell by 9.03%. Today's-money wealth uses CPI, so a nominal
rise in the home can still lower wealth in today's money.

### Bank of England house prices and Bank Rate

The published house-price index falls from 100 at end-2024 to 72 at the trough. A home worth
£272,566.00 at the start of the case is worth £272,566.00 × 72 / 100 = £196,247.52 at that
trough, before recovery later in the published path.

Bank Rate rises from 4.85% to 8.00%, a rise of 3.15 points. A run that starts at 4.00% has a
stressed Bank Rate of 7.15% at that peak. The case does not set Bank Rate to 8.00% unless the
run itself starts at 4.85%.

CPI inflation reaches 10.00% at the end of the first scenario year. With a fitted RPI gap of
0.90%, the 12-month RPI rate is 10.90%, and the supplied monthly RPI change is
`(1.1090) ** (1 / 12) - 1` = 0.87%. The published sterling-dollar index stays at 100, so the
exchange rate stays at the run's starting value.

### Job loss on the synthetic example

**Superseded:** job loss now pauses the highest-paid job held in month 0, including a New job, for six months. See [Temporary job loss](temporary-job-loss.md).

The synthetic example has one current job, held by the partner, with a base salary of
£40,911.00. Job loss removes that current job. From the first month the job pays no salary,
no bonus, and no pension contribution. No benefit replaces that pay. The primary member has
no current job. Offer A is a New job in the scenario, so it still starts at month 0. A
household whose only pay is a current job loses that pay for the rest of the run.

### Separate from the 10th percentile

An ordinary run reports Typical, Pessimistic, and Optimistic ending wealth. Pessimistic is the
10th percentile of that Monte Carlo run. A stress case reports one further typical figure for
its own run. If the ordinary 10th percentile is £500,000.00 and the 2008-style case ends at
£420,000.00, both figures are shown. The £420,000.00 figure is not relabeled as Pessimistic.

## Expected effect

Each case is expected to lower ending typical total wealth relative to the same scenario's
ordinary typical result.

- **2008-style crash.** Equity and house prices fall, which lowers pensions, investments, and
  home equity. Bank Rate and mortgage rates also fall, so a mortgage payment can ease after
  the loan reprices. That offset is smaller than the fall in Bank Rate, because the historical
  mortgage rate fell by less. Savings rates fall. The sterling value of unhedged foreign
  equity falls by less than the dollar return, because the pound weakened.
- **2022-style inflation.** CPI rises well above a typical fitted year, which lowers wealth in
  today's money. Mortgage rates and gilt yields rise, so mortgage payments rise and bond
  prices fall. Nominal house prices finish the two-year window higher, while real house prices
  fall. Cash ISA rates rise, which helps cash relative to the 2008-style case.
- **Job loss.** Pay from current jobs stops. Accessible savings are drawn if cash cannot cover
  the month, under the existing savings-draw rule. A household with no current job has the
  same pay as the ordinary run, apart from any New job the scenario already contains. **Superseded:** job loss now pauses the highest-paid job held in month 0, including a New job, for six months. See [Temporary job loss](temporary-job-loss.md).
- **Bank of England stress path.** Inflation, Bank Rate, gilt yields, house prices, and equity
  prices all move against the household in the first years. Mortgage payments rise with Bank
  Rate. The published path later recovers part of the equity and house-price fall and lowers
  Bank Rate. The case still ends the 60-month window with house prices below the start.

The size depends on the household. A homeowner with a large mortgage and invested pensions
moves more in the market cases than a renter with little invested wealth. A household whose
pay is entirely current jobs moves more in job loss than the synthetic example, which still
has a scenario New job. **Superseded:** job loss now pauses the highest-paid job held in month 0, including a New job, for six months. See [Temporary job loss](temporary-job-loss.md). This note does not quote a pound change in ending wealth, because the
cases are not yet run.

The ordinary range, including its 10th percentile, stays the Monte Carlo result. The golden
baseline is unchanged by this note.

## Limits

- A stress case is one constructed path, or one household change. It is not a probability, and
  it is not the 10th percentile.
- The historical cases repeat one past window. They do not say that window will happen again,
  and they do not cover every feature of 2008 or 2022.
- Applying historical rate changes to today's starting rates can hit the 0% floor. The floor
  changes the size of the cut.
- The 2008-style case has no cash ISA history, so savings follow Bank Rate and the fitted
  spread. In 2008, mortgage rates fell by less than Bank Rate. Supplying the historical
  mortgage-rate change keeps that gap.
- House prices are the UK average. A single home can move differently. The monthly path uses
  a downloaded UK HPI full file, not the October-only file stored in the repository.
- Equity and exchange-rate history are downloaded outside the repository. A missing download
  blocks the market cases in the same way a missing fit blocks the range.
- The Bank of England path is a bank stress scenario, not a household forecast. It holds the
  sterling-dollar index flat. It does not publish a household mortgage rate, so the mortgage
  rate follows the stressed Bank Rate and the fitted spread. Its unemployment rise is not
  applied.
- UK equity prices stand in for developed-market equity. Developed-market returns are not the
  FTSE All-Share.
- After a stress window, splicing the ordinary median path can jump if that median differs
  from the stressed level.
- Job loss pays no benefit and does not cut spending. It ends current jobs only. A scenario
  New job can still pay. The synthetic example is in that position. **Superseded:** job loss now pauses the highest-paid job held in month 0, including a New job, for six months. See [Temporary job loss](temporary-job-loss.md).
- Rent follows CPI, as [Living costs and rent growth](living-costs.md) describes. Tax thresholds stay as the country rules set them.
- The cases use one country, the United Kingdom, matching the accepted UK models.
- Fitted shocks understate some extreme months. These cases are the separate check for a few
  named stresses. They do not refit the models.

## Reproducing

Recompute the landmark figures from the series and versions named above.

1. CPI 12-month rates are the index in that month divided by the index 12 months earlier,
   minus 1. Supplied `rpi` is the monthly CHAW change from the previous month.
2. Bank Rate, the 75% mortgage rate, the cash ISA rate, and the gilt yield are the published
   monthly values. A historical case uses the change from the reference month.
3. House-price growth uses the UK HPI full-file average price for the United Kingdom, all
   properties. Download that file outside the repository.
4. Developed-market returns are the French market excess return plus the risk-free rate, in
   percent, divided by 100. US large-cap returns are the value-weighted Hi 30 series in the
   first monthly table, divided by 100. Download both files outside the repository. The
   October 2007 to February 2009 value-weighted trough is 48.74%, and the 2022 calendar return
   is −19.44%.
5. Pounds per dollar are 1 divided by the last XUDLUSS observation of each month. The
   investment loader drops an incomplete latest month.
6. Bank of England quarterly levels are the published 2025 Bank Capital Stress Test workbook.
   Price indices start at 100 in the fourth quarter of 2024. Bank Rate starts at 4.85%. The
   10-year gilt yield starts at 4.32%.

A household result for a case needs the ordinary data-driven run of that household, with the
same period, path count, and seed, and a complete saved-fit set kept outside the repository.
This note does not change the engine, so those household results are not yet produced. The
synthetic golden baseline continues to match `tests/golden_baseline.json`.
