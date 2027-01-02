# Amounts for future events

Status: accepted.

## Rule

An event that starts later can state its amounts in today's money. Today's money means prices at
the start of the simulation. Inflation carries each amount forward to the event's start month,
and from there the amount follows its own growth.

The factor for a start month `s` is the CPI index accumulated over months `0` to `s - 1` on each
simulated path:

`factor = product of (1 + monthly CPI) over months 0 to s - 1`

In month `s` this is `Inflation.cumulative / (1 + Inflation.monthly)`. The factor is 1 at month
0. The amount at the start is the entered amount times the factor. The factor is taken once, in
the resolved start month, and is not updated later. The rule adds no random draws.

### Basis of the amounts

Each event covered by this rule stores one `amount_basis` for all of its covered amounts.

- `today`: the amounts are in today's money and are scaled by the factor.
- `start_month`: the amounts are in the money of the event's start month and are used as entered.

### New job

The base salary, the sign-on bonus, and the RSU grant are scaled.

- **Salary.** The job starts at the scaled salary under both `full` and `flat_salary` pay rules.
  Yearly raises apply to that salary on each anniversary of the job's start. A raise linked to
  CPI counts only the CPI since the job started. The annual bonus and pension contributions are
  shares of salary, so they follow the scaled salary.
- **Sign-on bonus.** The scaled gross amount is paid by the sign-on bonus rules.
- **RSU grant.** The grant in US dollars is scaled by the same CPI factor. Vesting and valuation
  then apply to the scaled grant as before.

A current job starts at month 0, so its amounts are already in today's money and it needs no
`amount_basis`.

### Spending change

The monthly amount of a Spending change that adds or changes a spending item is scaled. Stopping
an item has no amount.

The item's own growth counts from the Spending change's start month. In month `m`, growth covers
`m - s + 1` months, so the start month includes one month of growth, as month 0 does for an item
in the starting setup. Linked growth uses the driver's index relative to its value at the start
of month `s`. The amount in month `m` is the scaled amount times that growth. An item that
follows CPI with no margin therefore equals the entered amount times the CPI index through
month `m`.

### New home

The price, the highest monthly mortgage payment, the moving fees, and the extra savings kept
aside are scaled. The mortgage term is not an amount and is unchanged. **Superseded** in part: the price now follows house prices. See [New home price growth and lending limits](new-home-limits.md).

- The purchase in the start month uses the factor for that month.
- An earlier budget check uses the factor for the check month, because inflation up to the start
  month is not yet known then.
- Scaled amounts are in the money of the month that uses them, so the purchase and each budget
  check compare them with balances in that same month's money.

New home adopts this rule when buying the home is built. Until then its budget checks keep their
current inputs. **Superseded:** buying is now built, and New home follows this rule. See [New home purchase](new-home.md).

### Amounts that stay at the figure entered

The income cap and childcare support stay at the figure entered. Tax thresholds, the pension
allowance, and property tax bands also stay as the country rules set them.

Other amounts keep their current treatment. Childcare fees and the costs after childcare already
grow from the start of the simulation. Parental leave pay, savings for a child, savings pots, and
the current home and mortgage are unchanged by this rule.

### Existing configs

Converting an earlier config stores `amount_basis: start_month` on each New job, so a job that
starts after month 0 keeps its previous results. A New job or Spending change that leaves out
`amount_basis` is read as `start_month`. A New home that leaves out `amount_basis` is read as
`today`. Saving a config writes the basis of each covered event.

New home events carried over from before this rule also store `start_month`.

An event newly created in the app stores `today`, even when its other values are copied from an
existing event. A copy of a scenario keeps each event's basis. The app shows which basis an event
uses and lets the user change it.

### Illustrative figure

Before a run, the app can show an illustrative amount for the start month. It is the entered
amount times a typical factor, which the simulator computes from the market assumptions. The
simulation itself always uses each path's own factor.

- With the fixed assumptions, the typical factor compounds `cpi_path`, limited to `cpi_bounds`,
  over months `0` to `s - 1`. **Superseded:** the app now computes this figure only from a saved CPI fit.
- With a saved CPI fit, each parameter draw follows its expected yearly CPI from the latest
  observed value without shocks: `next = mean + persistence * (current - mean)`. The typical
  factor is the median of those compounded paths.

## Sources

- The approved redesign of the life-event primitives, which enters amounts for future events in
  today's money and carries them forward with inflation.
- [ONS consumer price inflation](https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/d7bt/mm23)
  for CPI.
- The [inflation model](inflation.md) and the [linked growth](linked-growth.md) note.

## Parameters

| Key | Meaning | If left out |
| --- | --- | --- |
| `amount_basis` | `today` or `start_month`, on a New job, Spending change, or New home | `start_month` on a New job or Spending change; `today` on a New home |

Any other value is rejected with an error that names the scenario, the event, and the key. The
factor uses the run's CPI, from the fixed assumptions, a saved fit, or supplied market paths. **Superseded:** for the fixed assumptions: every run now needs saved fits. See [Data-driven market run](default-market-run.md).

