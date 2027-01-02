# Sign-on bonus

Status: accepted.

## Rule

A New job event can carry an optional sign-on bonus: a one-off amount before tax, in the same
currency as the job's salary. A New job is a job that starts during the simulation, including
an offer that starts in month 0. A current job in the starting setup has already paid any
sign-on bonus, so it has none, and a config that sets one on a current job is rejected.

**Timing.** The sign-on bonus is paid once, in the New job's start month, alongside that
month's salary. A New job that starts after the simulation ends pays nothing. Each New job pays
its own sign-on bonus, and the amount is kept if the job ends later.

**Amount.** The gross amount is the figure entered for the job's start month. It does not grow
with salary, has no random variation, and is not limited by the largest annual bonus. It is
paid whether or not the job has an annual bonus. When amounts for future events are carried
forward with inflation, the gross amount is the carried-forward figure.

**Tax and pension.** The sign-on bonus is treated like the annual bonus of the same job.

- **`full` pay rules, no income cap.** The household receives the gross amount less the flat
  `spillover_tax_rate` as cash income. **Superseded:** the bonus is taxed at the marginal rates above salary. See [Tax on bonuses and share awards](bonus-tax.md).
- **`full` pay rules, income cap active.** If the member's income cap is active in the start
  month, the whole gross amount is added to that month's pension contributions, even when the
  salary is below the cap. The contributions share the monthly pension limit, one twelfth of
  the country's annual allowance. Anything above the limit is paid out as cash less
  `spillover_tax_rate`. A cap that starts later or has already ended does not apply. **Superseded:** only the part above the cap goes into the pension, within the yearly allowance. The timing of the cap is unchanged. See [Tax on bonuses and share awards](bonus-tax.md).
- **`flat_salary` pay rules.** The household receives the gross amount times `bonus_net_share`
  as cash income. An income cap cannot apply to a `flat_salary` job.

The employee and employer pension percentages and the salary sacrifice setting apply only to
salary, so they do not change the sign-on bonus. If an annual bonus or RSU vesting falls in the
same month, both are paid and share the monthly pension limit. **Superseded:** a contribution from the bonus follows `salary_sacrifice`, and payments in one month share the yearly allowance. See [Tax on bonuses and share awards](bonus-tax.md).

**Parental leave.** The sign-on bonus is paid in full when the New job starts during parental
leave. Leave replaces only the salary part of pay, and the sign-on bonus is added on top, as
the annual bonus is. This holds for paid and unpaid leave under both pay rules.

When the annual bonus moves to the country's net pay calculation and a yearly pension
allowance, the sign-on bonus moves with it. **Superseded:** this has happened. See [Tax on bonuses and share awards](bonus-tax.md).

## Sources

