# Home equity

Status: accepted.

Accepted on 30 December 2026. The accepted rule counts home equity in total wealth: the
home's market value minus the mortgage still owed. Accessible savings stay a separate line.
Wealth by person splits that equity equally among the adults. Children get no share.

## Rule

Home wealth is equity: the home's market value minus the mortgage still owed. It is not the
full house value.

Total wealth is accessible savings, plus pensions, plus that equity. Accessible savings stay
their own line. Equity stays separate from cash. A month is covered from cash and accessible
savings. Equity is not spent to cover a month. **Superseded:** pensions are now reported after an effective tax rate. See [Tax on pensions in later life](pension-tax.md). **Superseded:** total wealth now also subtracts the unpaid balance. See [Unpaid shortfalls](unpaid-shortfalls.md).

- A household that owns a home counts equity from the first month. Equity is the simulated
  home value at the end of the month, minus the mortgage balance still owed at the end of
  that month.
- Equity can be negative when the mortgage is larger than the home's value. It is not floored
  at zero.
- A rent start owns no home. It adds zero home equity. Total wealth on a rent start is still
  accessible savings plus pensions. **Superseded:** in part: a rent start that buys a New home counts
  that home's equity. See [New home purchase](new-home.md). **Superseded:** total wealth now also subtracts the unpaid balance. See [Unpaid shortfalls](unpaid-shortfalls.md).
- Results stay in the money basis the app already uses. Total wealth, accessible savings,
  pensions, and home equity are in today's money: the nominal amount divided by that month's
  cumulative CPI. Home value, the mortgage balance, and the mortgage payment stay in future
  pounds, as the monthly Home group already shows them.
- Child savings stay outside total wealth.
- Wealth by person splits home equity equally among the adults. Children get no share. Each
  adult's wealth is that adult's pension, an equal share of accessible savings, and an equal
  share of home equity, in today's money. A rent start adds zero equity to each adult.
  Negative equity is shared the same way. **Superseded** in part: when a rent start buys a
  New home, each adult gets an equal share of that home's equity. See
  [New home purchase](new-home.md). **Superseded:** pensions are now reported after an effective tax rate. See [Tax on pensions in later life](pension-tax.md). **Superseded:** each adult's wealth now also subtracts an equal share of the unpaid balance. See [Unpaid shortfalls](unpaid-shortfalls.md).

A later purchase or sale is not part of this rule. New home still reports a budget. It does
not buy a home, sell a home, or change selling costs. Rent, market models, and the savings-draw
rule are unchanged. A mortgage payment smaller than the interest still leaves the balance
unchanged. That shortfall is left for later work and is not added to the loan by this rule.

**Superseded:** a New home now buys a home and sells the current one, as [New home purchase](new-home.md) describes. Unpaid interest
is now added to the balance, as [Mortgage interest shortfall](mortgage-interest-shortfall.md) describes.

## Sources

- The decision that home wealth is equity, that total wealth includes that equity, and that
  accessible savings stay a separate line because equity is not cash.
- The decision that wealth by person splits home equity equally among the adults, and that
  children get no share.
- The current home path: a mortgage start holds a simulated home value and a mortgage balance.
  A rent start holds neither. See [Rent housing](rent-housing.md) and
  [House price model](house-prices.md).
- The results already convert accessible savings and pensions to today's money by dividing by
  cumulative CPI. Home equity in total wealth uses the same conversion.
- Household balance sheets usually list the dwelling at market value, the mortgage as a debt,
  and equity as the difference. The Office for National Statistics measures net property
  wealth as the value of properties minus mortgage debt. The OECD defines household wealth as
  assets after deducting liabilities, at current market prices.

This rule is an accounting choice of the simulator. It is not a tax rule and it is not fitted
to house-price data.

## Parameters

| Input | Meaning |
| --- | --- |
| Home value | Simulated market value of the home the household owns. |
| Mortgage balance | Amount still owed on that home. |
| Owns home | Whether the household owns a home. False on a rent start. |
| Cumulative CPI | Price index used to show today's money. |

No new config field is added. Equity uses the home value and mortgage the run already holds.

## Worked examples

Figures are invented except where they follow the synthetic example in
`configs/example_household.yaml`. That example starts with a home bought for £272,566.00, a
balance of £175,655.00, a rate of 4.04%, 300 months left, and a payment of £931.06.

### Mortgage month

In month 0, without a saved house-price fit, the home value is still £272,566.00.

- Interest is £175,655.00 × 4.04% / 12 = £591.37.
- Principal is £931.06 − £591.37 = £339.69.
- The balance after the month is £175,315.31.
- Home equity is £272,566.00 − £175,315.31 = £97,250.69 in future pounds.
- Today's money divides that equity by the month's cumulative CPI. On the synthetic example
  with the synthetic fit set, 50,000 paths, 120 months, and seed 2026, the median equity in
  month 0 is £97,347.
- Total wealth is accessible savings plus pensions plus that equity, all in today's money. **Superseded:** total wealth now also subtracts the unpaid balance. See [Unpaid shortfalls](unpaid-shortfalls.md).
- Accessible savings stay the liquid pots. They do not include the £97,250.69.

