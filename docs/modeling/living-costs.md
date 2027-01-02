# Living costs and rent growth

Status: accepted.

This note changes two spending rules. Living costs vary around a level that follows CPI, and
rent follows CPI. The rent rule replaces the constant rent in [Rent housing](rent-housing.md).

## Rule

### Living costs

When `living_growth` is left out, living costs on each path in month `m` are:

```text
level = living_monthly_gbp * cpi_index
cost  = max(living_floor_monthly_gbp, level + noise)
```

- `cpi_index` is the CPI accumulated on that path from the start of the simulation through
  month `m`, including month `m`. It is the same index discretionary spending uses.
- `noise` is a normal draw with mean 0 and standard deviation `living_noise_std_gbp`. Each
  month and path has its own independent draw. The draw keeps the existing source name
  `spending.living`, so scenarios share the same draws.
- The draw and the floor affect only that month. Next month starts again from the level.
- The noise and the floor stay in the pounds entered.

When `living_growth` is set, [Linked growth for pay and spending](linked-growth.md) applies
unchanged.

Before this rule, each month added the draw to the previous month's cost and applied the floor
to the result. The draws accumulated, and the floor kept pushing costs up, so average living
costs rose faster than CPI.

### Rent

Rent on each path in month `m` is `rent.monthly_gbp * cpi_index`, with the same index. Rent
rises or falls with CPI. It stops from the month a path buys a New home. Every other rule in
[Rent housing](rent-housing.md) is unchanged.

## Sources

- [ONS consumer price inflation, D7BT](https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/d7bt/mm23),
  version `MM23-D7BT-2026-12-16` in `data/inflation/`. The simulated CPI comes from the
  [inflation model](inflation.md).
