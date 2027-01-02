# Household checks

These checks ask whether an entered household matches that household today. They do not
change a simulation. A pass shows that the run starts from the household as recorded. It
does not show that a later wealth range will land inside the quoted percentiles.

The public repository holds only synthetic examples. A household's own config, statements,
payslips, spending, and scorecard stay in a folder outside the repository, such as
`~/household-planner-data`. Nothing from that folder is committed.

## Command

```bash
uv run python -m household_planner.evaluation --household-check ~/household-planner-data
```

The folder holds `household.yaml`, or `example_household.yaml`, and `household-check.yaml`.
The command reads those files and writes `household-check-scorecard.md` in the same folder.
It refuses to write that scorecard inside the repository. Each row shows the value, the
band, and `pass`, `miss`, `skip`, or `reported`. A miss is reported. It does not change the
engine.

`--sources` can be added to rerun the whole-engine checks on the same household. That
scorecard is also written in the household folder. The historical replay in that command
is unchanged by these household checks.

### Whole-engine checks without records

With `--sources`, `household-check.yaml` is optional. When the file is absent, the command
runs only the whole-engine checks and notes that the household checks were skipped.

```bash
uv run python -m household_planner.evaluation \
  --household-check ~/household-planner-data --sources ~/market-data
```

The folder then needs the household file and `market.yaml`, or `example_market.yaml`. The
command uses saved fits from `--fits`, then from a `fits/` folder inside the household
folder, then from `fits/uk`. A `fits/` folder that is empty, or holds only hidden files,
counts as absent. The scorecard goes to `household-check-scorecard.md` in the
household folder, or to another path outside the repository given with `--out`.

### Choosing scenarios

Add `--scenario NAME` to run the whole-engine checks on chosen scenarios only. Repeat it to
choose several, and quote names that contain spaces. Without it, every scenario runs.

```bash
uv run python -m household_planner.evaluation --sources ~/market-data \
  --scenario "Stay in current home" --scenario "Move to larger home"
```

