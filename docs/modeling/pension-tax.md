# Tax on pensions in later life

Status: accepted.

## Rule

Pension balances are reported after an effective tax rate that stands for the tax paid when
the pension is drawn in retirement. The rate is one share for the whole household and defaults
to 15%.

```text
reported pension = pension balance × (1 − rate)
total wealth     = accessible savings + reported pension + home equity
```

The 15% default is the 20% basic rate of Income Tax on the 75% of a pension that is taxable
after the 25% tax-free share.

- The simulator keeps growing and funding the pension before tax. The rate is applied only
  when results are reported, so no cash moves and nothing else in the simulation changes.
- The same rate applies to every reported pension balance: the summary `end_pension`, each
  future's pension, the monthly pension for the household and for each member, and each
  person's ending pension. Total wealth in each of those views uses the reported pension, so
  the parts add up in every future.
- Pension added and wealth added for each person subtract the starting pension after the same
  rate.
- Monthly pension contributions and the balances in a detailed trace of the simulation stay
  before tax.
- Comparisons between scenarios use the reported figures.
- A rate of 0 gives the same results as before this rule.

## Sources

- [GOV.UK tax when you get a pension](https://www.gov.uk/tax-on-pension/tax-free): up to 25%
  of a pension can usually be taken tax-free, and the rest is taxed as income.
- [GOV.UK lump sum allowance](https://www.gov.uk/tax-on-your-private-pension/lump-sum-allowance):
  tax-free lump sums are limited to £268,275 in total, which is 25% of £1,073,100.
- [GOV.UK Income Tax rates](https://www.gov.uk/income-tax-rates) for 2026/27: Personal
  Allowance £12,570, basic rate 20%, higher rate 40% above £50,270.
- [GOV.UK new State Pension](https://www.gov.uk/new-state-pension/what-youll-get): the full
  rate is £241.30 a week, about £12,548 a year, which uses nearly all of the Personal
  Allowance. Private pension income on top of it is therefore mostly taxed from the first
  taxable pound.

## Parameters

| Key | Meaning | If left out |
| --- | --- | --- |
| `pension_tax_rate` | Effective tax rate on all pension balances, a top-level key in the household config, from 0 to 1 | `0.15` |

```yaml
pension_tax_rate: 0.15
```

A household that expects to pay the higher rate on all taxable withdrawals can use 0.30. One
that expects withdrawals within the Personal Allowance can use a lower rate.

## Worked examples

- **Default.** A £60,000 pension is reported as £51,000. This matches taking £15,000 tax-free
  and paying 20% on the other £45,000, which is £9,000.
- **Total wealth.** £100,000 of accessible savings, a £200,000 pension, and £150,000 of home
  equity give £420,000 at 15% and £450,000 at 0%.
- **Per person.** Two adults have pensions of £200,000 and £100,000 and share £100,000 of
  savings, with no home. At 15% their wealth is £220,000 and £135,000, which add up to the
  household's £355,000.
- **Pension added.** A pension that grows from £100,000 to £140,000 adds £34,000 at 15%.
- **Higher rate.** A £200,000 pension at 30% is reported as £140,000.
- **Break-even.** Moving £10,000 of pay into the pension instead of taking it as cash taxed at
  42% gives £8,500 after later tax against £5,800. The two are equal at a pension tax rate of
  42%. Against cash taxed at 28%, the pension gives £8,500 against £7,200.
- **Ranking.** Scenario X ends with £100,000 of savings and a £100,000 pension. Scenario Y
  ends with £110,000 of savings and an £88,000 pension. At 0%, X leads by £2,000. At 15%, X
  has £185,000 and Y has £184,800. At 30%, Y leads by £1,600.

## Expected effect

Each future's wealth falls by the rate times its pension. Accessible savings, home equity,
child savings, home budgets, and the chance of low cash do not change. The wealth range
narrows in pounds because the spread of pension outcomes shrinks by the same share.

The gap between two scenarios moves by the rate times the difference in their pensions,
against the scenario with the larger pension. Scenarios with equal pensions keep their gap.

The figures below come from a prototype on the example configs, with 50,000 paths, 120
months, seed 2026, NumPy 2.5.5, and the estate charge off. They compare 15% with 0% after the
changes in [Tax on bonuses and share awards](bonus-tax.md) and
[Childcare support based on income](childcare-support.md), and before other proposed changes.
Each figure is the change in a percentile at the end of the run, in today's money. With and
without the cap, each offer gives the same figures.

| Scenario | `end_wealth_p10` | `end_wealth_p50` | `end_wealth_p90` |
| --- | --- | --- | --- |
| Offer A, UK fits in `fits/uk` | −£20,248 | −£25,129 | −£32,626 |
| Offer B, UK fits in `fits/uk` | −£22,979 | −£28,648 | −£37,406 |
| Offer A, synthetic fits | −£18,591 | −£23,276 | −£31,705 |
| Offer B, synthetic fits | −£21,505 | −£26,617 | −£35,435 |

The synthetic fits are in `app/models/example/fits`, version `synthetic-1`. With the UK fits,
Offer B's median paired lead over Offer A falls from £14,844 to £11,572, and its chance of
finishing ahead falls from 97.1% to 94.0%. At 30% the lead is £8,304 and the chance 88.0%.

With a £98,000 starting salary for the primary earner, a £100,000 cap, and the UK fits, the
cap's median lead falls from £80,267 to £62,348 for Offer A and from £72,827 to £55,972 for
Offer B. At 30% the leads are £44,347 and £38,993. The cap stays ahead in every future.

## Limits

- One flat rate ignores how much is drawn each year. It is too high for withdrawals covered by
  the Personal Allowance, for example before the State Pension starts, and too low when
  withdrawals reach the higher rate.
- The £268,275 limit on tax-free cash is not applied, so 15% understates tax on a pension
  above £1,073,100 per person.
- All adults share one rate.
- The rule does not discount for the years until the pension can be accessed.
- Reported pensions are lower than provider statements. Set the rate to 0 to compare them.
  Forecast snapshots keep full pension balances, so they stay comparable with statements.
- Inheritance tax on pensions and Scottish Income Tax rates are not modeled.
