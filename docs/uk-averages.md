# UK averages for the synthetic household

This page records the published figures a reader can recompute for a UK synthetic
household. The command prints each figure, its source, its date, and its calculation.
It does not change `configs/example_household.yaml`.

```bash
uv run python -m household_planner.uk_averages ~/household-planner-averages
```

The folder must sit outside this repository. The command downloads the published files
there and reads the UK House Price Index already stored in `data/`. If a publisher blocks
the download, save that file into the same folder under the name the command expects and
run it again. Do not commit the downloaded files, investment series, or personal data.

£850,000 is not a published UK average and is not used.

## Sources and calculations

| Figure | Value | Source and date | Calculation |
| --- | --- | --- | --- |
| Base salary | £40,911 | ONS ASHE Table 1.7a, April 2026, released 22 October 2026 | Round the full-time median £40,911.20 to the nearest pound. |
| Salary growth | 4.50% | Same ASHE table, April 2025 to April 2026 | Use the published annual change. |
| Living costs | £1,080.30 a month | ONS Family Spending Table A1, FYE 2025, released 11 June 2026 | Food, clothing, household goods, health, transport, and education, times 52/12. |
| Fixed bills | £533.87 a month | Same Family Spending table | Housing costs excluding rent, council tax, communication, household insurance, mortgage protection, and bank charges, times 52/12. |
| Discretionary spending | £655.63 a month | Same Family Spending table | Total weekly expenditure, minus the other spending items, net rent, and mortgage interest, times 52/12. |
| Holiday | £252.63 a month | Same Family Spending table | Package holidays, holiday accommodation, and money spent abroad, times 52/12. |
| Laptop | £6.50 a month | Same Family Spending table, category 9.1.2.7 | Personal computers, printers, and calculators, times 52/12. |
| Gifts | £21.23 a month | Same Family Spending table, category 13.4.2.1 | Presents to people outside the household, times 52/12. |
| Purchase price | £272,566 | UK House Price Index, October 2026, published 16 December 2026 | Unrounded UK average in `data/house_prices/uk_hpi.csv`. The headline figure is £273,000. |
| Former owner-occupier price | £335,551 | Same UK HPI release, Great Britain | Published average for a home mover. |
| Mortgage balance | £175,655 | UK Finance, 4 November 2026, most recent half year-end | Average outstanding fixed-rate balance. |
| Mortgage rate | 4.04% | Bank of England CFMZ6K6, October 2026, released 30 November 2026 | Effective rate on outstanding secured loans to individuals. |
| Mortgage payment | £931.06 a month | Calculated | Repayment on that balance and rate over 300 months. The term is not a published average. |
| New home payment limit | £1,013 a month | UK Finance, 4 November 2026 | Average fixed-rate capital-and-interest payment. The example uses a higher, invented limit. |
| Cash | £10,400 | ONS Wealth and Assets Survey Round 8, April 2020 to March 2022 | Median household net financial wealth. Survey accreditation is suspended from Round 8. |
| ISA | £0 | Same survey | No separate ISA median is published, so the ISA starts at zero. |
| Pension per adult | £19,700 | ONS pension Table 6.10, April 2020 to March 2022 | Median private pension wealth for all adults. |
| Early childcare | £644.89 a month | Coram Childcare Survey 2026 | England full-time nursery for a child under two after funded hours, times 52/12. |
| Late childcare | £575.12 a month | Same Coram survey | England full-time nursery for ages three and four, times 52/12. |

Family Spending figures are weekly averages for all UK households, rounded by ONS to the
nearest 10 pence. Net rent and mortgage interest stay out of spending because the
household owns its home and pays the mortgage separately.

No published UK average is used for bonus rates, pension contribution rates, spending
floors, one-off costs, the savings pot, remortgage settings, moving fees, contingency,
the estate charge, the remaining mortgage term, the new home payment limit, or the salary
and commute of the later job.

## The example scenarios

`configs/example_household.yaml` runs for five years. Both adults start on the median salary
with the published salary growth, and a child is born in month 12 in every scenario.

- **Stay in current home** keeps the current home and jobs.
- **Move to larger home** buys a home in month 36 at the former owner-occupier price, which
  follows house prices until then. The payment limit is an invented £1,500 a month, so that
  most futures can afford the move. Selling costs keep the simulator's 10% default.
- **Change jobs and stay** moves the primary earner to an invented £48,000 job in month 24,
  with an invented £300 a month commute.

The childcare fees already have funded hours taken off. Childcare support is £128.98 a month,
the 20% of the early fee that Tax-Free Childcare covers. Both adults earn well below the
£100,000 income limit, so the household receives it in every ordinary future. A household near
that limit should enter the fee before any funded hours that depend on income and add their
value to the support. See [Childcare support based on income](modeling/childcare-support.md).
