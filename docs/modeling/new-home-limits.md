# New home price growth and lending limits

Status: accepted.

This note amends [New home purchase](new-home.md) and the New home section of
[Amounts for future events](future-amounts.md). A price entered in today's money follows house
prices, and two limits cap the new loan. All other purchase rules are unchanged.

## Rule

### Price

Each path keeps a house price index that starts at 1 and compounds the run's monthly nominal
house price growth. That growth combines real house price growth and CPI, as the
[House price model](house-prices.md) describes. A supplied house price path, such as a stress
case, feeds the same index.

With `amount_basis: today`, the price in month `m` is `price_gbp * index`, where the index
includes month `m`. The home being sold is valued after that same month's growth, so the two
prices move exactly together. With `amount_basis: start_month`, the price is used as entered.

- An owner follows the series of the current home's area and property type. A renter follows
  the United Kingdom series for all properties. The bought home already grows on that series.
- The payment limit, moving fees, extra savings kept aside, and the emergency-fund target keep
  following CPI.
- Property transaction tax is charged on the grown price.
- Wherever the app compares the price with a budget, it uses the same index.

### Lending limits

The new loan on each path is at most the smallest of:

1. the loan the payment limit repays over the term, at the rate for its loan-to-value band;
2. `max_loan_to_income * household gross income`;
3. `max_ltv * price`.

Both limits apply inside the existing search over loan-to-value bands, so a capped loan takes
the rate of the band it falls in. A smaller loan means a larger deposit. A path that cannot pay
the deposit, fees, and tax while keeping its reserve stays put, as before.

Household gross income is the sum of the annual base salaries of every job active in that
month, after that month's raises and before pension contributions and salary sacrifice. It is
measured on each path in that month's money. Bonuses, share awards, and sign-on pay are left
out. Parental leave does not reduce it. A job paused by a job-loss stress case is not active. A household with no active job has no income and can
borrow nothing unless the income limit is off.

### Budget checks

A budget check applies the same limits. The largest loan is the smaller of the median loan the
payment limit supports and the median income limit. The budget is the highest price `P` for
which

```text
min(largest_loan, max_ltv * P) + usable_savings >= P + moving_fees + transaction_tax(P)
```

Usable savings, fees, and rates are the same medians as before. If no positive price works, the
budget is 0.

The limits apply only to the new loan. Remortgaging an existing loan is unchanged. The rule
adds no random draws.

## Sources