The full house value is not added. Adding £272,566.00 would count the unpaid mortgage as
wealth.

On a two-adult household, each adult's share of that month-0 equity is half of the equity in
today's money. Each adult's wealth is that adult's pension, half of accessible savings, and
that half share of equity. The two adults' wealth figures are separate medians, so they need
not add up to household total wealth.

### Negative equity

A home worth £300,000.00 with £320,000.00 still owed has equity of −£20,000.00. Total wealth
falls by that amount. The household still cannot spend the home to cover the month. On a
two-adult household, each adult's share of that equity is −£10,000.00 before today's-money
conversion.

### Rent month

A rent start with rent of £1,400.00 has no home value and no mortgage. Home equity is £0.
Total wealth is accessible savings plus pensions, the same sum as before this rule. Each
adult's wealth is that adult's pension plus an equal share of accessible savings. The equity
share is £0.

### Equity is not spent

Cash is £50.00, the ISA holds £20.00, and spending exceeds income by £200.00. Cash and the
ISA cover £70.00. The unpaid remainder is handled by the existing cash and savings-draw
rules. Home value, the mortgage balance, and home equity stay unchanged. Equity does not
become cash. **Superseded:** the unpaid remainder is now carried as a balance and lowers total wealth. See [Unpaid shortfalls](unpaid-shortfalls.md).

## Expected effect

On a mortgage household, reported total wealth rises by home equity in today's money.
Accessible savings, pensions, cash stress, remortgage results, and next-home budgets stay on
today's path. A rent household's reported wealth does not change.

The rise is large. Ending equity is not a constant added to every future, so the median of
total wealth is not the old median plus the median of equity. The gaps between the example
scenarios move because equity and the rest of wealth are jointly distributed, even though
those scenarios share the same home path.

On the synthetic example with the synthetic fit set, 50,000 paths, 120 months, seed 2026, the
estate charge off, and NumPy 2.5.5, median ending equity is £212,445 on every scenario. Median
total wealth moves as follows. Every other recorded golden field stays unchanged.

| Scenario | `end_wealth_p10` | `end_wealth_p50` | `end_wealth_p90` |
| --- | --- | --- | --- |
| Offer A with income cap | 296984 → 470129 | 458403 → 680320 | 688290 → 961548 |
| Offer A without income cap | 277350 → 450008 | 433814 → 655848 | 657866 → 931972 |
| Offer B with income cap | 307261 → 480942 | 468962 → 691179 | 698842 → 970943 |
| Offer B without income cap | 290616 → 463965 | 448162 → 670501 | 672241 → 944978 |

Gaps against Offer A with income cap:

| Scenario | Field | Before | After |
| --- | --- | --- | --- |
| Offer A without income cap | `end_wealth_p10` | -19634 | -20121 |
| Offer A without income cap | `end_wealth_p50` | -24589 | -24472 |
| Offer A without income cap | `end_wealth_p90` | -30424 | -29576 |
| Offer B with income cap | `end_wealth_p10` | 10277 | 10813 |
| Offer B with income cap | `end_wealth_p50` | 10559 | 10859 |
| Offer B with income cap | `end_wealth_p90` | 10552 | 9395 |
| Offer B without income cap | `end_wealth_p10` | -6368 | -6164 |
| Offer B without income cap | `end_wealth_p50` | -10241 | -9819 |
| Offer B without income cap | `end_wealth_p90` | -16049 | -16570 |

Every other gap stays at its recorded value.

**Superseded:** `tests/golden_baseline.json` now holds later figures, recorded after [New home purchase](new-home.md) was built.

## Limits

- Equity is not cash. It is not drawn when cash cannot cover a month.
- The New home budget still floors usable equity at zero. That budget check is separate from
  reported wealth. **Superseded:** net sale proceeds in the budget can now be negative. See [New home purchase](new-home.md).
- New home still reports a budget. It does not buy or sell a home. **Superseded:** a New home now buys
  and sells. See [New home purchase](new-home.md).
- Wealth by person splits home equity equally among the adults. It does not give children a
  share.
- A remaining mortgage at term end stays in place, as [Mortgage payoff](mortgage-payoff.md)
  describes. A payment smaller than the interest is unchanged. **Superseded:** for that payment: unpaid
  interest is now added to the balance. See [Mortgage interest shortfall](mortgage-interest-shortfall.md).
- Home value and the mortgage in the monthly Home group stay in future pounds. Home equity in
  the Wealth group is in today's money.
- Earlier notes that described total wealth as accessible savings plus pensions recorded the
  reporting rule of those changes. This note is the rule for home equity in total wealth.

## Reproducing

The mortgage month follows from the synthetic example's balance, rate, and payment, with the
monthly interest share of the annual rate. The repayment payment of £931.06 matches that
balance, rate, and 300-month term. No historical data is used.

A run of `configs/example_household.yaml` and `configs/example_market.yaml` with the synthetic
fit set, 50,000 paths, 120 months, seed 2026, the estate charge off, and NumPy 2.5.5 should
match `tests/golden_baseline.json`. A rent run is checked against zero home equity, not against
that baseline.
