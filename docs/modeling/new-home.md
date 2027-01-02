# New home purchase

Status: accepted.

Accepted on 30 December 2026. The accepted rule buys a New home at a required price, sells the
current home when the household owns one, and leaves a future that cannot afford the price in
its current housing.

## Rule

A New home buys a home in its start month at a price the household sets. The price is required.
A scenario holds at most one New home. Until this rule is built, New home still only reports a
budget. **Superseded:** this rule is now built.

### Amounts

The price, the highest monthly mortgage payment, the moving fees, and the extra savings kept
aside follow [Amounts for future events](future-amounts.md). With `amount_basis: today`, each
amount is scaled on each path by the CPI accumulated before the month that uses it. With
`start_month`, each amount is used as entered. **Superseded** in part: the price now follows house prices. See [New home price growth and lending limits](new-home-limits.md).

- The purchase uses the factor for the start month.
- An earlier budget check uses the factor for the check month.
- Scaled amounts are in the money of the month that uses them. The loan, the deposit, the
  moving fees, the property transaction tax, and the selling costs are compared in that same
  month's money.

The selling-cost rate is a share of the home being sold. It is not scaled. The mortgage term is
not an amount and is unchanged. The rule adds no random draws.

The later emergency-fund target is entered in today's money. A budget check and the purchase
carry it into the month that uses them by that month's CPI factor, the same factor used for
the New home amounts. The reserve is then in the same money as that month's balances. **Superseded** in part: that factor now applies to the New home amounts other than the price. See [New home price growth and lending limits](new-home-limits.md).

A New home newly created in the app stores `amount_basis: today` and enters the price in
today's money. A config that leaves out `amount_basis` is read as `today`, so the entered
price is today's money and is carried forward to the purchase month. A file that already names
`today` or `start_month` keeps that basis. New home events carried over from before the
future-amounts rule store `amount_basis: start_month`.

A New home with no price is rejected before the run, with an error that names the scenario, the
event, and the key. When the price field is added, the synthetic example uses the published
mover average of £335,551.00 in today's money. **Superseded:** this rule is now built. The synthetic example has this price.

### Budget checks

Budget checks remain, so the price can be compared with what the household could afford. The
budget is checked in the start month and in up to two earlier months. Each check uses that
month's balances before any purchase in that month. A check does not buy, sell, or move cash.

Each check reports the highest price the household could buy in that month, in that month's
money:

- The loan is the amount the scaled payment limit repays over the mortgage term. **Superseded**: income and loan-to-value limits now also cap the loan. See [New home price growth and lending limits](new-home-limits.md).
- A rent household uses the market mortgage rate of the check month, with no loan-to-value
  premium, as [Rent housing](rent-housing.md) describes.
- A mortgage household uses its current loan rate.
- Usable savings are cash, the savings pots, and the ISA, plus the net sale proceeds if the
  household owns a home, less the later emergency-fund target carried into that month and the
  scaled extra savings kept aside. Net sale proceeds are the home value less selling costs and
  the mortgage still owed. They can be negative. The remortgage pot is left out. **Superseded:** usable savings now also deduct the unpaid balance. See [Unpaid shortfalls](unpaid-shortfalls.md).
- Moving fees and property transaction tax are taken off that sum with the loan.

The check keeps today's typical summary of the budget. The purchase itself is decided on each
path.

### Start month

The purchase is tried once, in the start month, after that month's home-value update and after
any remortgage of the current home that falls in the same month. A New home that starts after
the simulation ends has no effect. A start in month 0 uses the entered amounts, because the
factor is 1. **Superseded** in part: a today's-money price now includes that month's house price growth. See [New home price growth and lending limits](new-home-limits.md).

The sale, the repayment, the deposit, and the costs are one step. If the path cannot complete
that step, it stays put: it keeps the current home or the current rent, and it does not sell.

If the household owns a home:

- The sale price is the simulated home value.
- Selling costs are the selling-cost rate times that value. A missing rate means 10%.
- The old mortgage is repaid from the sale proceeds after those costs.
- A shortfall, when the mortgage and the selling costs exceed the sale price, is paid from
  cash, then the savings pots in declaration order, then the ISA. **Superseded:** the funds for that shortfall now deduct the unpaid balance. See [Unpaid shortfalls](unpaid-shortfalls.md).

If the household rents, there is no sale, no selling cost, and no old mortgage. Current equity
and the current mortgage are zero.

The new loan is the largest loan, up to the price, whose monthly payment is at most the scaled
payment limit and whose rate matches its loan-to-value. The deposit is the price minus that
loan. The rate is set below. **Superseded** in part: income and loan-to-value limits now also cap the loan. See [New home price growth and lending limits](new-home-limits.md).