- [House price model](house-prices.md) and the UK HPI and CPI series in `data/`.
- [PRA PS19/26 and FCA PS26/20, High loan to income lending](https://www.bankofengland.co.uk/prudential-regulation/publication/2026/october/high-loan-to-income-lending-policy-statement)
  and [PRA SS2/26](https://www.bankofengland.co.uk/prudential-regulation/publication/2026/october/high-loan-to-income-lending-supervisory-statement),
  October 2026. A high loan-to-income mortgage is one at or above 4.5 times the borrower's
  income, or joint income. The Financial Policy Committee aims to keep such loans to 15% of new
  lending across the market. This is a market-wide limit, and some borrowers get more.
- [HM Treasury, 2025 Mortgage Guarantee Scheme](https://www.gov.uk/government/publications/2025-mortgage-guarantee-scheme),
  which supports 91%–95% loan-to-value mortgages for first-time buyers and home movers with
  deposits as small as 5%.

Using base salary alone is a cautious simplification. Lenders differ in how much bonus and
share income they count.

## Parameters

Two optional keys on the `new_home` event:

| Key | Meaning | Allowed | If left out |
| --- | --- | --- | --- |
| `max_loan_to_income` | Largest loan as a multiple of household gross income | Above 0, or `null` for no limit | `4.5` |
| `max_ltv` | Largest loan as a share of the price | Above 0 and at most 1 | `0.95` |

A value outside these ranges is rejected with an error that names the scenario, the event, and
the key. `max_loan_to_income: null` with `max_ltv: 1.0` restores the earlier borrowing rule.

```yaml
config:
  price_gbp: 400000.0
  amount_basis: today
  max_loan_to_income: 4.5
  max_ltv: 0.95
```

## Worked examples

Figures are invented. Loan examples use a 300-month term and a 4.50% rate in every band, with
amounts already in that month's money.

- **Price growth.** CPI is 3% and real house price growth is 2% a year. In month 59 the index
  is `(1.03 * 1.02) ** 5 = 1.2799`. A £400,000.00 price is £511,972.90, and a current home
  worth £300,000.00 is £383,979.68. A £2,500.00 payment limit follows CPI to £2,891.06,
  because the CPI factor in month 59 holds 59 months of growth.
- **Falling prices.** With CPI at 3% and real growth at −10%, a £400,000.00 price is
  £370,800.00 in month 11.
- **Start-month basis.** With `amount_basis: start_month`, the price stays £400,000.00.
- **Income limit.** The price is £400,000.00 and the payment limit is £2,000.00, which supports
  £359,820.64. Two salaries of £35,000.00 and £25,000.00 allow £270,000.00. The loan is
  £270,000.00, the deposit £130,000.00, and the payment £1,500.75.
- **Loan-to-value limit.** The price is £300,000.00, the payment limit £2,000.00, and income
  £100,000.00. The loan is £285,000.00, the deposit £15,000.00, and the payment £1,584.12.
- **Payment limit.** The price is £400,000.00, the payment limit £1,500.00, and income
  £100,000.00. The loan is £269,865.48, as before.
- **No income.** With no active job the loan is £0.00 and the deposit is the whole price.
- **Budget, income limit.** With the £2,000.00 payment limit, income of £60,000.00, usable
  savings of £60,000.00, and fees of £5,000.00, the budget is £319,047.62. Without the limits
  it was £404,591.09.
- **Budget, loan-to-value limit.** With usable savings of £20,000.00 instead, the budget is
  £250,000.00: a £237,500.00 loan and £20,000.00 of savings cover the price, £5,000.00 of fees,
  and £2,500.00 of tax. Without the limits it was £366,495.85.

## Expected effect

**Price.** The UK fit has long-run real growth of about 2.31% a year, starting from −2.49%, so
the typical price is close to the CPI-based price in the first year and higher after that. The
spread of prices is much wider. For an owner, the sold home offsets part of that movement. For
a renter, nothing offsets it, so more futures usually fail to buy. Wealth can move either way,
because a purchase costs selling costs, fees, and tax up front and changes later exposure to
house prices.

**Limits.** The limits only reduce borrowing. They have no effect when the payment limit is
already the tightest constraint. When they bind, deposits rise, budgets fall, and more futures
fail to buy. They matter most for one-earner households, small deposits, and generous payment
limits.

Offer A with income cap in `configs/example_household.yaml`, buying in month 108 of 120:

| Fits | Rule | Median price | Price, 10th–90th percentile | Could not buy | Median wealth | Wealth, 10th–90th percentile |
| --- | --- | --- | --- | --- | --- | --- |
| Synthetic | Before | £417,566 | £375,294–£465,006 | 1.58% | £658,630 | £464,558–£933,836 |
| Synthetic | After | £472,175 | £331,762–£647,161 | 0.90% | £657,726 | £468,726–£921,640 |
| UK | Before | £413,946 | £367,084–£469,951 | 2.27% | £695,243 | £465,750–£1,012,786 |
| UK | After | £484,734 | £304,970–£733,971 | 1.92% | £693,581 | £472,082–£998,625 |

Across the four scenarios with the synthetic fits, median wealth falls by about £700–£1,000,
the wealth range narrows by about 4%, and the share that could not buy falls to 0.60%–0.91%.
The limits do not bind there: median income of about £101,700 allows about £458,000, far above
what the £1,013 payment limit supports. Budgets are unchanged. `tests/golden_baseline.json`
changes through the price rule.

Variants of the same scenario with the UK fits show larger effects:

| Variant | Could not buy, before | After | Budget, before | After | Median wealth, before | After |
| --- | --- | --- | --- | --- | --- | --- |
| Purchase in month 36 | 59.11% | 74.46% | £343,809 | £343,809 | £395,809 | £402,918 |
| £550,000 home, £3,000 payment limit, month 36 | 15.84% | 93.32% | £702,024 | £536,531 | £359,400 | £413,476 |
| Renter, £250,000 home, £1,800 payment limit, month 12 | 16.02% | 98.95% | £321,819 | £196,191 | £254,504 | £221,847 |
| One-earner renter, £250,000 home, month 36 | 57.81% | 97.66% | £292,577 | £179,223 | £132,900 | £130,728 |

## Limits

- The new home follows the same series as the current home. A move to another area or type of
  home is not modelled, and two single homes do not move in perfect step.
- The index includes the purchase month's growth, one month more than the CPI factor used for
  other amounts.
- 4.5 times income is applied as a hard cap. Some lenders offer more, especially to higher
  earners. A few lenders offer loans above 95%.
- Leaving out bonuses and share awards understates borrowing for households paid that way. A
  higher `max_loan_to_income` can approximate that.
- The loan is still the largest allowed. The household does not choose a smaller loan to reach
  a cheaper band.
- There is no lender affordability test beyond the payment limit, and no check of other debts.
- The budget combines medians, so it can differ from the median of per-path budgets.
- The defaults are UK conventions. Another country would need its own defaults.

## Reproducing

The worked examples use the repayment formulas in `tax_and_mortgage.py` and UK stamp duty for
a home mover. The first budget solves `325,000 = P + 2,500 + 0.05 * (P - 250,000)`.

The simulated figures use `configs/example_household.yaml` and `configs/example_market.yaml`
with 10,000 paths, seed 2026, the estate charge off, and NumPy 2.5.5. Synthetic fits are
`app/models/example/fits` (`synthetic-1`). UK fits are `fits/uk`, with house prices from
`UKHPI-2026-10` and CPI from `MM23-D7BT-2026-12-16`. Both columns use living costs that vary
around the CPI level without accumulating, rent that follows CPI, and unpaid shortfalls carried
forward. Later changes to tax, childcare support, or pension valuation will shift these levels.

Each variant runs 60 months with no earlier checks:

- The renter replaces the mortgage with £1,400.00 rent and sets `contingency_gbp` to 0.
- The one-earner renter pays £900.00 rent, has no partner job, starts with £40,000.00 cash,
  has no discretionary spending, and sets a £1,500.00 payment limit and `contingency_gbp` of 0.