The first scenario given is used for every check. The others take part in the scenario
ranking. The scorecard notes which scenarios ran. An unknown name stops the command and
lists the available names. `--scenario` needs `--sources` or one of the
[forecast tracking](#forecast-tracking) commands, and leaves the household checks unchanged.

## Records

`household-check.yaml` holds the comparison figures. Use synthetic values in the repository.
Keep a real household's figures in the private folder only.

Every key is optional. A record group that is left out, or left empty, is reported as
`skip`. An unknown key is refused. When `data_version` is left out, the scorecard shows
`unspecified`. The tax check on published examples always runs.

| Key | Meaning |
| --- | --- |
| `data_version` | Label for the statements and payslips used |
| `statements` | Cash, ISA, each pension, other savings, home value, and mortgage balance |
| `payslips` | Each current job's monthly net pay, and optionally annual tax, National Insurance, and employee pension |
| `spending_12m_gbp` | Recorded spending over the last 12 months |
| `mortgage_balance_after_12m_gbp` | Lender balance 12 months after the statement used as the start |
| `holdings` | ISA and pension mix, yearly fee, and whether each holding is currency-hedged |
| `home` | A current valuation, and optionally the local index level |
| `childcare` | Survey or local-quote monthly fees, when a child event has childcare |

A group that is given is checked in full, so a missing statement or payslip inside it is
still a miss.

Inside a given `holdings` group, an omitted ISA or pension mix is read as the run's default mix: the ISA holds developed-market
equity, and each pension holds 70% developed-market equity and 30% bonds, with no fee and no
currency hedge.

## Bands

| Check | Compare | Band |
| --- | --- | --- |
| Starting balances | Each entered cash, ISA, pension, other savings, home value, and mortgage balance, against the statements | Exact to the penny |
| Net pay | Modeled monthly net pay from base salary and the employee pension, against the payslip | Within 2% |
| Spending | Twelve months of the entered living costs, bills, discretionary spending, named items still active, and the mortgage or rent, against recorded spending | Within 10% |
| Mortgage | Modeled balance after 12 months at the current rate and payment, against the lender | Within 0.10% |
| Holdings | ISA and pension mix, fees, and hedge | Same mix, fee, and hedge |
| Home | Entered home value against a valuation or the local index | Gap is reported |
| Tax, NI, pension, and stamp duty | Modeled amounts against published examples, and payslip tax, National Insurance, and pension when those figures are given | Within £1 |
| Childcare | Entered fees, against the survey or a local quote | Within 25%, or backed by that quote |

Other savings have no opening balance in the household file, so the entered amount is zero.
Spending uses the amounts entered today. It does not rebuild last year's inflation. One-off
costs and later childcare are left out of the 12-month spending total. A mortgage whose
fixed rate ends inside those 12 months is reported as a miss, because the simple roll-forward
does not cover a remortgage.

Published examples used by the tax check:

- Take-home pay on £20,000, £30,000, and £70,000, from the GOV.UK personal-allowance
  examples and the 2026 to 2027 employee National Insurance rates. The modeled net pay
  must stay within £1 of that published result.
- Stamp duty of £4,750 on a £295,000 home, from the GOV.UK residential rates example.
- The pension annual allowance of £60,000.

The synthetic fixture for these checks is
`tests/evaluation/fixtures/household_check.yaml`, compared with
`tests/fixtures/earlier_example_household.yaml`. `household_check_payslips.yaml` in the same folder is a
partial example with only payslips.

## Forecast tracking

A forecast snapshot keeps today's forecast so that later balances can be compared with it.
The result is informational. It has no pass or miss and does not change the simulator.

### Save a snapshot

```bash
uv run python -m household_planner.evaluation --save-snapshot ~/household-planner-data
```

The folder holds the household file and the market file. Fits come from the same places as
for the whole-engine checks. The command writes `forecast-snapshot-YYYY-MM-DD.json` in that
folder, dated today. It never overwrites a file. `--out` chooses another path, `--date
YYYY-MM-DD` sets the date, and `--scenario`, `--fits`, `--paths`, and `--seed` work as above.
A household whose `start_month` is `current` starts in the month of the snapshot's date.

The snapshot holds the 10th, 50th, and 90th percentiles of each balance at the end of each
simulated month. Amounts are in the pounds of that month, as a statement shows them, so they
are usually higher than the same forecast shown in today's money. Pensions keep their full
balance, without the pension tax rate, so they match statements.

### Compare with actual balances

Record actual balances at the end of each month in a YAML file outside the repository. Give
any of the balances for each month. These values are synthetic:

```yaml
actuals:
  - month: "2030-06"
    total_wealth: 250000
    accessible_savings: 40000
    "pension:primary": 60000
  - month: "2030-12"
    total_wealth: 262000
```

| Balance | Meaning |
| --- | --- |
| `total_wealth` | Accessible savings, pensions, and home equity, less unpaid shortfalls |
| `accessible_savings` | Cash, ISA, and other savings pots, without children's savings |
| `emergency_cash` | Cash held outside the ISA and savings pots |
| `pension` | All pensions together, at their full balance |
| `pension:ID` | One member's pension, by the member's `id` |
| `home_equity` | Home value less the mortgage balance |
| `child_savings` | Children's savings, which total wealth leaves out |
| `unpaid` | Shortfalls that savings could not cover |
| `home_value` | Value of the home |
| `mortgage_balance` | Mortgage still owed |

```bash
uv run python -m household_planner.evaluation \
  --compare-snapshot ~/household-planner-data/forecast-snapshot-2030-01-15.json \
  --actuals ~/household-planner-data/actuals.yaml
```

The command writes `forecast-snapshot-2030-01-15-comparison.md` beside the snapshot, or to
`--out`, and replaces an earlier comparison there. For each scenario, or those chosen with
`--scenario`, it marks each balance `below`, `inside`, or `above` the range from the 10th to
the 90th percentile. A balance on either edge is inside. A month that the forecast does not
cover is listed as `outside forecast period`. Snapshots, actual balances, and comparisons
are refused inside the repository.

A well-calibrated range holds about 80% of outcomes. One household follows a single path,
though, so its months and balances move together, and a run of misses is weak evidence about
the model. Life events that happened differently from the scenario also show up as misses.

## What a pass does not show

Matching today's records does not calibrate the next decade. Whole-engine replay applies
today's household to past markets. It is not a record of that household's past wealth.
A personal reading of the range still needs the independent-window counts, and a saved
forecast compared with later actual balances, as [forecast tracking](#forecast-tracking)
describes.
