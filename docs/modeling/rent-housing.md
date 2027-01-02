# Rent housing

Status: accepted.

## Rule

A household starts with one housing type: rent, or a mortgage on the home it already owns. The
starting setup is what is true today. A later purchase is a New home event, not part of the
starting setup.

### Rent start

A rent start treats the rent as monthly housing spending.

- Each month the household pays the rent amount. The whole payment is spent. It does not reduce
  a loan and it does not create home equity.
- The rent entered is in today's money. Each month's rent is that amount times the CPI
  accumulated through the month, as [Living costs and rent growth](living-costs.md) describes. A later
  change to the rent is a separate event.
- The run has no mortgage. It charges no mortgage payment, amortizes no loan, and records no
  mortgage balance.
- The run has no home. It grows no home value and records no home equity.
- The current home does not remortgage. Remortgage outputs stay empty.
- Monthly home figures do not divide by a home value of zero. A rent run reports no mortgage
  balance, no loan-to-value, and no home value.

Rent is not a mortgage. Loading a rent amount as a mortgage payment, or giving a rent start the
purchase price, balance, rate, or term of a loan, is an error. The run does not copy rent into
the mortgage.

An estate charge stays its own charge. Listing rent does not turn that charge on, and a rent
household that pays an estate charge still pays it under the existing charge rule.

### Mortgage start

A mortgage start keeps today's loan behavior until the loan is paid off. The home value starts
from the purchase price. Each month the engine charges the mortgage payment, splits it into
interest and principal, and reduces the balance. The payment stops when the loan is paid off,
as [Mortgage payoff](mortgage-payoff.md) describes. The home may remortgage when the starting
setup turns that on. The synthetic example is a mortgage start and is unchanged by this rule.

### New home while renting

A rent household that later buys a home has current home equity of zero and a current mortgage
balance of zero. The New home check does not require a current mortgage, and it does not treat
a home the household does not own as still owned.

The check uses that event's own highest monthly mortgage payment and mortgage term, and the
market mortgage rate of the check month. The new loan's loan-to-value is not known until the
purchase price is known, so the check adds no loan-to-value premium. **Superseded** in part: income and loan-to-value limits now also cap the loan. See [New home price growth and lending limits](new-home-limits.md).

- With saved interest-rate fits, the rate is that year's 75% loan-to-value mortgage rate.
- Without those fits, the rate is the fixed assumptions' mortgage rate before the loan-to-value
  spread: the same market draw a remortgage uses, taken in the check month, at the 85% reference
  loan-to-value, then held within the market bounds. **Superseded:** every run now needs saved fits. See [Data-driven market run](default-market-run.md).
- A supplied mortgage-rate path, when the run has one, is that market rate.

The fitted reference is 75% and the fixed reference is 85%, matching the two market paths the
run already uses. Usable savings are the household's accessible savings, less the later
emergency-fund target and the event's extra savings kept aside. Current home equity adds
nothing. **Superseded:** usable savings now also deduct the unpaid balance. See [Unpaid shortfalls](unpaid-shortfalls.md).

New home still only reports a budget. It does not buy the home, sell a home, or start a new
loan. Buying stays later work. A mortgage household keeps today's New home check, which uses
that household's current home equity, mortgage balance, and current loan rate.

## Sources

- The rule that a run started from rent treats rent as housing spending, with no mortgage and
  no home equity, and that a generic month has one housing type.
- The decision that a rent household later buying a home has current equity and mortgage
  balance of zero, and that the New home check uses that event's payment limit and term and the
  run's market mortgage rate.
- [Living costs and rent growth](living-costs.md), for the rule that rent follows CPI.
- The decision that the New home check on a rent household uses that market mortgage rate with
  no loan-to-value premium.
- The current mortgage path in the simulator: the payment is charged in full, interest is the
  monthly share of the annual rate, and principal reduces the balance.
- [Interest rate models](interest-rates.md) and the fixed market assumptions, for the mortgage
  rate a run already uses.
- [House price model](house-prices.md), for the home value a mortgage start already follows.
- UK Stamp Duty Land Tax in the country rules, used only inside the existing house-budget
  solver.

This rule is an accounting choice of the simulator. It is not a tax rule and it is not fitted
to rent data.

## Parameters

| Input | Meaning |
| --- | --- |
| Housing type | Rent, or mortgage. One type at the start. |
| Monthly rent | The monthly rent on a rent start, in today's money. 0 or more. It follows CPI. |
| Mortgage fields | Purchase price, balance, rate, remaining term, and payment. Required on a mortgage start. Rejected on a rent start. |
| New home payment limit | Highest monthly mortgage payment on the New home event. |
| New home term | Term of the new mortgage, in months. |
| Market mortgage rate | The rate the run uses for a new loan in the check month, with no loan-to-value premium. |

A rent start needs the monthly rent. It does not take a purchase price, mortgage balance, rate,
term, or remortgage. A mortgage start still needs the loan fields the simulator uses today.

