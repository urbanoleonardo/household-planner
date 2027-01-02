# Savings drawdown

Status: accepted.

Accepted on 30 December 2026. The accepted rule spends savings pots first, then the ISA, when
cash cannot cover the month. A savings pot fills only from money left after expenses. Cash is
spending money, separate from pots, the ISA, and pensions.

## Rule

When cash cannot cover the month, the household spends savings pots first, then the ISA.

Each month settlement first uses cash. If a shortfall remains, that remainder is taken from
the savings pots in the order they were declared, then from the ISA. A pot or the ISA gives
only what it holds. The withdrawn amounts are spent. They are not left in cash.

- Savings pots are the liquid accounts that earn no return. They are drawn in declaration
  order.
- The ISA is drawn only after every savings pot is empty.
- The remortgage pot is left for the mortgage. It is not drawn to cover the month.
- Pensions are not drawn.
- Child savings are not drawn. They stay outside household wealth.
- Cash stress is marked only when cash is below the warning level and those allowed savings
  are also gone. Allowed savings are the savings pots and the ISA. A remaining remortgage
  pot, pension, or child savings balance does not prevent that mark.
- If cash, the savings pots, and the ISA are all gone, any unpaid remainder is still dropped.
  Later spending is not reduced. Cash stays at zero. **Superseded:** the remainder is now carried as an unpaid balance. See [Unpaid shortfalls](unpaid-shortfalls.md).

A savings pot is filled only from surplus. Cash does not fund pot saving. A month with no
surplus after spending and transfers adds nothing to a savings pot, even when cash still
covers the month. A month whose surplus is smaller than the requested saving adds only that
surplus. A month that cannot cover its spending adds no pot saving, so a drawn pot is not
refilled in the same month. The draw happens before that month's growth, so money spent this
month does not earn this month's return. A later surplus can fill the pots, cash, and the
ISA again, in the existing order. After a New home purchase, cash above the emergency-fund
target is saved to the ISA the same way leftover surplus is saved. **Superseded:** for the order: surplus now repays any unpaid balance first, and fixed transfers are skipped while a balance is owed or when they would leave a shortfall. See [Unpaid shortfalls](unpaid-shortfalls.md).

Rent, a later home purchase, reported total wealth, and the market drivers are unchanged.
Total wealth is still accessible savings plus pensions. **Superseded:** total wealth now includes home
equity, as [Home equity](home-equity.md) describes. **Superseded:** total wealth now also subtracts the unpaid balance. See [Unpaid shortfalls](unpaid-shortfalls.md).

## Sources

- The household's cash, savings pots, ISA, remortgage pot, pensions, and child savings are
  household balances.
- The current settlement path fills savings pots, then cash up to the emergency target, then
  the ISA, and floors cash at zero. **Superseded:** surplus now repays any unpaid balance first, and a shortfall below zero is carried. See [Unpaid shortfalls](unpaid-shortfalls.md).
- The earlier settlement path still moved the requested pot saving out of cash when the month
  had no surplus. This rule fills a pot only from surplus, so cash no longer funds that
  saving.
- The decision that a cash shortfall spends savings pots first, then the ISA, leaves the
  remortgage pot for the mortgage, and does not draw pensions or child savings.

This rule is an accounting choice of the simulator. It is not a tax rule and it is not fitted
to market data.

## Parameters

| Input | Meaning |
| --- | --- |
| Cash | Emergency cash after this month's income and spending. |
| Savings pots | Liquid accounts that earn no return, in declaration order. |
| ISA | The account that receives surplus after the emergency fund. |
| Remortgage pot | The pot reserved for the mortgage. |
| Cash stress threshold | Cash warning level. Stress also requires the savings pots and the ISA to be gone. |

## Worked examples

Figures are invented. Growth is zero in these examples, and the cash stress threshold is
£100.00.

### Cash covers the month

Cash is £500.00. Spending exceeds income by £200.00. Cash ends at £300.00. The savings pot
and the ISA are unchanged. Cash is not below £100.00, so cash stress is not marked.

### Savings pots then the ISA

Cash is £100.00. Spending exceeds income by £400.00. Cash can cover £100.00, so £300.00
remains.