- [ONS Price Index of Private Rents, UK: monthly price statistics](https://www.ons.gov.uk/economy/inflationandpriceindices/datasets/priceindexofprivaterentsukmonthlypricestatistics),
  release of 16 December 2026, Table 1, United Kingdom. This series is used only to check the
  choice of CPI. It is not stored or fitted.
- [GOV.UK guidance on rent increases](https://www.gov.uk/assured-periodic-tenancies-tenants/rent-increases),
  which says a landlord of an assured periodic tenancy in England can raise rent once a year.

From January 2015 to November 2026, UK private rents rose 55.39%, or 3.80% a year, and CPI
rose 45.52%, or 3.22% a year. In single years they differed more:

| 12 months to November | Private rents | CPI |
| --- | --- | --- |
| 2018 | 1.10% | 2.29% |
| 2022 | 5.52% | 10.66% |
| 2024 | 9.04% | 2.58% |
| 2026 | 3.59% | 3.58% |

CPI is a simple stand-in that keeps rent roughly constant in today's money. Independent monthly
noise is a design choice. Lasting changes in a household's spending are entered as a
[Spending change](spending-change.md).

## Parameters

No config keys are added.

| Key | Meaning |
| --- | --- |
| `spending.living_monthly_gbp` | Living costs in today's money, 0 or more |
| `spending.living_noise_std_gbp` | Standard deviation of each month's variation, in pounds, 0 or more |
| `spending.living_floor_monthly_gbp` | Lowest living cost in any month, in pounds, 0 or more |
| `spending.living_growth` | Optional growth setting that replaces the living-cost rule |
| `rent.monthly_gbp` | Rent in today's money, 0 or more |

## Worked examples

Figures are invented. CPI is 3% a year, spread evenly over the months, unless stated.

- **First month.** Living costs of £1,000.00 with no noise are £1,002.47 in month 0.
- **One year.** The same costs are £1,030.00 in month 11, when `cpi_index` is 1.03.
- **Noise does not carry over.** With `cpi_index` at 1.03 in two months and draws of +£80.00
  and −£50.00, costs are £1,110.00 and then £980.00.
- **Floor for one month.** With a level of £1,000.00 and a floor of £900.00, draws of −£150.00
  and then £0.00 give £900.00 and then £1,000.00.
- **No drift.** With no noise, or with a floor far below the level, average living costs
  divided by `cpi_index` equal the entered amount over 120 months.
- **Rent.** Rent of £1,400.00 is £1,403.45 in month 0, £1,442.00 in month 11, and £1,622.98 in
  month 59. The first 12 months cost £17,071.77.
- **Falling prices.** With CPI at −1% a year, rent of £1,400.00 is £1,386.00 in month 11.
- **Purchase.** A path that buys in month 24 pays no rent from month 24. A path that cannot buy
  keeps paying rent on the CPI index.

## Expected effect

### Living costs

Living costs fall on average, so wealth rises. The gain grows with the length of the run and
with the noise relative to the gap between living costs and the floor. Fewer futures run out
of cash or fail to buy a home. The width of the wealth range changes little. Scenarios that
share the same living costs move together, so the chance that one beats another barely moves.

On `configs/example_household.yaml`, living costs are £1,080.30, the floor is £700.00, and the
noise is £100.00. Under the old rule, average living costs in today's money reached about
£1,300 in month 59 and £1,440 in month 119. Under the new rule they stay near £1,080.

| Fits | Months | Median wealth, before | After | 10th–90th percentile width, before | After |
| --- | --- | --- | --- | --- | --- |
| Synthetic | 60 | £394,946 | £402,121 | £200,230 | £193,480 |
| Synthetic | 120 | £630,289 | £658,630 | £476,477 | £469,278 |
| UK | 60 | £407,615 | £414,784 | £231,585 | £226,063 |
| UK | 120 | £666,308 | £695,243 | £544,139 | £547,036 |

The table shows Offer A with income cap. Across all four scenarios, median wealth rises by
about £7,000–£7,500 after 60 months and £28,000–£30,000 after 120 months. With the synthetic
fits over 120 months, the share that could not buy falls from 2.97%–3.77% to 1.18%–1.60%, and
`low_cash_pct` falls from 0.06%–0.11% to 0.00%. The chance that Offer B with income cap beats
Offer A with income cap moves from 94.42% to 94.43%.

This changes `tests/golden_baseline.json`. A config with `living_growth` set, or with no noise
and a floor that never binds, is unchanged apart from rounding.

### Rent

Rent costs more whenever prices rise, so a renter's wealth falls and renting looks less
favourable against buying. At a steady 3% CPI, the extra rent on £1,400.00 a month totals
£6,636.33 over 60 months and £27,708.68 over 120 months in future pounds, before lost returns.

The example household with its mortgage replaced by £1,400.00 rent, Offer A with income cap,
UK fits, and the new living-cost rule:

| Months | Median wealth, constant rent | Rent following CPI |
| --- | --- | --- |
| 60 | £227,742 | £221,835 |
| 120 | £444,084 | £423,662 |

Over 120 months the share that could not buy rises from 38.70% to 48.16%. The rent rule alone
leaves the golden baseline unchanged, because the example household owns its home.

## Limits

- Independent noise averages out over a run. A household whose spending can shift for years
  has more uncertainty than this shows.
- A floor close to the level still raises average costs. With a £100.00 noise and a floor
  £50.00 below the level, the average is about £19.78 above the level. With the floor £200.00
  below, it is about £0.85.
- The noise and the floor do not grow with prices, so they matter less over long runs.
- Rent changes every month. Real tenancies usually change once a year or on moving.
- Rents can outpace or lag CPI for several years, and local rents differ from the UK average.
  There is no separate rent setting.
- Rent falls when CPI falls. Real rents rarely do.

## Reproducing

The worked examples use `cpi_index = 1.03 ** ((m + 1) / 12)`. The floor bias is
`noise * (z * Φ(z) + φ(z))`, where `z = (floor - level) / noise`.

The simulated figures use `configs/example_household.yaml` and `configs/example_market.yaml`
with 10,000 paths, seed 2026, the estate charge off, and NumPy 2.5.5. Synthetic fits are
`app/models/example/fits` (`synthetic-1`). UK fits are `fits/uk`, whose CPI fit uses
`MM23-D7BT-2026-12-16`. The golden baseline uses 50,000 paths, so its figures will differ
slightly. The rent history compares the January 2015 and November 2026 index values, 142
months apart.
