# Unpaid shortfalls

Status: accepted.

This note extends [Savings drawdown](savings-drawdown.md) and amends the funds available in
[New home purchase](new-home.md). Spending that savings cannot cover is carried forward as an
unpaid balance. Before this rule it was dropped.

## Rule

Each path keeps one unpaid balance in pounds. It starts at 0 and earns no interest.

Each month, settlement works out the month's surplus as income minus outflows. Outflows are
the mortgage payment, rent, bills, living and discretionary spending, spending items, child
costs, one-off costs, and any fixed transfers paid that month.

1. **Fixed transfers.** Transfers into the remortgage pot and child savings are skipped in full
   on a path when the month starts with an unpaid balance, or when paying them would leave a
   shortfall that cash, the savings pots, and the ISA cannot cover. They resume in the first
   month that starts with no balance. Skipped transfers are not made up later.
2. **Shortfall.** If outflows exceed income, cash pays first, then the savings pots, then the
   ISA, as before. Whatever remains is added to the unpaid balance. Cash stays at 0.
3. **Repayment.** If income exceeds outflows, the surplus repays the unpaid balance first, up
   to the whole balance. Only what is left fills the savings pots, then the emergency fund,
   then the ISA.

- The mortgage balance still falls by the full scheduled payment. An unpaid mortgage payment
  sits in the unpaid balance, so it is counted once.
- Spending continues at the entered amounts.
- Cash stress is marked as before.

### New home purchase

The unpaid balance is deducted from the funds available for a New home.

- In the purchase, funds are cash, the savings pots, and the ISA minus the unpaid balance. This
  applies both to covering a sale shortfall and to paying the deposit, fees, and tax while
  keeping the reserve.
- A path that buys repays the whole balance in the same step, from the same funds. A path that
  stays put keeps its balance.
- A budget check deducts the balance from usable savings on each path before taking the median.

### Wealth and results

Total wealth is accessible savings plus pensions plus home equity minus the unpaid balance.
Total wealth can be negative. The same subtraction applies to the summary, per-path, monthly,
and per-person results, so scenario comparisons include it. **Superseded:** pensions are now reported after an effective tax rate. See [Tax on pensions in later life](pension-tax.md).

- Accessible savings, pensions, and home equity are reported as before. Accessible savings do
  not go below 0.
- Wealth by person splits the unpaid balance equally among the adults, like savings and home
  equity.
- Results report the unpaid balance in today's money, divided by cumulative CPI like the other
  balances: its 10th, 50th, and 90th percentiles at the end and in each month, and its value
  on each path.
- Results also report the share of futures that had an unpaid balance in any month and the
  share that still have one at the end. A median balance of 0 can hide a minority of futures
  in difficulty.

The rule adds no random draws.

## Sources

- This is an accounting choice of the simulator. It is not fitted to data.
- [Savings drawdown](savings-drawdown.md) for the order in which savings are spent and filled,
  and [Home equity](home-equity.md) for total wealth and its split among adults, and [New home purchase](new-home.md) for the purchase test.
