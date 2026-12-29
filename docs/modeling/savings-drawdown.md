# Savings drawdown

Status: proposed.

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
  Later spending is not reduced. Cash stays at zero.

A savings pot is filled only from surplus. A month that cannot cover its spending does not
also add that month's pot saving. The draw happens before that month's growth, so money
spent this month does not earn this month's return. A later surplus can fill the pots, cash,
and the ISA again, in the existing order.

Rent, a later home purchase, reported total wealth, and the market drivers are unchanged.
Total wealth is still accessible savings plus pensions.

## Sources

- The household's cash, savings pots, ISA, remortgage pot, pensions, and child savings are
  household balances.
- The current settlement path fills savings pots, then cash up to the emergency target, then
  the ISA, and floors cash at zero.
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
- The unpaid remainder of £400.00 is dropped.
- Cash is below £100.00 and the savings pots and the ISA are gone, so cash stress is marked.

### Cash below the warning level with savings left

Cash starts at £80.00. Income equals spending, so cash stays £80.00. The ISA holds £1,000.00.
Cash is below £100.00, but the ISA is not gone, so cash stress is not marked.

## Expected effect

A path whose cash runs out can keep going while savings pots or the ISA still hold money.
Those balances fall by the shortfall, and later returns apply only to what remains. Accessible
savings and reported total wealth fall on paths that previously dropped the unpaid shortfall
instead of spending savings. Paths that never exhaust cash are unchanged.

The share of futures marked with cash stress falls where cash dropped below the warning level
while savings pots or the ISA still held money. It stays marked where those allowed savings
are also gone.

On the synthetic example, the share of futures marked with cash stress falls from 0.02% to
0.00% on the two income-cap scenarios, because those futures still held savings pots or the
ISA. Median wealth on Offer B without the income cap falls by £17. Every other recorded
golden field stays unchanged.

## Limits

- The remortgage pot is not used to cover ordinary spending.
- Pensions and child savings are not accessible.
- A remainder that cash, the savings pots, and the ISA cannot cover is dropped. Spending is
  not reduced.
- Savings pots still start at zero, and nothing spends a pot on a chosen date.
- A first remortgage can still pay the loan down from the remortgage pot, and in one mode
  from the ISA.
- Reported total wealth still leaves out home equity.
- Rent stays at the entered amount.
- New home still reports a budget. It does not buy a home.
- Market drivers are unchanged.

## Reproducing

The ordinary month, the pot-then-ISA month, the exhausted-savings month, and the warning-level
month follow from the stated cash, balances, and shortfall, with zero growth. No historical
data is used.
