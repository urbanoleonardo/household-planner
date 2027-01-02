# Mortgage interest shortfall

Status: accepted.

Accepted on 30 December 2026. The accepted rule adds unpaid interest to the balance when
the mortgage payment is smaller than that month's interest.

## Rule

Each month the loan still charges interest. Interest is the annual rate divided by 12.

The cash charged is the contractual payment, capped at the amount still owed. A zero
balance charges nothing. A payment that would clear the loan charges only what is still
owed.

After that charge:

- If the payment covers the interest, the balance falls by the principal, and stops at
  zero.
- If the payment is smaller than the interest, the unpaid interest is added to the
  balance. The cash charged stays the payment. A zero payment adds the full month's
  interest to the loan.
- If the opening balance is already zero, the month charges nothing and the balance stays
  zero.

A remaining balance at term end still stays in place, with no balloon payment. Later
months still charge the contractual payment while money is owed. Unpaid interest on those
months is added the same way.

Home equity reporting, the savings-draw rule, rent, and market models are unchanged.
Home equity stays the home's value minus the mortgage still owed. Buying and selling a
home is later work. **Superseded:** a New home now buys a home and sells the current one. See [New home purchase](new-home.md).

## Sources

- The contractual mortgage payment is a household input.
- The current amortization path: interest is the monthly share of the annual rate. A
  payment that covers the interest reduces the balance. A payment that would clear the
  loan charges only what is still owed.
- The decision that a payment smaller than the interest adds the unpaid interest to the
  balance.

This rule is an accounting choice of the simulator. It is not a tax rule and it is not
fitted to mortgage data.

## Parameters

| Input | Meaning |
| --- | --- |
| Mortgage balance | Opening balance of the current loan. |
| Annual rate | Rate used for that month's interest. |
| Monthly payment | Contractual payment charged while the loan is outstanding. |

No new config field is added. The rule uses the balance, rate, and payment the run
already holds.

## Worked examples

Figures are invented except where they follow the synthetic example in
`configs/example_household.yaml`. That example starts with a balance of £175,655.00, a
rate of 4.04%, 300 months left, and a payment of £931.06.

### Ordinary month

A loan with a balance of £175,655.00, a rate of 4.04%, and a payment of £931.06 charges
£931.06. Interest is £591.37. Principal is £339.69. The balance after the month is
£175,315.31.

### Shortfall month

A loan with a balance of £10,000.00, a rate of 4.50%, and a payment of £20.00 cannot
cover the interest.

- Interest is £10,000.00 × 4.50% / 12 = £37.50.
- The month charges £20.00.
- Unpaid interest is £17.50.
- The balance after the month is £10,017.50.

### Zero payment

The same £10,000.00 loan with a payment of £0.00 charges £0.00. The full interest of
£37.50 is unpaid. The balance after the month is £10,037.50.

### Term end with a remaining balance

A loan with a balance of £10,000.00, a rate of 4.50%, one month left, and a payment of
£20.00 cannot clear the loan. The month charges £20.00 and the balance ends at
£10,017.50. The remaining term is then zero and the balance is still owed. The next
month still charges £20.00. Interest on £10,017.50 is £37.57, so the unpaid interest is
£17.57 and the balance ends at £10,035.07. The run leaves that balance and does not add a
balloon payment.

## Expected effect

A path whose payment is smaller than the interest ends the month with a larger mortgage
balance. Home equity falls by that unpaid interest, because equity is still value minus
the loan. Accessible savings stay on today's path unless a later month's payment also
changes. Cash charged this month is still the payment, so settlement does not spend extra
cash because of the shortfall.

On the synthetic example the contractual payment covers the interest on every path, so
the recorded golden figures are expected to stay unchanged. A remortgage recalculates the
payment from the remaining balance, rate, and term, so that payment also covers the
interest.

## Limits

- Savings are not drawn to cover unpaid interest. The shortfall is added to the loan.
- A remaining mortgage at term end stays in place, as [Mortgage payoff](mortgage-payoff.md)
  describes. Unpaid interest on that remaining balance is added.
- Home equity reporting is unchanged. Equity is still value minus the mortgage still
  owed, as [Home equity](home-equity.md) describes.
- The savings-draw rule is unchanged.
- Rent follows CPI, as [Living costs and rent growth](living-costs.md) describes.
- Market models are unchanged.
- Buying and selling a home is later work. New home still reports a budget. **Superseded:** a New home now buys a home and sells the current one. See [New home purchase](new-home.md).

## Reproducing

The ordinary month, the shortfall month, the zero-payment month, and the term-end case
follow from the stated balance, rate, and payment, with the monthly interest share of the
annual rate. No historical data is used.

A run of `configs/example_household.yaml` and `configs/example_market.yaml` with 50,000
paths, 120 months, seed 2026, the estate charge off, and NumPy 2.5.5 should match
`tests/golden_baseline.json`.