- [Bank of England series IUMODTL](https://www.bankofengland.co.uk/boeapps/database/),
  the interest rate on sterling overdrafts to households, 34.48% in November 2026. It is cited only to show
  the size of the interest this rule leaves out.

## Parameters

There are no new inputs. The interest rate on the unpaid balance is fixed at 0%.

## Worked examples

Figures are invented. Returns and inflation are zero unless stated.

- **Shortfall carried.** Cash is £0.00, the savings pots are empty, and the ISA holds £100.00.
  Spending exceeds income by £500.00. The ISA pays £100.00 and the unpaid balance becomes
  £400.00.
- **Accumulation.** With no savings and outflows £500.00 above income for 12 months, the
  balance is £6,000.00.
- **Two spending levels.** Two households with no savings each have £2,000.00 income. One
  spends £2,500.00 and the other £3,000.00 a month. After 12 months their balances are
  £6,000.00 and £12,000.00, so the second has £6,000.00 less wealth.
- **Partial repayment.** The balance is £1,000.00 and surplus is £300.00. The balance becomes
  £700.00. The savings pot, cash, and the ISA receive nothing.
- **Full repayment.** The balance is £700.00 and surplus is £1,000.00. The balance becomes
  £0.00. A savings pot asking for £200.00 receives £200.00, and £100.00 goes to cash.
- **Transfers skipped in the first short month.** Cash and savings are £50.00, income is
  £2,000.00, spending is £2,000.00, and a £100.00 child savings transfer is due. The transfer
  is skipped. Cash stays £50.00 and the balance stays £0.00.
- **Transfers skipped while in debt.** The balance is £700.00, income is £3,000.00, spending is
  £2,000.00, and a £100.00 transfer is due. The transfer is skipped, the balance is cleared,
  and £300.00 is saved. The transfer is paid again the next month.
- **Purchase.** A sale releases £100,000.00, other savings are £0.00, and the unpaid balance is
  £10,000.00. The deposit, fees, and tax need £70,000.00 and the reserve is £15,000.00. The
  path has £90,000.00 available, so it buys, repays £10,000.00, and keeps £20,000.00. With a
  balance of £20,000.00 it has £80,000.00 available and stays put.
- **Budget.** The same path with a £10,000.00 balance has usable savings of £75,000.00.
- **Total wealth.** Accessible savings £0.00, pensions £20,000.00, home equity £50,000.00, and
  an unpaid balance of £5,000.00 give total wealth of £65,000.00. With two adults who hold
  £10,000.00 of pension each, each adult has £32,500.00. **Superseded:** these figures hold at a pension tax rate of 0. See [Tax on pensions in later life](pension-tax.md).
- **Today's money.** A balance of £6,000.00 with cumulative CPI of 1.03 is reported as
  £5,825.24.
- **Never short.** A path whose savings always cover spending has the same results as before.

## Expected effect

Total wealth is generally unchanged or lower. It falls by the unpaid balance at the end, plus
the returns that repaid surplus would have earned. Skipping child savings keeps that money in
household wealth and lowers child savings, which can offset a small shortfall. Fewer futures
that carry a balance can buy a home. The 10th percentile moves first, because the weakest
futures run short first. The median moves only when many futures run short. A scenario that
runs short more often loses ground against the others.

The example household almost never runs short once living costs stop drifting. With the
synthetic fits over 120 months, no future in the trial run had a shortfall, so
`tests/golden_baseline.json` is expected to stay unchanged or move only trivially. With the UK
fits, 0.01% of futures ran short over 120 months and the three percentiles did not move.

Raising discretionary spending in Offer A with income cap, over 60 months with the UK fits:

| Discretionary spending a month | Futures ever short | Median wealth, before | After | 10th percentile, before | After |
| --- | --- | --- | --- | --- | --- |
| £2,000 | 0.86% | £320,443 | £320,407 | £226,359 | £226,238 |
| £2,500 | 36.53% | £292,130 | £289,616 | £204,420 | £198,035 |
| £3,000 | 99.99% | £283,957 | £262,813 | £199,832 | £172,663 |
| £6,000 | 100.00% | £283,100 | £92,715 | £199,349 | £5,277 |
| £12,000 | 100.00% | £283,100 | −£246,757 | £199,349 | −£331,612 |

With £3,000 of discretionary spending, median child savings fall from £5,016 to £391. In a
variant that tries to buy in month 24 with £3,200 of discretionary spending and no reserve,
deducting the balance lowers the budget from £274,932 to £265,420 and raises the share that
could not buy from 96.05% to 99.80%.

**Implementation note:** the built rule gives 97.32% for that share. The 99.80% figure comes
from a trial that also required funds after the deduction to be at least zero when a sale had
no shortfall. That would stop the purchase in the worked example above, so the built rule
applies the sale test only when there is a sale shortfall. Sale proceeds can then repay the
balance.

## Limits

- The balance is interest-free. At 34.48% a year compounded monthly, £1,000.00 would grow to
  £1,404.86 in a year, so long-lasting balances are understated. Inflation also shrinks the
  balance in today's money.
- Households do not cut spending or sell the home when money runs out. A large balance signals an unaffordable plan more than a
  likely outcome.
- There is no limit on the balance, and no arrears, repossession, or insolvency.
- Only monthly surplus and a completed purchase repay the balance. A remortgage pot released
  into the ISA does not repay it directly, and a remortgage lump sum ignores it.
- Fixed transfers are paid in full or skipped in full.
- The balance starts at 0. Existing unsecured debts cannot be entered.

## Reproducing

The worked examples follow by hand from the rule. The simulated figures use
`configs/example_household.yaml` and `configs/example_market.yaml` with 10,000 paths, seed
2026, the estate charge off, and NumPy 2.5.5. Synthetic fits are `app/models/example/fits`
(`synthetic-1`) and UK fits are `fits/uk`. Both the before and after figures use living costs
that vary around the CPI level without accumulating. The table changes only
`spending.discretionary_monthly_gbp`. The purchase variant also moves the New home to month
24 with no earlier checks and sets `contingency_gbp` and `later_target_gbp` to 0. It compares
this rule with and without the deduction.