The path can buy only when cash, the savings pots, and the ISA, after any sale and mortgage
repayment, can pay the deposit, the moving fees, and the property transaction tax, while
keeping the later emergency-fund target carried into the start month and the scaled extra
savings kept aside. Those reserved amounts stay in accessible savings. The remortgage pot,
pensions, and child savings are not used. **Superseded:** those funds now deduct the unpaid balance, and a path that buys repays it in the same step. See [Unpaid shortfalls](unpaid-shortfalls.md).

The deposit and the costs are paid from cash, then the savings pots in declaration order, then
the ISA. Sale proceeds are cash by the time that payment is taken.

If the path buys:

- Rent stops from the start month, so that month charges no rent.
- The old mortgage ends, so that month charges no old mortgage payment.
- The new home starts at the purchase price. Its value then follows the house-price path of a
  home the household owns.
- The new loan starts at the price minus the deposit, with the rate and payment set at purchase.
  That month charges the new payment.
- Home equity becomes the new home's value minus the new mortgage. Total wealth includes that
  equity. Accessible savings stay a separate line, as [Home equity](home-equity.md) describes.
- Cash left above the emergency-fund target after the sale and purchase is saved the same way
  as a normal monthly surplus: the emergency fund keeps its target, and the extra cash goes to
  the ISA.

If the starting setup has remortgage settings, later remortgage months apply those settings to
the new loan. The remortgage pot stays for that purpose. A rent start has no remortgage
settings, so the new loan keeps the rate and payment set at purchase.

If the path stays put, that month keeps the old housing: rent, or the current home and its
mortgage payment. There is no later retry.

### Loan-to-value rate at purchase

The new loan takes the loan-to-value premium, because the price and the deposit are known.

- With saved interest-rate fits, the rate is that year's mortgage rate for the loan's
  loan-to-value band. A loan takes the lowest quoted band at or above its loan-to-value.
- Without those fits, the rate is the fixed assumptions' market mortgage rate plus the
  loan-to-value spread. The spread is -0.24 percentage points at or below 60%, -0.14 at or
  below 75%, zero at or below 85%, +0.15 at or below 90%, and +0.35 above 90%. **Superseded:** every run
  now needs saved fits. See [Data-driven market run](default-market-run.md).
- A supplied mortgage-rate path is the market rate before that premium or spread.

The loan is the largest amount that meets the payment limit at the rate for its own band. A
higher band is used only when the payment limit cannot support a loan inside a cheaper band.
There is no separate loan-to-value cap. A path may borrow the whole price if the payment limit
allows it, and the rate then uses the highest band. **Superseded**: income and loan-to-value limits now also cap the loan. See [New home price growth and lending limits](new-home-limits.md).

### Results

Results show the share of futures that could not buy. A future whose start month falls after
the simulation is not counted in that share. Results also keep the budget checks, so the
scaled price can be compared with the affordable budget on the same price basis. **Superseded** in part: the compared price is now the median price after house price growth. See [New home price growth and lending limits](new-home-limits.md).

## Sources

- The approved redesign of the life-event primitives, which buys a New home at a set price,
  sells the current home, repays its mortgage, and keeps the budget checks.
- The decision that selling costs default to 10% of the home value.
- The decision that a future that cannot afford the price stays put, and that results show the
  share that could not buy.
- The decision that the deposit and the costs come from sale proceeds and cash, then the
  savings pots, then the ISA, and that the remortgage pot stays for the mortgage.
- The decision that the new loan takes the loan-to-value premium at purchase.
- The decision that a New home requires a price, that the synthetic example uses the published
  mover average, and that a scenario holds one New home.
- [UK averages](../uk-averages.md), for the Great Britain former owner-occupier price of
  £335,551 in the October 2026 UK House Price Index.
- [Amounts for future events](future-amounts.md), [Rent housing](rent-housing.md),
  [Home equity](home-equity.md), [Savings drawdown](savings-drawdown.md),
  [Interest rate models](interest-rates.md), and [House price model](house-prices.md).
