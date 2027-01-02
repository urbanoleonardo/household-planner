# Tax on bonuses and share awards

Status: accepted.

This note replaces the flat tax rate on variable pay and the monthly pension limit. It also
replaces the tax and pension treatment of `full` pay in [Sign-on bonus](sign-on-bonus.md).

## Rule

The rule applies to jobs under `full` pay rules. **Variable pay** is the sum of the annual
bonus, vested RSUs, and sign-on bonus a member receives in one month.

**Year.** Each simulation year, months 0 to 11, 12 to 23, and so on, is one tax year. Two
running totals are kept for each member and path and reset at the start of each year: the
variable pay already taxed and the pension contributions already made. The totals belong to
the member, so they carry over when the member changes job during the year.

**Salary base.** The salary base is the current annual salary less the annual employee
contributions on it, including any extra contribution made to hold an income cap. This is the
same annual figure the simulator already uses to tax salary.

**Marginal tax.** The tax on an amount of variable pay is the Income Tax and employee National
Insurance on the salary base plus all variable pay taxed so far this year, including the new
amount, less the same charge without the new amount. The household receives the rest as cash
income in that month. Without salary sacrifice, National Insurance starts from gross salary.

**Income cap.** The cap applies to the salary base plus the year's taxed variable pay.

- Salary is capped as before: the part of annual salary above the cap, after the employee
  percentage, goes into the pension.
- When variable pay arrives and the cap is active, the part up to the cap is taxed and paid as
  cash. Only the part above the cap goes into the pension.
- That contribution follows the job's `salary_sacrifice` setting, as the extra contribution
  from salary does. With salary sacrifice it carries no Income Tax or National Insurance.
  Without it, the contribution is free of Income Tax and National Insurance is still charged.

**Pension allowance.** Each member has one allowance per simulation year, covering employee
and employer contributions.

- Regular monthly contributions from salary come first. Once they have used the whole
  allowance, the rest is taxed as variable pay.
- Variable pay above the cap can use only the allowance left after the contributions already
  made and the regular contributions expected for the remaining months of the year at the
  current monthly rate. Any part that does not fit is taxed as variable pay.

**Adjusted net income.** Each month, every member's job publishes that member's adjusted net
income for other events: the salary base plus the variable pay taxed so far this year. A
`flat_salary` job publishes the same measure, counting its gross bonuses. A member without a
job that month has an adjusted net income of 0.

**Other cases.** The employee and employer percentages apply only to salary. During parental
leave the salary base stays at the full annual salary, and variable pay is added on top of
leave pay. `flat_salary` jobs keep paying `bonus_net_share` of their bonuses, and their pension
contributions are not limited.

## Sources

