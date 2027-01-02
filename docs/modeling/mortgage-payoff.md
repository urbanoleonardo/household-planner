# Mortgage payoff

Status: accepted.

Accepted on 29 December 2026. The accepted rule charges only what is still owed, then charges
nothing after the loan is paid off.

## Rule

A mortgage start charges the contractual payment while the loan is outstanding, then stops.

Each month the amount still owed is the opening balance plus that month's interest. Interest
is the annual rate divided by 12.

- If the opening balance is already zero, the month charges nothing.
- If this month's payment would clear the loan, the month charges only the amount still owed.
  The balance ends at zero.
- Later months charge nothing after the loan is paid off.
- The same stop applies when the remaining term reaches zero and the balance is zero.
- If a path still owes money when the term ends, that balance stays. The run does not invent a
  balloon payment, and it does not draw savings to clear the loan.

A payment smaller than the interest still leaves the balance unchanged, as it does today. The
shortfall is not added to the loan. **Superseded:** unpaid interest is now added to the balance. See [Mortgage interest shortfall](mortgage-interest-shortfall.md).

Rent, a later home purchase, and reported total wealth are unchanged. Total wealth is still
accessible savings plus pensions. **Superseded:** total wealth now includes home equity. See [Home equity](home-equity.md). **Superseded:** total wealth now also subtracts the unpaid balance. See [Unpaid shortfalls](unpaid-shortfalls.md).

## Sources

- The contractual mortgage payment is a household input.
- The current amortization path: interest is the monthly share of the annual rate, and
  principal reduces the balance and stops at zero.
- The decision that a paid-off loan stops charging, and that a remaining balance at term end is
  left for later work rather than settled with a balloon payment.

This rule is an accounting choice of the simulator. It is not a tax rule and it is not fitted
to mortgage data.

## Parameters

| Input | Meaning |
| --- | --- |
| Mortgage balance | Opening balance of the current loan. |
| Annual rate | Rate used for that month's interest. |
| Monthly payment | Contractual payment charged while the loan is outstanding. |
| Remaining term | Months left on the loan. The term falling to zero does not by itself create a balloon. |

## Worked examples

Figures are invented.

### Ordinary month

A loan with a balance of £320,000.00, a rate of 4.50%, and a payment of £1,778.66 charges
£1,778.66. Interest is £1,200.00. Principal is £578.66. The balance after the month is
£319,421.34.

### Payoff month

A loan with a balance of £1,000.00, a rate of 4.50%, and a payment of £1,778.66 would clear
the loan.

- Interest is £1,000.00 × 4.50% / 12 = £3.75.
- The amount still owed is £1,003.75.
- The month charges £1,003.75, not the contractual £1,778.66.
- The balance after the month is £0.00.
- The next month charges £0.00.

### Term end with a zero balance

The same £1,000.00 loan with one month left charges £1,003.75 in that month. The remaining
term and the balance are then both zero, so later months charge nothing.

### Term end with a remaining balance

A loan with a balance of £10,000.00, a rate of 4.50%, one month left, and a payment of £20.00
cannot clear the loan. Interest is £37.50, so the payment is smaller than the interest. The
month charges £20.00 and the balance stays £10,000.00. The remaining term is then zero and the
balance is still owed. The run leaves that balance and does not add a balloon payment of
£10,000.00.

**Superseded:** the balance now ends at £10,017.50, as the same case in [Mortgage interest shortfall](mortgage-interest-shortfall.md) shows. There is still no balloon payment.

## Expected effect

A household whose loan is paid off during the run keeps the cash that used to leave as a
mortgage payment after payoff. Accessible savings rise by those unpaid amounts and by the
returns that cash can earn. Reported total wealth rises with accessible savings. Home equity
is still left out. **Superseded:** total wealth now includes home equity. See [Home equity](home-equity.md).

The synthetic example starts with 300 months left and simulates 60 months, so its loan does
not pay off inside that run. `tests/golden_baseline.json` still records a 120-month run, and
the loan does not pay off inside that recorded horizon either. The baseline is expected to
stay unchanged.

## Limits

- A path that still owes money when the term ends keeps that balance. No balloon payment, sale,
  or savings draw is applied.
- A payment smaller than the interest still does not raise the balance. **Superseded:** unpaid interest is now added to the balance. See [Mortgage interest shortfall](mortgage-interest-shortfall.md).
- The current loan still keeps its starting rate and payment until a remortgage.
- Rent follows CPI, as [Living costs and rent growth](living-costs.md) describes.
- New home still reports a budget. It does not buy a home.
- Reported total wealth still leaves out home equity.

**Superseded:** a New home now buys a home and sells the current one. See
[New home purchase](new-home.md). **Superseded:** total wealth now includes home equity. See [Home equity](home-equity.md).

## Reproducing

The ordinary month, the payoff month, and the term-end cases follow from the stated balance,
rate, and payment, with the monthly interest share of the annual rate. No historical data is
used.