- The first savings pot holds £200.00 and is emptied.
- The second savings pot holds £50.00 and is emptied.
- The ISA holds £1,000.00 and gives the remaining £50.00, ending at £950.00.
- Cash ends at £0.00.
- The remortgage pot, pensions, and child savings are unchanged.
- Cash is below £100.00, but the ISA still holds £950.00, so cash stress is not marked.

### Allowed savings gone

Cash is £0.00. Spending exceeds income by £500.00. The savings pots are empty. The ISA holds
£100.00. The remortgage pot holds £1,000.00. Each pension holds £2,000.00. Child savings hold
£500.00.

- The ISA gives £100.00 and ends at £0.00.
- The remortgage pot, pensions, and child savings are unchanged.
- Cash ends at £0.00.
- The unpaid remainder of £400.00 is dropped. **Superseded:** the £400.00 is now carried as an unpaid balance. See [Unpaid shortfalls](unpaid-shortfalls.md).
- Cash is below £100.00 and the savings pots and the ISA are gone, so cash stress is marked.

### Cash below the warning level with savings left

Cash starts at £80.00. Income equals spending, so cash stays £80.00. The ISA holds £1,000.00.
Cash is below £100.00, but the ISA is not gone, so cash stress is not marked.

### Pot saving with cash left and no surplus

Cash is £8,000.00. Income is £2,000.00. Spending is £1,500.00. A transfer of £500.00 leaves
the month with no surplus. A savings pot starts at £0.00 and requests £500.00.

- The pot stays at £0.00. Cash does not fund the saving.
- Cash stays at £8,000.00.
- The transfer is paid.
- Cash is not below £100.00, so cash stress is not marked.

## Expected effect

A path whose cash runs out can keep going while savings pots or the ISA still hold money.
Those balances fall by the shortfall, and later returns apply only to what remains. Accessible
savings and reported total wealth fall on paths that previously dropped the unpaid shortfall
instead of spending savings.

A path that never exhausts cash can still change. A savings pot is now filled only from
surplus, so a month that still covers its spending no longer moves cash into the pot. Cash
stays higher in that month. A later surplus then refills cash sooner, and more of that later
surplus can reach the ISA. Ending wealth can rise or fall on those paths, because the ISA
return applies to a different balance. The savings pot itself can end lower when earlier
months saved less.

The share of futures marked with cash stress falls where cash dropped below the warning level
while savings pots or the ISA still held money. It stays marked where those allowed savings
are also gone.

On the synthetic example, with the synthetic fit set, 50,000 paths, 120 months, seed 2026, and
the estate charge off, the share of futures marked with cash stress is 0.17% for Offer A with
income cap, 0.11% for Offer A without income cap, 0.16% for Offer B with income cap, and 0.14%
for Offer B without income cap. Those shares are `low_cash_pct` in `tests/golden_baseline.json`.
Median ending wealth is £680,320, £655,848, £691,179, and £670,501 on those four scenarios.
**Superseded:** `tests/golden_baseline.json` now holds later figures, recorded after [New home purchase](new-home.md) was built.

## Limits

- The remortgage pot is not used to cover ordinary spending.
- Pensions and child savings are not accessible.
- A remainder that cash, the savings pots, and the ISA cannot cover is dropped. Spending is
  not reduced. **Superseded:** the remainder is now carried as an unpaid balance. See [Unpaid shortfalls](unpaid-shortfalls.md).
- Savings pots still start at zero, and nothing spends a pot on a chosen date.
- A first remortgage can still pay the loan down from the remortgage pot, and in one mode
  from the ISA.
- Reported total wealth still leaves out home equity. **Superseded:** total wealth now includes home
  equity. See [Home equity](home-equity.md). **Superseded:** total wealth now also subtracts the unpaid balance. See [Unpaid shortfalls](unpaid-shortfalls.md).
- Rent follows CPI, as [Living costs and rent growth](living-costs.md) describes.
- New home still reports a budget. It does not buy a home. **Superseded:** a New home now buys a home.
  See [New home purchase](new-home.md).
- Market drivers are unchanged.

## Reproducing

The ordinary month, the pot-then-ISA month, the exhausted-savings month, the warning-level
month, and the pot-saving month with no surplus follow from the stated cash, balances,
income, spending, transfers, and shortfall, with zero growth. No historical data is used.
