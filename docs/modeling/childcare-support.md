# Childcare support based on income

Status: accepted.

This note replaces the rule that paid childcare support only while an income cap was active.

## Rule

In each month of a child's childcare period, and separately in each future, the household
receives the entered childcare support when both of these hold:

1. Every adult holds a job that month.
2. Every adult's adjusted net income is at or below the country's limit, £100,000 in the UK.

If either fails, the household receives no support that month in that future.

- Adjusted net income is the figure published for each adult under
  [Tax on bonuses and share awards](bonus-tax.md): the current annual salary less employee
  pension contributions, plus the bonuses and share awards taxed so far in the simulation year.
- An income cap matters only through that figure. A household under the limit receives
  support without a cap, and a capped household loses it when income is still above the limit.
- A current job or a New job counts from its start month until it ends, under either pay
  rule and at any salary. A job paused or removed by the job-loss case in
  [Stress cases](stress-cases.md) does not count while the adult is out of work.
- An adult on parental leave still holds their job.
- An amount up to half a penny over the limit counts as at the limit, so that rounding in a
  cap set exactly at the limit cannot remove support.

The rest is unchanged. Support is a fixed monthly amount that does not grow with inflation,
it is subtracted from that month's childcare fee, and the cost cannot fall below zero. Each
child's support is tested on its own against the same incomes.

## Sources

- [GOV.UK Tax-Free Childcare eligibility](https://www.gov.uk/tax-free-childcare/check-if-youre-eligible):
  a claim fails if the claimant's or the partner's expected adjusted net income for the
  current tax year is over £100,000. Each parent must usually work and expect to earn at
  least £2,643.68 over three months if aged 21 or over.
- [GOV.UK Tax-Free Childcare](https://www.gov.uk/tax-free-childcare): £2 for every £8 paid,
  up to £2,000 a year per child. Details are reconfirmed every three months.
- [GOV.UK Free Childcare for Working Parents](https://www.gov.uk/free-childcare-if-working/check-youre-eligible):
  the same £100,000 test applies to 30 funded hours a week in England.
- [HMRC adjusted net income](https://www.gov.uk/guidance/adjusted-net-income): pension
  contributions reduce adjusted net income.

## Parameters

The rule adds no config key.

| Parameter | Meaning | Value |
| --- | --- | --- |
| Income limit | Highest adjusted net income per adult that keeps support | £100,000 in the UK country rules |
| `childcare_support_monthly_gbp` | Monthly support on the child event | Entered by the user |

The fee should be the cost without the support being tested, and the support should be the
monthly value of everything lost above the limit. That can include Tax-Free Childcare and
funded hours that depend on income. A fee that already has funded hours taken off, combined
with support for Tax-Free Childcare alone, understates the cost of going over the limit.

## Worked examples

Each example uses a £1,000 monthly fee, £150 of support, no inflation, and salary sacrifice.

- **Under the limit, no cap.** Two adults each earn £40,000. The cost is £850.
- **At the limit.** One adult has adjusted net income of exactly £100,000. The cost is £850.
  At £100,001 it is £1,000.
- **Either adult.** One adult has £60,000 and the other £110,000. The cost is £1,000.
- **Tested per adult.** Two adults with £90,000 each, £180,000 together, pay £850.
- **Pension contributions.** An adult with a £104,000 salary and a 5% employee contribution
  has adjusted net income of £98,800 and pays £850.
- **Cap.** An adult with a £120,000 salary and a £100,000 cap pays £850. With a £110,000 cap
  the same adult pays £1,000.
- **Bonus during the year.** An adult earns £95,000 and receives a £10,000 bonus in month 3
  with no cap. The cost is £850 in months 0 to 2, £1,000 in months 3 to 11, and £850 again in
  month 12. With a £100,000 cap it is £850 in every month.
- **One working adult.** One adult earns £50,000 and the other has no job. The cost is
  £1,000. If the second adult starts a job in month 6, the cost is £850 from month 6.
- **Job ends.** If one adult's job ends at month 20 and no other job follows, the cost is
  £850 through month 19 and £1,000 from month 20.
- **Single adult.** The only adult in the household earns £50,000. The cost is £850.
- **Parental leave.** An adult on parental leave from a £40,000 job still counts as holding
  it, so the cost is £850.
- **Support above the fee.** With a £100 fee and £150 of support, the cost is £0.

## Expected effect

When every adult works, a household under the limit without a cap gains the support for each
childcare month, plus the returns on it. A household that stays over the limit without a cap
is unchanged, and so is one whose cap holds income at or below the limit. A household with a
cap above the limit, or whose allowance is too small to hold the cap, loses the support it
used to receive.

In months when any adult has no job, a household without a cap is unchanged and receives
nothing. A household with an active cap loses the support for each of those months, plus the
returns on it. This includes childcare months that fall in a period of job loss.

Near the limit, support now varies between futures. That widens the wealth range slightly and
makes the lead of a capped scenario depend on how often the uncapped one crosses the limit.

The figures below come from a prototype on the example configs, with 50,000 paths, 120
months, seed 2026, NumPy 2.5.5, and the estate charge off. The comparison is with the engine
after the change in [Tax on bonuses and share awards](bonus-tax.md) and before other proposed
changes. The example child receives £150 a month for 48 months, £7,200 in all, and both adults hold a job
throughout. Each figure is
the change in a median at the end of the run, in today's money.

| Scenario | `end_wealth_p50`, UK fits in `fits/uk` | `end_wealth_p50`, synthetic fits |
| --- | --- | --- |
| Offer A with income cap | £0 | £0 |
| Offer A without income cap | +£9,430 | +£8,894 |
| Offer B with income cap | £0 | £0 |
| Offer B without income cap | +£9,493 | +£8,760 |

The synthetic fits are in `app/models/example/fits`, version `synthetic-1`. The gain is in
accessible savings. The median paired lead of each capped scenario falls from about £9,150 to
£0 with the UK fits and from about £8,770 to £0 with the synthetic fits, because the example
income almost never reaches its £70,000 cap.

With a £98,000 starting salary for the primary earner, a £100,000 cap, and the UK fits, the
uncapped earner is over the limit for nearly all of the childcare period. `end_wealth_p50`
changes by less than £500 in every scenario, and the cap's lead stays near £80,300 for Offer A
and £72,800 for Offer B.

## Limits

- Holding a job stands in for the minimum earnings test. A job that pays less than the
  minimum still qualifies, and the exceptions that let a non-working partner qualify, such as
  receiving Carer's Allowance, are not modeled.
- Support starts and stops in the month a job does. The schemes can start before a return to
  work and continue for a while after a job ends.
- Income is tested monthly on what is known so far. The schemes use expected income for the
  whole tax year, so a bonus expected later in the year would remove support from the start.
- Every adult in the household is treated as a parent or partner.
- Support is one fixed amount for the whole childcare period. It does not follow the 20%
  top-up rate, the yearly maximum, or the different ages at which each scheme applies.
- The £100,000 limit stays fixed in cash terms, so more households cross it in long runs.
- Child Benefit and its charge above £60,000, Universal Credit childcare, and the separate
  funded-hours schemes in Scotland, Wales, and Northern Ireland are not modeled.
