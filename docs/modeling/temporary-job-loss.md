# Temporary job loss

Status: accepted.

This note replaces the job loss case in [Stress cases](stress-cases.md) and sets how the market
data for the other cases is obtained. The market cases themselves are unchanged.

## Rule

### Job loss

The main earner's job is paused for months 0 to 5.

The main earner is the adult whose job in month 0 has the highest annual base salary. Current
jobs and New jobs that start in month 0 both count. If a New job replaces a current job in
month 0, only the New job is held. A tie goes to the adult listed first in `members`. Each
scenario picks its own main earner. Every other job continues as in the ordinary run.

During the pause the job pays nothing: no salary, bonus, share award, parental leave pay, or
pension contribution. No benefit replaces it. The job's income cap is inactive, and the job
counts as no income for any rule that reads income.

From month 6 the same job resumes on its original terms and calendar.

- Salary is the same as when the pause began. Raises fall on the original anniversaries, so
  the first raise is in month 12.
- A sign-on bonus on the paused job is paid once, in month 6, under the rules in
  [Sign-on bonus](sign-on-bonus.md) that apply in that month.
- Bonuses and share awards due during the pause are lost. Later ones are paid on their original
  dates, and share awards keep their original vesting schedule and market value.
- A job scheduled to end during the pause, or replaced by another job in month 6 or earlier,
  does not resume and pays no sign-on bonus.
- A New job that starts in month 1 or later starts as written and is not paused.
- If the run is 6 months or shorter, the pause lasts the whole run.
- A household with no job in month 0 is unchanged.

Spending, housing, savings, and market paths stay as in the ordinary run.

### Market data for the other cases

The three market cases need five files kept outside the repository: a UK House Price Index full
file, the two Kenneth French return files, the Bank of England XUDLUSS exchange rate, and the
2025 Bank Capital Stress Test workbook.

- One command downloads all five from their publishers into a user folder outside the
  repository and checks that each can be read. It refuses a folder inside the repository.
- The app reads that folder by default. A folder set explicitly, or stress data kept with an
  external config folder, takes priority.
- Any monthly release named `UK-HPI-full-file-YYYY-MM.csv` is accepted. If several are present,
  the latest is used. The file must cover the months each case needs.
- A failed or incomplete download names the missing file and leaves that case unavailable. Job
  loss needs no download.

## Sources

- [ONS UNEM01 SA: Unemployment by age and duration](https://www.ons.gov.uk/employmentandlabourmarket/peoplenotinwork/unemployment/datasets/unemploymentbyageanddurationseasonallyadjustedunem01sa),
  December 2026 release, series YBWF, YBWG, and YBWH. In August to October 2026, 54.60% of
  unemployed people had been out of work for up to 6 months and 28.19% for over 12 months. In
  October to December 2011 the shares were 48.51% and 32.24%.
- [GOV.UK, Jobseeker's Allowance](https://www.gov.uk/jobseekers-allowance/what-youll-get), paid
  for up to 182 days, about 6 months. This is context for the length only. The case pays no
  benefit.
- The market sources and versions listed in [Stress cases](stress-cases.md).

Six months is a round, recognisable length near the middle of observed unemployment spells. It
is a chosen stress, not a fitted duration.

## Parameters

| Input | Value |
| --- | --- |
| Job paused | The highest-paid job held in month 0, including New jobs |
| Length of pause | 6 months, months 0 to 5 |
| Income during the pause | 0 |
| Pay on return | The same terms as before the pause |
| Sign-on bonus | Paid in month 6 |

No config keys are added.

## Worked examples

Figures are invented unless they name the example household.

- **Pause and return.** A job pays £48,000.00 with a 5% employee contribution by salary
  sacrifice and a 5% employer contribution. Take-home pay is £3,029.30 and pension
  contributions are £400.00 a month. Both are £0.00 in months 0 to 5 and return in full in
  month 6. The pause costs £18,175.80 of take-home pay and £2,400.00 of contributions.
- **Raise.** With a fixed 3% raise, salary is £48,000.00 in months 6 to 11 and £49,440.00 from
  month 12.
- **Bonus.** A bonus due in month 3 is lost. The bonus in month 15 is paid. A bonus due in month
  8 is paid.
- **Main earner.** One adult has a £60,000.00 current job and the other a £70,000.00 New job
  starting in month 0. Only the £70,000.00 job is paused.
- **Sign-on bonus.** A paused New job with a £5,000.00 sign-on bonus pays nothing before month
  6 and pays the £5,000.00 gross bonus in month 6.
- **Later New job.** The main earner's current job is paused, and a New job replaces it in month 3.
  That adult is paid from month 3 by the New job.
- **Job ending early.** A current job that ends in month 4 pays nothing in the case.
- **Example household.** The primary earner's Offer A, a New job in month 0, and the partner's
  current job both pay £40,911.00. The primary earner is listed first, so only Offer A is
  paused.

## Expected effect

The case lowers typical wealth by roughly six months of the main earner's take-home pay and
pension contributions, any bonus lost, and the returns that money would have earned. Compared
with the earlier permanent loss of current jobs, the fall is much smaller for a household whose
pay comes from current jobs. A household whose pay comes only from New jobs in month 0 now sees
a fall where before it saw none.

Median wealth after 60 months on the example household with the UK fits:

| Scenario | Ordinary | Earlier job loss | New job loss | Fall under new rule |
| --- | --- | --- | --- | --- |
| Offer A with income cap | £414,784 | £227,252 | £387,953 | £26,830 |
| Offer B with income cap | £409,896 | £222,792 | £379,673 | £30,223 |

In Offer A with income cap, the paused months hold about £15,900 of take-home pay and £4,300 of
pension contributions. The rest comes from five years of lost growth and the knock-on
effects of lower savings. No future runs out of savings, so the new figures are the same whether or
not unpaid shortfalls are carried forward. If shortfalls are dropped, the earlier figures are
£265,656 and £265,847.

The ordinary run and `tests/golden_baseline.json` are unchanged. Accepting a later UK HPI
release can move the historical cases slightly, because HM Land Registry revises past prices.

## Limits

- Only one earner loses work. The main earner is chosen by base salary alone, so a job with
  lower salary and a large bonus can be passed over.
- Two scenarios can pause different adults when their salaries rank differently.
- The length is fixed. Many spells are shorter, and more than a quarter of unemployed people
  have been out of work for over a year. Those shares describe people unemployed at one time,
  which over-represents long spells.
- There is no redundancy pay, notice pay, or benefit, and spending is not cut.
- Pay returns in full. People often return on lower pay, and a real move would forfeit unvested
  shares.
- Tax is still worked out month by month, so there is no refund for a part year of work.
- The loss always happens at the start of the run.
- The download depends on publishers keeping their file addresses and formats.

## Reproducing

The worked pay example uses the UK 2026/27 rules in `jurisdictions/uk.py`: taxable pay of
£45,600.00 less £6,606.00 income tax and £2,642.40 National Insurance. The unemployment shares
divide each duration count by the total for people aged 16 and over.

The simulated figures use `configs/example_household.yaml`, `configs/example_market.yaml`, and
the `fits/uk` saved fits with 10,000 paths, 60 months, seed 2026, the estate charge off, and
NumPy 2.5.5. Living costs vary around the CPI level without accumulating. Unpaid spending is
carried as an interest-free balance that later surplus repays first, and fixed transfers are
skipped while that balance is owed.
