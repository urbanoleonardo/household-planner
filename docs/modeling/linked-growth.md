# Linked growth for pay and spending

Status: accepted.

## Rule

Pay and each spending item can carry one optional `GrowthSetting`. Without it, the item behaves
as before.

- **Fixed.** The amount grows by a set yearly rate. A rate of 0% keeps the set amount unchanged.
- **Linked.** The amount grows by an economic driver's simulated growth on each path plus or
  minus a margin the user sets. CPI is the first driver.

Pay rises once a year on each anniversary of the job's start. A linked raise is the driver's
growth over the 12 months before that anniversary plus the margin. A `flat_salary` job with a
growth setting also grows.

Spending grows every month from the start of the simulation, including for a child or spending
goal that starts later. Its yearly growth over that time is the driver's yearly growth over the
same time plus the margin. Childcare support and a reserve goal's target stay at the figure
entered.

Personal variation is off unless the setting turns it on.

- **Raises.** A normal draw is added to each yearly raise, and the raise carries forward.
- **Spending.** Each month's amount is the grown level times one plus a normal draw. The draw
  does not change the level, so spending does not drift. Living costs keep their floor for that
  month only.
- **One-off costs.** Each month holds the expected cost, which is the yearly frequency divided
  by 12 times the midpoint of the smallest and largest cost, scaled by growth. Turning variation
  on scales the original random one-off costs instead.
- **Bonus.** A job with a growth setting pays its bonus at target. `bonus_variation` turns the
  original random bonus on or off for any job.

## Sources

- This is a design choice of Household Planner and is not fitted to data. Economic drivers such
  as inflation are fitted to historical data, while pay and spending are the household's own
  inputs. The user enters each amount and chooses whether it grows at a set rate or follows an
  economic driver plus or minus a margin. Personal variation stays off by default, so the
  outcome range reflects the economy and the links the user chose. Personal risks, such as a
  lower bonus, can be explored as separate scenarios.
- [ONS consumer price inflation](https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/d7bt/mm23)
  for the CPI driver, whose fitted model is described in the [inflation note](inflation.md).

## Parameters

| Key | Meaning | If left out |
| --- | --- | --- |
| `mode` | `fixed` or `linked` | Required |
| `rate` | Yearly rate for `fixed`, or the margin for `linked`, as a decimal above -1 | Required |
| `driver` | Driver followed by `linked`. Only `cpi` is available | `cpi` |
| `variation_std` | Standard deviation of personal variation, 0 or more | 0 |

The setting goes in `growth` on `job`, `child`, and `spending_goal` events, and in
`living_growth`, `fixed_bills_growth`, `discretionary_growth`, and `shock_growth` under
`spending`. A job also accepts `bonus_variation`.

```yaml
growth: {mode: linked, driver: cpi, rate: 0.01}
```

## Suggested defaults when the setting is turned on

| Item | Suggested setting |
| --- | --- |
| Pay raises | Fixed raise, with CPI plus a raise as an option |
| Bonus | Paid at target |
| Living costs | Follow CPI |
| Discretionary spending | Follow CPI |
| Fixed bills | Follow CPI plus a user-set margin |
| Childcare fees | Follow CPI |
| Spending goals | Follow CPI |
| One-off costs | The expected yearly amount, following CPI |

Personal variation starts off for all of them. Spending goals take the same CPI default as other
spending.

## Worked examples

- **Fixed raise.** A £50,000 salary with a fixed 3% raise becomes £51,500 after one year.
- **Linked raise.** A £50,000 salary linked to CPI plus 1% becomes £52,000 after a year in which
  CPI rose 3%.
- **Linked spending.** £1,000 of monthly spending linked to CPI minus 1% is £1,020 in the twelfth
  month of a year in which CPI rose 3%.
- **One-off costs.** With 0.1 costs a year between £1,000 and £3,000, the expected monthly cost
  is 0.1 / 12 × £2,000 = £16.67. After a year of 3% CPI it is £17.17.

## Expected effect

Configs without the setting are unchanged. When this note was written, the setting removed an
upward drift in living costs, which raised wealth while the width of the outcome range changed
little. [Living costs and rent growth](living-costs.md) has since removed that drift without the
setting.

On the synthetic example configs, with the synthetic fit set, 50,000 paths, 120 months, and
seed 2026, the baseline is the example as configured. Personal variation stays off. Each later
column sets the primary earner's growth and pays that job's bonus at target.

| Scenario | Baseline `end_wealth_p50` | Fixed raise at today's mean | CPI plus 1% |
| --- | --- | --- | --- |
| Offer A with income cap | £680,320 | £680,633 | £663,968 |
| Offer A without income cap | £655,848 | £656,301 | £639,841 |
| Offer B with income cap | £691,179 | £692,330 | £674,195 |
| Offer B without income cap | £670,501 | £670,816 | £652,587 |

For Offer A with income cap, the p10 to p90 range moves from £470,129–£961,548 to
£470,573–£962,619 with the fixed raise and £464,805–£930,080 with CPI plus 1%.

## Limits

- Growth is a steady yearly rate. It does not model promotions, price jumps, or caps on rises.
- Linked spending adds the margin to the driver's average yearly growth since the start, which
  can differ slightly from adding it year by year.
- Personal variation is independent from one draw to the next.
- A bonus cannot yet follow market returns.