- [GOV.UK Income Tax rates](https://www.gov.uk/income-tax-rates) for 2026/27: Personal
  Allowance £12,570, withdrawn by £1 for every £2 of adjusted net income over £100,000, and
  rates of 20% up to £50,270, 40% up to £125,140, and 45% above.
- [GOV.UK National Insurance rates](https://www.gov.uk/national-insurance/how-much-you-pay)
  for 2026/27: 8% between £12,570 and £50,270 a year and 2% above.
- [HMRC National Insurance Manual NIM02010](https://www.gov.uk/hmrc-internal-manuals/national-insurance-manual/nim02010):
  bonuses are earnings.
- [HMRC Employment Related Securities Manual ERSM20192](https://www.gov.uk/hmrc-internal-manuals/employment-related-securities/ersm20192)
  and [GOV.UK tax on employee share schemes](https://www.gov.uk/tax-employee-share-schemes):
  RSUs are employment rewards, and shares from schemes without tax advantages attract Income
  Tax and National Insurance.
- [HMRC adjusted net income](https://www.gov.uk/guidance/adjusted-net-income): taxable income
  less pension contributions.
- [GOV.UK pension annual allowance](https://www.gov.uk/tax-on-your-private-pension/annual-allowance):
  £60,000 per tax year across employee and employer contributions.
- [HMRC salary sacrifice guidance](https://www.gov.uk/guidance/salary-sacrifice-and-the-effects-on-paye)
  and [salary sacrifice reform from 6 April 2029](https://www.gov.uk/government/publications/salary-sacrifice-reform-for-pension-contributions-effective-from-6-april-2029).

## Parameters

The rule adds no config key. It reuses the rates and the £60,000 annual pension allowance of
the country's rules, and `salary_sacrifice` and the income cap on the job and member.

| Key | Treatment |
| --- | --- |
| `spillover_tax_rate` | The old flat rate in the market assumptions. A file that sets it still loads, and the value is ignored. |

## Worked examples

**No pension and no cap.** One payment of variable pay in the year:

| Salary | Variable pay | Tax and National Insurance | Rate | Cash |
| --- | --- | --- | --- | --- |
| £30,000 | £5,000 | £1,400.00 | 28.00% | £3,600.00 |
| £45,000 | £10,000 | £3,462.20 | 34.62% | £6,537.80 |
| £60,000 | £10,000 | £4,200.00 | 42.00% | £5,800.00 |
| £100,000 | £10,000 | £6,200.00 | 62.00% | £3,800.00 |
| £120,000 | £10,000 | £5,471.00 | 54.71% | £4,529.00 |
| £150,000 | £10,000 | £4,700.00 | 47.00% | £5,300.00 |

- **Two payments.** On £45,000, a £5,000 sign-on bonus in month 0 gives £3,600.00 of cash and
  a £5,000 bonus in month 3 gives £2,937.80. Together they equal the single £10,000 payment.
  The same £5,000 bonus in month 15, a new year, gives £3,600.00 again.
- **No salary sacrifice.** On £50,000 with a 10% employee contribution and no salary
  sacrifice, £5,000 of variable pay gives £3,883.80: £1,000 Income Tax and £116.20 National
  Insurance. Adjusted net income is £50,000.

The remaining examples use salary sacrifice unless stated and hold salary constant.

- **Below the cap.** £60,000 salary, 10% employee and 10% employer, cap £100,000. A £10,000
  sign-on bonus in month 0 adds nothing to the pension and gives £5,800 of cash. Adjusted net
  income is £64,000.
- **Partly above the cap.** £90,000 salary, 5% employee and 5% employer, cap £100,000. The
  salary base is £85,500. Of a £20,000 bonus in month 3, £14,500 is taxed and gives £8,410 of
  cash, and £5,500 goes into the pension, so that month's contribution is £6,250. Adjusted net
  income is £100,000. Without salary sacrifice, £110 of National Insurance on the £5,500
  lowers the cash to £8,300.
- **Fully above the cap.** £110,000 salary, 5% employee and 5% employer, cap £100,000. All of
  a £10,000 bonus in month 3 goes into the pension, so that month's contribution is
  £11,291.67 and the year's is £25,500.
- **One-off within the allowance.** £60,000 salary, 10% employee and 10% employer, cap
  £48,000. A £10,000 sign-on bonus in month 0 goes wholly into the pension, so that month's
  contribution is £11,500. The earlier monthly limit of £5,000 would have paid out £6,500.
- **Allowance used up.** £150,000 salary, 10% employee and 10% employer, cap £100,000.
  Regular contributions are £65,000 a year, so no allowance is left for variable pay. A
  £10,000 bonus in month 3 gives £3,800 of cash. The last £5,000 of regular contributions is
  taxed in month 11 and gives £1,900. The year's pension contributions are £60,000 and
  adjusted net income ends at £115,000.

## Expected effect

Without a cap, the change in cash is the variable pay times the difference between the old
flat rate and the marginal rate. Against a 42% flat rate, a basic-rate taxpayer keeps 14
points more, a higher-rate taxpayer the same, and a taxpayer between £100,000 and £125,140
keeps 20 points less. The wealth range widens a little for basic-rate taxpayers and narrows a
little above £100,000, because each extra pound of variable pay keeps more or less.

With a cap, variable pay below the cap moves from the pension to taxed cash, so wealth counted
before pension tax falls. Large one-off amounts above the cap now fit in the pension, so
wealth rises. A job with no variable pay and contributions within the allowance is unchanged. **Superseded:** pensions are now reported after an effective tax rate. See [Tax on pensions in later life](pension-tax.md).

The figures below come from a prototype of this rule on the example configs, with 50,000
paths, 120 months, seed 2026, NumPy 2.5.5, and the estate charge off. They compare the rule
with the engine before any other proposed change, and childcare support still depends on an
active cap. Each figure is the change in a median at the end of the run, in today's money. **Superseded:** childcare support now depends on income. See [Childcare support based on income](childcare-support.md).

| Scenario, UK fits in `fits/uk` | `end_liquid` | `end_pension` | `end_wealth_p50` |
| --- | --- | --- | --- |
| Offer A with income cap | +£32,678 | −£43,024 | −£10,487 |
| Offer A without income cap | +£5,896 | £0 | +£6,000 |
| Offer B with income cap | +£27,209 | −£32,802 | −£6,161 |
| Offer B without income cap | +£6,702 | £0 | +£6,632 |

With the synthetic fits in `app/models/example/fits` (version `synthetic-1`),
`end_wealth_p50` changes by −£9,976, +£5,448, −£5,773, and +£6,173 in the same order.

With the UK fits, the median paired lead of the capped scenario falls from £25,889 to £9,159
for Offer A and from £21,939 to £9,149 for Offer B. The remaining lead is childcare support.
Offer B's lead over Offer A, both capped, rises from £10,364 to £14,844. **Superseded:** the uncapped scenarios now also receive childcare support. See [Childcare support based on income](childcare-support.md).

To show a higher earner, the same run was repeated with a £98,000 starting salary for the
primary earner and a £100,000 cap. `end_wealth_p50` then changes by +£9,502, −£16,567,
+£15,689, and −£21,221, and the cap's lead rises from £53,967 to £80,267 for Offer A and from
£36,880 to £73,339 for Offer B.

## Limits

- The tax year is the simulation year, and the salary base assumes the current salary lasts
  all year. A job change, a raise, or parental leave during the year is not blended.
- National Insurance is charged on annual totals. Payroll charges it per pay period, so a
  basic-rate taxpayer usually pays less National Insurance on a large one-off bonus.
- A raise after variable pay has filled the room under the cap can push adjusted net income
  above the cap until the year ends.
- RSUs above the cap are treated as if their value could be paid into the pension on the same
  terms as salary. In practice this needs a separate contribution.
- Contributions above the allowance are paid out as taxed pay. Carry-forward, the tapered
  allowance for high incomes, and the limit of tax relief to earnings are not modeled.
- The £2,000 limit on National Insurance savings from salary sacrifice from April 2029 is not
  modeled.
- Rates are those for England, Wales, and Northern Ireland in 2026/27 and stay fixed in cash
  terms. Student loans, benefits in kind, and employer National Insurance on RSUs are left out.
- Adjusted net income includes only pay from the member's job.