```yaml
amount_basis: today
```

## Worked examples

Unless stated otherwise, CPI is 3% a year in every month and `amount_basis` is `today`.

- **Month 0.** A £50,000 salary for a job that starts at month 0 stays £50,000.
- **Salary.** A £50,000 salary for a job that starts at month 12 becomes £51,500. At month 6 it
  becomes £50,744.46, and at month 24 it becomes £53,045.
- **Fixed raise.** The £51,500 salary with a fixed 2% raise becomes £52,530 at month 24.
- **Linked raise.** The £51,500 salary linked to CPI plus 1% becomes £53,560 at month 24.
- **Flat salary.** A `flat_salary` job with a £50,000 salary that starts at month 12 pays
  £51,500 a year.
- **Sign-on bonus.** A £5,000 sign-on bonus for a job at month 12 is £5,150 before tax.
- **RSU grant.** A US$20,000 grant for a job at month 12 becomes US$20,600. Vesting over 4 years
  at £0.80 per dollar and a value multiplier of 1, each yearly vest is worth £4,120.
- **Falling prices.** With CPI at -1% for a year, a £50,000 salary at month 12 becomes £49,500.
- **Income cap.** An £80,000 salary for a job at month 12 becomes £82,400. With no employee
  pension contribution and an £80,000 income cap, the extra yearly sacrifice is £2,400.
- **Childcare support.** In month 24, a £1,000 childcare fee is £1,063.52, and £150 of support
  leaves £913.52 to pay.
- **Spending change.** A £200 monthly amount from month 12 is scaled to £206. With fixed 6%
  growth it is £207.00 in month 12 and £218.36 in month 23. Following CPI with no margin, it is
  £206.51 in month 12.
- **New home.** At month 60, a £400,000 price becomes £463,709.63, a £2,500 payment limit
  becomes £2,898.19, £8,000 of fees become £9,274.19, and £15,000 kept aside becomes £17,389.11.
  An earlier budget check at month 48 uses a price of £450,203.52. **Superseded** in part: the price now follows house prices. See [New home price growth and lending limits](new-home-limits.md).
- **Start-month basis.** With `amount_basis: start_month`, a £50,000 salary at month 12 stays
  £50,000.
- **Illustrative figure.** With the example market assumptions, the typical factor at month 24
  is 1.03 × 1.028 = 1.05884, so a £90,000 salary is shown as about £95,296. **Superseded:** the app now computes this figure only from a saved CPI fit.

## Expected effect

The synthetic example configs are unchanged, because their jobs start at month 0. Converted
configs are unchanged. With `today`, a later New job pays more when prices rise, which raises
wealth. A later Spending change or New home costs more when prices rise.

The factor's 10th, 50th, and 90th percentiles, with 50,000 paths and seed 2026:

| Start month | Fixed assumptions | Saved CPI fit |
| --- | --- | --- |
| 12 | 1.0239 / 1.0300 / 1.0362 | 1.0062 / 1.0288 / 1.0513 |
| 24 | 1.0480 / 1.0589 / 1.0702 | 1.0143 / 1.0548 / 1.0975 |
| 60 | 1.1080 / 1.1334 / 1.1606 | 1.0435 / 1.1306 / 1.2285 |

**Superseded:** for the fixed assumptions column: every run now needs saved fits. See [Data-driven market run](default-market-run.md).

In a variant of the example, the primary earner holds Offer B from month 0 and moves to Offer A
at month 24. Median wealth after 120 months, in today's money, with the synthetic fit set,
50,000 paths, and seed 2026:

| Scenario | CPI | `start_month` | `today` | Change |
| --- | --- | --- | --- | --- |
| With income cap | Saved fit | £660,072 | £679,190 | +£19,118 |
| Without income cap | Saved fit | £636,822 | £655,441 | +£18,619 |

While an income cap applies, the extra salary goes into the pension, because the cap stays at
the figure entered.

## Limits

- CPI stands in for every covered amount. Pay, share awards, and house prices can move
  differently from consumer prices before the event starts. **Superseded** in part: the price now follows house prices. See [New home price growth and lending limits](new-home-limits.md).
- The RSU grant is in US dollars and is scaled by UK CPI. With saved investment fits, the
  exchange rate has also moved by the job's start, so the grant's value in pounds changes by
  both.
- Tax and benefit amounts do not rise with inflation, so a scaled salary can cross a threshold
  that the entered salary did not.
- One basis covers every amount of an event.
- The illustrative figure is a single typical value and does not show the range of outcomes.

## Reproducing

The saved CPI fit comes from
`uv run python -m household_planner.inflation_model <folder outside the repository>` with 4,000
draws and seed 2026, using `MM23-D7BT-2026-12-16`. The variant copies Offer B's job into each
Offer A scenario as a separate job from month 0 to month 24 and starts Offer A's job at month 24.
Both jobs keep that scenario's income cap setting. Runs use the synthetic fit set, the estate
charge off, 50,000 paths, 120 months, and seed 2026.