- [UK Stamp Duty Land Tax](https://www.gov.uk/stamp-duty-land-tax/residential-property-rates),
  as already coded for an England and Northern Ireland home mover.
- The repayment-loan formula already used for a mortgage payment and for the loan a payment
  can support.

Selling costs at 10% are a conservative default for estate-agent, legal, and other sale costs.
They are not fitted to sale data. The purchase is an accounting rule of the simulator.

## Parameters

The event type is `new_home`.

| Key | Meaning | If left out |
| --- | --- | --- |
| `price_gbp` | Price of the new home. Required, and greater than 0. | Rejected |
| `selling_cost_rate` | Share of the sold home's value paid as selling costs, from 0 to 1 | `0.10` |
| `max_monthly_mortgage_gbp` | Highest monthly mortgage payment, 0 or more | Required |
| `mortgage_term_months` | Term of the new mortgage, in months, greater than 0 | Required |
| `move_fees_gbp` | Moving costs other than property transaction tax, 0 or more | Required |
| `contingency_gbp` | Extra savings kept aside, 0 or more | Required |
| `amount_basis` | `today` or `start_month` | `today` |
| `earlier_checks` | Up to two earlier budget-check months | Required, and may be empty |

A rate outside 0 to 1, a missing price, or a second New home is rejected with an error that
names the scenario, the event, and the key.

```yaml
- id: home
  type: new_home
  name: Home
  timing: {start: 108, end: null}
  config:
    price_gbp: 335551.0
    selling_cost_rate: 0.10
    contingency_gbp: 15000.0
    max_monthly_mortgage_gbp: 2500.0
    mortgage_term_months: 300
    move_fees_gbp: 8000.0
    earlier_checks: [72, 84]
    amount_basis: today
```

The price is the published mover average. The other figures above are invented. The synthetic
example keeps its other New home fields and gains this price when the field is added. **Superseded:** this rule is now built.

## Worked examples

Unless stated otherwise, CPI is 3% a year in every month, `amount_basis` is `today`, the
selling-cost rate is 10%, the mortgage term is 300 months, and the entered later emergency-fund
target is £25,000.00 in today's money. Property transaction tax uses the England and Northern
Ireland home-mover bands. The loan figures use the repayment formula in the simulator. The
sale, owner, band-boundary, rent, cannot-afford, shortfall, and whole-price figures are already
in that month's money, including the later target after it has been carried forward. **Superseded** in part: the loan examples now hold only with `max_loan_to_income: null` and `max_ltv: 1.0`, or when neither limit binds. See [New home price growth and lending limits](new-home-limits.md).

- **Scaled amounts.** At month 108, a £335,551.00 price becomes £437,817.95, a £2,500.00
  payment limit becomes £3,261.93, £8,000.00 of fees become £10,438.19, and £15,000.00 kept
  aside becomes £19,571.60. The later emergency-fund target of £25,000.00 becomes £32,619.33.
  An earlier check at month 72 uses a price of £400,665.44. The selling-cost rate stays 10%. **Superseded** in part: the price now follows house prices. See [New home price growth and lending limits](new-home-limits.md).
- **Start-month basis.** With `amount_basis: start_month`, a £335,551.00 price at month 108
  stays £335,551.00.
- **Sale.** A home worth £520,000.00 has selling costs of £52,000.00. If £280,000.00 is still
  owed, the sale adds £188,000.00 to cash.
- **Owner purchase.** The same sale leaves cash at £192,000.00 when cash was £4,000.00. The
  savings pot holds £6,000.00, the ISA holds £15,000.00, and the remortgage pot holds
  £8,000.00. The reserve is the carried later target of £25,000.00 plus £18,000.00 kept aside,
  so usable funds are £170,000.00. The price is £650,000.00, fees are £9,000.00, and tax is
  £22,500.00. The payment limit is £3,200.00. At a market rate of 4.80%, the largest matching
  loan is £552,500.00 at 85% loan-to-value and 4.80%, with a payment of £3,165.81. The deposit
  is £97,500.00. The purchase needs
  £129,000.00, which cash covers. After that payment, cash is £63,000.00. The remortgage pot
  stays £8,000.00. Home equity becomes £97,500.00. Selling costs, fees, and tax reduce total
  wealth by £83,500.00.
- **Band boundary.** With a payment limit of £3,200.00, a loan of £558,467.18 would be 85.92%
  of £650,000.00 and would need the 90% rate, which that loan does not support. The purchase
  instead takes £552,500.00 at 85% and 4.80%.
- **Rent purchase.** A rent start has no sale. Cash is £80,000.00, the savings pot holds
  £20,000.00, and the ISA holds £50,000.00. The reserve is £40,000.00 in that month's money,
  so usable funds are £110,000.00. The price is £500,000.00, fees are £8,000.00, and tax is
  £15,000.00. The payment limit is £2,500.00. At a market rate of 4.80%, the loan is
  £429,789.12 at 4.95%, because 85.96% loan-to-value takes the 90% band. The deposit is
  £70,210.88. The purchase needs £93,210.88. Cash pays £80,000.00 and the savings pot pays
  £13,210.88. The ISA is unchanged. Rent stops. Fees and
  tax reduce total wealth by £23,000.00.
- **Cannot afford.** The same rent purchase with cash £20,000.00, a savings pot of £4,000.00,
  and an ISA of £10,000.00 cannot keep the £40,000.00 reserve and pay the purchase. The path
  stays in the rented home and pays that month's rent. If 12,500 of 50,000 paths cannot buy,
  the share that could not buy is 25.00%.
- **Sale shortfall.** A home worth £300,000.00 has selling costs of £30,000.00 and
  £295,000.00 still owed, a shortfall of £25,000.00. If cash, the savings pots, and the ISA
  together hold £10,000.00, the path stays put and does not sell.
- **Whole-price loan.** A £400,000.00 price with a £2,500.00 payment limit can support
  £421,327.51 at 5.15%. The loan is £400,000.00, the deposit is £0.00, and the payment is
  £2,373.45. The rate uses the spread above 90%. **Superseded**: by default the loan is now at most 95% of the price. See [New home price growth and lending limits](new-home-limits.md).
- **Missing price.** A New home with no price is rejected before the run.

## Expected effect

This note changes no engine or app behavior. `tests/golden_baseline.json` stays unchanged
while buying is still unbuilt. **Superseded:** this rule is now built. `tests/golden_baseline.json` includes its effect.

When buying is later built, a scenario with a New home can leave its current housing path.
Paths that buy turn accessible savings into home equity, and total wealth falls by selling
costs, moving fees, and property transaction tax. A rent path that buys also stops paying
rent, which raises later accessible savings by that rent and by the returns it would have
missed. A path that cannot buy stays on its current housing path. Ending wealth then mixes
buyers and non-buyers, so the share that could not buy belongs beside the wealth range.

The size follows the price, the sale, and the costs. In the owner example, transaction costs
are £83,500.00. In the rent example, they are £23,000.00, and each later month also saves the
rent. The synthetic example's current mixed-basis budgets at month 108 are £563,732 to
£580,454. Those budgets are not yet on one price basis, so they are not a purchase test. A
£335,551.00 price in today's money is about £437,817.95 at month 108 with 3% CPI, before
house-price moves and path-by-path inflation. **Superseded:** this rule is now built. Budgets now use one price basis. **Superseded** in part: the price now follows house prices. See [New home price growth and lending limits](new-home-limits.md).

Building the purchase will change the golden baseline, because the synthetic example has a
New home. That later change reports every golden field and the gaps between the example
scenarios. **Superseded:** this rule is now built.

## Limits

- One New home, tried once. A path that cannot buy does not try again, and a scenario cannot
  move twice.
- The payment limit is the only borrowing constraint. There is no income multiple and no
  separate loan-to-value cap. **Superseded**: income and loan-to-value limits now also cap the loan. See [New home price growth and lending limits](new-home-limits.md).
- Property transaction tax uses the home-mover bands for every purchase, including a first
  purchase from rent.
- Selling costs are a flat share of the sold home's value. They do not vary by sale price.
- Earlier budget checks keep today's rate inputs: a rent household uses the market rate with
  no loan-to-value premium, and a mortgage household uses its current loan rate. The purchase
  uses the new loan's own loan-to-value rate, so an earlier budget and the purchase rate can
  differ.
- The budget is a median. A price below that median can still fail on some paths, and a price
  above it can still succeed on some paths.
- A rent start that buys has no remortgage settings, so the new loan keeps its purchase rate.
- CPI carries the price forward. The home being sold follows house prices, which can move
  differently from consumer prices. **Superseded**: the price now follows house prices. See [New home price growth and lending limits](new-home-limits.md).
- Stamp duty thresholds stay at the figures in the country rules. They do not rise with
  inflation.
- The estate charge, rent before the purchase, and market models are unchanged by this rule.

## Reproducing

The scaled amounts use the month-108 factor `1.03 ** 9` and the month-72 factor `1.03 ** 6`.
Stamp duty is £2,500.00 on the slice from £125,000.00 to £250,000.00, then 5% up to
£925,000.00. The loan a payment supports, and the payment on a loan, are the simulator's
repayment formulas. The owner loan of £552,500.00 is 85% of £650,000.00, and its payment at
4.80% is £3,165.81. That owner loan uses a £3,200.00 payment limit. The rent loan of
£429,789.12 is the £2,500.00 payment at 4.95%. The later emergency-fund target uses the same
month factor as the other amounts: at month 108, £25,000.00 becomes £32,619.33. The published
mover price of £335,551.00 becomes £437,817.95 at month 108 and £400,665.44 at month 72. No
other historical data is used. **Superseded** in part: the price now follows house prices. See [New home price growth and lending limits](new-home-limits.md).

This note does not change the engine. A run of `configs/example_household.yaml` and
`configs/example_market.yaml` with 50,000 paths, 120 months, seed 2026, the estate charge off,
and NumPy 2.5.5 should still match `tests/golden_baseline.json`. **Superseded:** this rule is now built. A matching run uses
the synthetic fit set.