- [HMRC Employment Income Manual EIM00700](https://www.gov.uk/hmrc-internal-manuals/employment-income-manual/eim00700):
  a payment to induce someone to take up employment is taxable as earnings.
- [HMRC National Insurance Manual NIM02010](https://www.gov.uk/hmrc-internal-manuals/national-insurance-manual/nim02010):
  bonuses are earnings for Class 1 National Insurance.
- [GOV.UK Income Tax rates](https://www.gov.uk/income-tax-rates) and
  [National Insurance rates](https://www.gov.uk/national-insurance/how-much-you-pay) for
  2026/27: 20%, 40%, and 45% Income Tax, and 8% and 2% employee National Insurance.
- [HMRC salary sacrifice guidance](https://www.gov.uk/guidance/salary-sacrifice-and-the-effects-on-paye):
  a bonus given up for an employer pension contribution carries no Income Tax or National
  Insurance for the employee.
- [GOV.UK pension annual allowance](https://www.gov.uk/tax-on-your-private-pension/annual-allowance):
  £60,000 per tax year.

## Parameters

| Key | Meaning | If left out |
| --- | --- | --- |
| `sign_on_bonus_gbp` | Gross sign-on bonus on a New job, 0 or more | `null`, meaning none |

The rule reuses `pay_rules` and `bonus_net_share` on the job, `spillover_tax_rate` in the market
assumptions, the member's income cap, and the country's annual pension allowance. A
`flat_salary` New job with a sign-on bonus needs `bonus_net_share`. **Superseded:** `spillover_tax_rate` is ignored. See [Tax on bonuses and share awards](bonus-tax.md).

```yaml
sign_on_bonus_gbp: 10000.0
```

## Worked examples

Each example uses a New job with a £60,000 salary, 10% employee and 10% employer pension
contributions, no annual bonus, and no RSUs. `spillover_tax_rate` is 42% and the annual pension
allowance is £60,000, so the monthly pension limit is £5,000. The income cap is £48,000 a year,
which makes the salary's pension contributions £1,500 a month: £6,000 employee, £6,000 extra
sacrifice, and £6,000 employer, divided by 12. **Superseded:** there is no flat rate or monthly limit. The cash examples still hold at the 42% marginal rate. See [Tax on bonuses and share awards](bonus-tax.md).

- **Cash.** A £10,000 sign-on bonus on a job starting in month 0 adds £5,800 of cash income in
  month 0 and nothing in later months. On a job starting in month 6, the £5,800 arrives in
  month 6.
- **Income cap.** With the cap active, a £2,000 sign-on bonus raises that month's pension
  contribution from £1,500 to £3,500 and adds no cash.
- **Above the pension limit.** With the cap active, a £10,000 sign-on bonus raises the pension
  contribution to £5,000. The remaining £6,500 is paid as £3,770 of cash. **Superseded:** the whole bonus fits in the yearly allowance, so the contribution is £11,500. See [Tax on bonuses and share awards](bonus-tax.md).
- **Salary below the cap.** With a £100,000 cap active, a £2,000 sign-on bonus still goes into
  the pension, raising the contribution from £1,000 to £3,000. **Superseded:** pay below the cap is taxed and paid as cash. See [Tax on bonuses and share awards](bonus-tax.md).
- **Cap ended.** A job starting in month 6, the month the cap ends, pays £5,800 of cash on a
  £10,000 sign-on bonus.
- **With an annual bonus.** With the cap active, a 5% annual bonus of £3,000 in the start month
  brings contributions to £4,500. A £2,000 sign-on bonus then adds £500 to the pension and
  £870 of cash from the £1,500 above the limit. **Superseded:** the sign-on bonus adds the full £2,000 to the pension. See [Tax on bonuses and share awards](bonus-tax.md).
- **Flat salary.** Under `flat_salary` with `bonus_net_share` of 0.6, a £10,000 sign-on bonus
  adds £6,000 of cash income.
- **Parental leave.** A job with `paid_parental_leave_weeks` of 0 starts in month 12, the first
  month of a parental leave that pays £750 a month after paid leave. With a £10,000 sign-on
  bonus it gives £6,550 of cash income that month, or £6,750 under `flat_salary` with
  `bonus_net_share` of 0.6. With `paid_parental_leave_weeks` of 12, month 12 is paid leave, and
  the same sign-on bonus adds £5,800 to the usual pay.

## Expected effect

A New job without a sign-on bonus behaves exactly as before. With one, wealth rises by the
amount kept after tax, plus the returns it earns until the end of the simulation. Without an
income cap the gain is in accessible savings. With an active cap, the part that fits under the
monthly pension limit is in the pension and the rest is in accessible savings. **Superseded:** only the part above the cap that fits in the yearly allowance is in the pension. The figures below were measured under the earlier tax rules. See [Tax on bonuses and share awards](bonus-tax.md).

On the synthetic example configs, with the synthetic fit set, 50,000 paths, 120 months, seed
2026, and the estate charge off, a £10,000 sign-on bonus on the primary earner's offer in
month 0 changes the medians at the end of the simulation in today's money by:

| Scenario | `end_liquid` | `end_pension` | `end_wealth_p50` |
| --- | --- | --- | --- |
| Offer A with income cap | +£5,076 | +£7,048 | +£12,188 |
| Offer A without income cap | +£9,378 | £0 | +£9,590 |
| Offer B with income cap | +£5,281 | +£6,872 | +£12,011 |
| Offer B without income cap | +£9,577 | £0 | +£9,566 |

Each column is the change in its own median, so the first two need not add up to the third.
The same £10,000 on the partner's `flat_salary` job, treated as a New job in month 0 with
`bonus_net_share` of 0.6, raises `end_wealth_p50` by £9,942 in Offer A without income cap.
A £10,000 sign-on bonus on a New job that replaces Offer A without income cap in month 60
raises it by £6,486. The gain on each path varies with the investment returns that path earns.

## Limits

- The flat tax rate matches a higher-rate taxpayer, 40% Income Tax plus 2% National Insurance.
  It overstates the tax on a basic-rate taxpayer and understates it between £100,000 and
  £125,140, where the Personal Allowance is withdrawn, and above that. **Superseded:** marginal rates now apply. See [Tax on bonuses and share awards](bonus-tax.md).
- Under an income cap the whole sign-on bonus is treated as a pension contribution free of
  Income Tax and National Insurance, which assumes the employer allows it to be sacrificed. **Superseded:** only the part above the cap goes into the pension, on the job's `salary_sacrifice` terms. See [Tax on bonuses and share awards](bonus-tax.md).
- The monthly pension limit sends most of a large sign-on bonus under a cap to cash, even when
  the year's contributions stay within the annual allowance. **Superseded:** the allowance applies per simulation year. See [Tax on bonuses and share awards](bonus-tax.md).
- The bonus is paid in one sum in the start month. Instalments, later payment dates, and
  repayment if the employee leaves early are not modeled.
- The sign-on bonus is a fixed input, so it adds no uncertainty of its own.