## Worked examples

Figures are invented. The mortgage figures are those of the synthetic example in
`configs/example_household.yaml`. The rent of £1,400.00 a month is an invented example and is
not part of that household.

### Rent month

With CPI at 0%, a rent start with rent of £1,400.00 spends £1,400.00 on housing in month 0. The mortgage
payment is £0. The mortgage balance is £0. There is no home value and no home equity. Paying
the rent lowers accessible savings by £1,400.00, together with the month's other spending.
Reported total wealth does not include a home.

With CPI at 0%, the rent stays £1,400.00, so over 12 months housing spending is £16,800.00.
[Living costs and rent growth](living-costs.md) has worked examples with changing prices.

### Mortgage month

The synthetic example starts with a home bought for £272,566.00, a balance of £175,655.00, a
rate of 4.04%, 300 months left, and a payment of £931.06. That payment is the repayment
payment for this balance, rate, and term.

In month 0, before any remortgage:

- Interest is £175,655.00 × 4.04% / 12 = £591.37.
- Principal is £931.06 − £591.37 = £339.69.
- The balance after the month is £175,315.31.
- Without a saved house-price fit, the home value is still £272,566.00, because the fixed
  valuation applies at the first remortgage.
- Home equity is £272,566.00 − £175,315.31 = £97,250.69. Reported total wealth leaves that
  equity out.
- Cash leaves by the full payment of £931.06.

A mortgage start after this rule matches that path.

### Rent loaded as a mortgage

A start that records rent of £1,400.00 and also a mortgage balance, or that writes £1,400.00
as the mortgage payment without loan fields, is rejected. It does not run as the synthetic
mortgage household with a different payment.

### New home check on a rent household

The synthetic New home event allows a payment of £1,013.00 over 300 months. On a rent start,
equity and the current mortgage balance are zero.

At a market mortgage rate of 4.80%, the loan that payment repays is £176,789.77. At 4.50%, the
loan would be £182,249.16. The rent check uses the market rate, so it uses £176,789.77 when
that rate is 4.80%. **Superseded** in part: income and loan-to-value limits now also cap the loan. See [New home price growth and lending limits](new-home-limits.md).

The check does not add the synthetic example's starting equity of £96,911.00. A check that
treated the rent household as still owning that home would count equity the household does not
have. Opening equity is £272,566.00 − £175,655.00 = £96,911.00. The £97,250.69 figure is
month-0 equity after the first payment.

The rest of the budget keeps today's method: the median loan and the median usable savings,
moving fees, and property transaction tax. A mortgage household keeps its current loan rate
and its current equity in that check.

## Expected effect

The synthetic mortgage example is unchanged. Its payment, balance, home value, remortgage, and
New home budgets stay on today's path. `tests/golden_baseline.json` stays unchanged. A rent
household is a new case, not a rebaseline.

On a rent start, housing cost is the rent. Accessible savings fall by that rent each month.
Reported total wealth still leaves out home equity, so leaving equity out does not by itself
change reported wealth. The difference from a mortgage start is that rent builds no loan
balance and no home value, and a later New home check starts from zero equity.

A higher rent lowers wealth by the extra rent and by the returns that cash would have earned.
The size depends on the rent, the horizon, and the path. No golden field moves, because no
example config becomes a rent household.

## Limits

- Reported total wealth is accessible savings plus pensions. It still leaves out home equity,
  including equity a mortgage household already has. **Superseded:** total wealth now subtracts the unpaid balance. See [Unpaid shortfalls](unpaid-shortfalls.md).
- New home still reports a budget. It does not complete a purchase. The budget still combines a
  loan in future pounds with savings in today's money.
- One housing type applies at the start. Paying rent and holding a mortgaged home in the same
  month is not covered.
- Rent follows CPI and has no local rent index. [Living costs and rent growth](living-costs.md)
  lists the limits of that rule.
- The rule does not model a deposit paid to a landlord, rent paid in advance, or a break
  clause.
- The mortgage payment stops when the loan is paid off, as [Mortgage payoff](mortgage-payoff.md)
  describes.
- The estate charge stays off unless the household file or the run turns it on.

## Reproducing

The mortgage month follows from the synthetic example's balance, rate, and payment, with the
monthly interest share of the annual rate. The repayment payment of £931.06 matches that
balance, rate, and 300-month term. No historical data is used.

The loan for a £1,013.00 payment over 300 months is the usual repayment loan formula at the
stated annual rate. At 4.80% it is £176,789.77. At 4.50% it is £182,249.16.

This note does not change the engine. After the rule is built, a mortgage run of
`configs/example_household.yaml` and `configs/example_market.yaml` with 50,000 paths, 120
months, seed 2026, the estate charge off, and NumPy 2.5.5 should still match
`tests/golden_baseline.json`. A rent run is checked against the rent month and the New home
check above, not against that baseline.
