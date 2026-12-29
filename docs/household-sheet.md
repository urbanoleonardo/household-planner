# Household sheet

This page describes a private workbook a household can fill by hand, then export as a
snapshot of today. Today, Income, the mortgage, pensions, balances, named spending, the
savings pot, the estate charge, and More use the invented values from
[`configs/example_household.yaml`](../configs/example_household.yaml). Budget take-home pay
and the monthly saving plan are invented example figures for the sheet. Everyday costs, Bill
lines, and Can cut lines add up to that household's living costs, fixed bills, and
discretionary spending. The filled sheet, the CSV export, and any converted household file
stay outside this repository.

The sheet is a monthly plan and, when the household wants one, the current starting setup.
Scenarios, life events, market assumptions, and simulation length stay in the existing files.
A later reader is not part of this page.

## Privacy

Keep the workbook in a folder outside this repository. Export the snapshot tables into that
same private folder. Do not commit a filled sheet, a snapshot, or a converted config.

## Workbook tabs

Budget comes first. Each other tab says whether it can stay empty.

| Tab | What the household does | Can stay empty? | Used as config? |
| --- | --- | --- | --- |
| **Budget** | Start with take-home pay, then typed uses of that pay, the summary, and what is left | No. This is the monthly plan. | Yes, for planned spending, kept pockets, and housing payments. Take-home pay on this tab is a check. |
| **Today** | Country, as-of calendar month, and what is there now | Yes, until a simulation is wanted. | Yes. |
| **Income** | Each person's yearly salary before tax and the job settings needed for take-home pay | Yes, until a simulation is wanted. | Yes. |
| **Month** | This month's actual amount beside each Budget line, and this month's pocket, set-aside, and goal balances | Yes. Tracking only. | No. Month is not part of the snapshot. |
| **More** | Optional simulator settings, using the app wording | Yes. Until filled, those values stay in the household file. | Yes, when filled. |

A household can start with Budget alone. Today and Income are required before a snapshot can
replace a starting setup.

## Typed cells

White cells are typed. Formula cells are locked, or clearly marked. Budget carries this
legend:

| Cell | Meaning |
| --- | --- |
| Typed | The household fills this. |
| Formula | The sheet fills this. Leave it alone. |
| Mismatch | Two typed figures disagree. The sheet does not guess. |

A blank type is flagged. A suggested type stays visible, so the household can change it.

## Phone path

On a phone, put **Name**, **Type**, and **Monthly (£)** together, in that order. Helper
columns follow. Today stays one value per row.

## Types

Each Budget line has a type from this list and a name the household chooses. The name is
only a label. The sheet does not infer a type from the name. A blank type, or a type outside
this list, is an error.

The list is ordered by the Budget sections: spending, then housing, then set-aside and goal,
then kept money. Estate charge and Mortgage overpayment sit at the end of their groups.

| Type | What the household means |
| --- | --- |
| Everyday costs | Regular living costs, such as food or local travel |
| Bill | A regular household or personal bill |
| Can cut | Spending the household treats as reducible |
| Estate charge | An estate or similar housing charge, when the household pays one |
| Rent | Housing paid to a landlord |
| Mortgage payment | The regular payment on the household's home loan |
| Mortgage overpayment | An extra payment that reduces the home loan |
| Set-aside | Money put by each month for a yearly or irregular bill, then spent |
| Goal | Money put by for a named cost that will be spent |
| Pocket | Money the household keeps |
| Cash saving | Money moved into emergency or everyday cash |
| Invested saving | Money moved into the household's invested holding |

ISA is a UK wrapper. It is the current example of the one invested category. The type name
stays Invested saving. On first use, Can cut is explained as spending the household could
reduce.

## Amount rules

The household types the figure they know. Helpers are optional. A typed Monthly wins. If a
typed amount and a helper formula disagree, the line is a mismatch.

- **Bill, Estate charge, and personal lines.** Type Monthly (£), or type Yearly (£) and leave
  Monthly to the sheet. If both are filled, show a mismatch and do not guess.
- **Everyday costs and Can cut.** Type Monthly (£). Unit cost, People, Times per week, and
  Weeks stay optional. When the helpers are filled and Monthly is blank, the sheet
  multiplies. Weeks defaults to 4 and can be changed.
- **Set-aside, Goal, and Pocket.** A Set-aside has a Cost (£). The sheet fills Monthly from
  that cost when Monthly is blank. A Goal has a target and either a due month or Months
  left. The sheet may fill Monthly from the target and the time left when Monthly is blank.
  A Pocket has Monthly (£) and an optional Target (£).
- **Rent, Mortgage payment, Cash saving, Invested saving, and Mortgage overpayment.** Type
  Monthly (£).

A cost lives on one line. A yearly bill with its own Bill line stays a Bill. A Set-aside is
for a cost that has no bill line of its own.

## Budget

Budget says to start with take-home pay. Each other entry is a use of that pay. Beside money
in, the sheet says: Type is how the tool treats the line. Name is only a label, even when
the name is a bank or app pocket.

### Money in

One amount column per adult. People are display names. These monthly figures are the
household's own budget numbers. They are not the yearly salaries on Income.

| Person | Monthly take-home pay (£) |
| --- | ---: |
| Primary earner | 3200 |
| Partner | 2800 |

### Sections

| Section | Usual type | Other types that belong here |
| --- | --- | --- |
| Bills | Bill | Can cut, Estate charge, Set-aside when the household lists the yearly bill here |
| Everyday spending | Everyday costs | Can cut |
| Housing | Rent or Mortgage payment, one of the two for this generic month | Mortgage overpayment, only when the housing type is Mortgage payment |
| Set-asides and goals | Set-aside or Goal | |
| Kept money | Pocket | Cash saving, Invested saving |

A new line may start with that section's usual type already chosen. Housing has no single
usual type: the household chooses Rent or Mortgage payment.

### Bills

Shared lines use one household amount. Personal lines use one pair of amount columns per
adult. In this example, Everyday costs add to living costs of 1200, Bill lines add to fixed
bills of 900, and Can cut lines add to discretionary spending of 300.

| Name | Type | Monthly (£) | Yearly (£) | Note |
| --- | --- | ---: | ---: | --- |
| Council tax | Bill | 180 | | |
| Home insurance | Bill | formula, 20 | 240 | |
| Broadband | Bill | 40 | | |
| Other household bills | Bill | 625 | | |

| Name | Type | Primary earner Monthly (£) | Partner Monthly (£) | Primary earner Yearly (£) | Partner Yearly (£) |
| --- | --- | ---: | ---: | ---: | ---: |
| Phone | Bill | 20 | 15 | | |

The estate charge is listed only if the household pays it. The household is not asked
whether a run turns the charge on.

| Name | Type | Monthly (£) | Yearly (£) |
| --- | --- | ---: | ---: |
| Estate charge | Estate charge | 150 | |

### Everyday spending

| Name | Type | Monthly (£) | Unit cost (£) | People | Times per week | Weeks |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Groceries | Everyday costs | 1104 | | | | |
| Local travel | Everyday costs | formula, 96 | 3 | 2 | 4 | 4 |
| Meals out | Can cut | 240 | | | | |

| Name | Type | Primary earner Monthly (£) | Partner Monthly (£) |
| --- | --- | ---: | ---: |
| Gym | Can cut | 30 | 30 |

### Housing

A generic month has one housing type: Rent or Mortgage payment. The sheet flags a second
housing payment type. The household types one regular payment. Mortgage overpayment is
available only with Mortgage payment.

| Name | Type | Monthly (£) |
| --- | --- | ---: |
| Mortgage payment | Mortgage payment | 1778.66 |

A renting household uses the same columns, with type Rent and the name they use for the
rent. When the type is Rent, Today does not ask for purchase price, mortgage balance, rate,
or term.

The housing payment is typed once, on Budget. When the type is Mortgage payment, Today shows
that payment by formula. A Budget-only mortgage plan may record the full payment. The wealth
split waits until Today has the loan balance, rate, and term. Until then, the sheet says the
wealth split needs those loan fields.

### Set-asides and goals

| Name | Type | Monthly (£) | Cost (£) | Target (£) | Due month | Months left |
| --- | --- | ---: | ---: | ---: | --- | ---: |
| Gifts | Set-aside | 80 | | | | |
| Holiday | Goal | formula, 150 | | 1800 | January 2031 | formula, 12 |
| New laptop | Goal | 100 | | | | |

Holiday uses the as-of month of January 2030, so Months left is 12. A typed Monthly would
win if the household filled it.

### Kept money

| Name | Type | Monthly (£) | Target (£) |
| --- | --- | ---: | ---: |
| Savings pot | Pocket | 500 | 4000 |
| Emergency cash top-up | Cash saving | 400 | |
| Invested top-up | Invested saving | 100 | |

A Pocket line and a Cash saving line are separate uses. The same money is entered once.
Cash saving, Invested saving, and Mortgage overpayment stay the household's plan. They do
not feed the starting setup.

### Summary

The summary is formulas over the typed lines.

**Take-home pay − spent and committed lines − kept money − cash saving − invested saving −
mortgage overpayment = left unallocated**

Spent and committed lines are Everyday costs, Bill, Can cut, Rent, Mortgage payment, Estate
charge, Set-aside, and Goal.

In this example, take-home pay is 6000, spent and committed lines are 4658.66, kept money
and the saving plan are 1000, and 341.34 is left unallocated. If planned uses are above
take-home pay, the summary says the plan is over. Unallocated is not shown as a negative
leftover. The summary is the household's own check.

## Today

Today can stay empty until a simulation is wanted. It is required, with Income, before a
snapshot can replace a starting setup. One value per row. Amounts are in pounds. The as-of
month is a calendar month. The mortgage rate is typed as a percent.

| Field | Value |
| --- | --- |
| Country | United Kingdom |
| As of | January 2030 |
| Emergency cash (£) | 8000 |
| Invested savings (£) | 5000 |
| Pension, Primary earner (£) | 40000 |
| Pension, Partner (£) | 20000 |
| Purchase price (£) | 400000 |
| Outstanding balance (£) | 320000 |
| Interest rate (%) | 4.50 |
| Remaining term (months) | 300 |
| Monthly payment (£) | formula, from the Mortgage payment line on Budget |

The home and mortgage rows appear when the housing type is Mortgage payment. Emergency cash
is everyday and emergency cash as one figure. Invested savings stay separate. The row label
stays Invested savings. Remaining term may be typed as years and months, or as an end month.
The sheet then shows months left.

People have a display name. A short id, if present, is filled once and left alone, or
derived from the display name. Employer names stay off the required fields.

| Name | Id | Pension (£) |
| --- | --- | ---: |
| Primary earner | primary | 40000 |
| Partner | partner | 20000 |

## Income

Income can stay empty until a simulation is wanted. It is required, with Today, before a
snapshot can replace a starting setup. Budget take-home pay and Income salary before tax
are different figures. Workplace pension taken from pay before take-home stays on Income.

| Person | Yearly salary before tax (£) | Pension from pay (%) | Employer pension (%) | Bonus (%) | Bonus amount (£) | Bonus paid in | Monthly salary before tax (£) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| Partner | 55000 | 3.00 | 5.00 | 8.00 | | April | formula, 4583.33 |

Bonus is a percent or an amount, in separate cells. The month the bonus is paid is its own
cell. The monthly salary column is yearly salary divided by 12. Primary earner has a pension
row on Today and no current job in this starting setup, so Income has no row for that
person. A person with no job keeps the pension row and leaves Income blank.

Other current-job settings belong on More or stay in the household file.

## Month

Month can stay empty. It is tracking only, and it is not part of the snapshot. Line names
and types come from Budget by formula. The household types this month's actual amount beside
each line, and this month's balances for Pocket, Set-aside, and Goal lines. Older months can
sit in further columns. Holding balances stay optional.

| Name | Type | March 2030 actual (£) | February 2030 actual (£) |
| --- | --- | ---: | ---: |
| Groceries | Everyday costs | typed | typed |
| Mortgage payment | Mortgage payment | typed | typed |

| Name | Type | March 2030 balance (£) | March 2030 paid in (£) |
| --- | --- | ---: | ---: |
| Holiday | Goal | typed | typed |
| Savings pot | Pocket | typed | typed |

## More

More can stay empty. Until it is filled, those values stay in the household file.
Remortgage fields apply when the household has a mortgage. Headers carry the unit.

| Field | Unit | Example |
| --- | --- | --- |
| Lowest living costs | Monthly (£) | 700 |
| Monthly variation in living costs | Monthly (£) | 100 |
| Yearly chance of an unexpected cost | % | 10.00 |
| Smallest one-off cost | £ | 1000 |
| Largest one-off cost | £ | 3000 |
| Emergency fund target | £ | 20000 |
| Later target | £ | 25000 |
| Later target from | Calendar month | January 2035 |
| Warn when cash falls below | £ | 3000 |
| Remortgage this home | On or off | On |
| Monthly saving toward the remortgage paydown | Monthly (£) | 400 |

Partner's current job also keeps these settings, using the same app wording:

| Field | Unit | Example |
| --- | --- | --- |
| Salary growth | % per year | 2.50 |
| Salary growth variation | % per year | 1.50 |
| Largest bonus | % of salary | 18.00 |
| Bonus variation | % of salary | 2.00 |
| Salary sacrifice | On or off | On |
| Fully paid parental leave | weeks | 26 |
| Total grant | US$ | 0 |
| Vesting period | years | 4 |
| Time before first vesting | months | 12 |
| Pay rules | | Flat salary (no growth or RSUs) |
| Bonus kept after tax | % of bonus | 60.00 |
| Current fixed rate ends | Calendar month | January 2032 |
| Target loan-to-value | % of home value | 80.00 |
| Later fixed rates last | months | 36 |
| Lump-sum paydown | | Use the remortgage savings only if the amount needed is within a limit |
| Paydown limit | £ | 8000 |

## Snapshot export

The household exports the snapshot tables as CSV into a folder outside this repository. The
later reader takes only that folder, one way. Live Google Sheets stay out. Month, Budget
take-home pay, the Budget summary, and unallocated pay are not snapshot values.

Each Budget line publishes its resolved monthly amount. A helper formula is resolved before
export. A line that still shows a mismatch is not a snapshot value.

The synthetic tables in [`tests/household_sheet/`](../tests/household_sheet/) match this
layout.

| File | Headers | Contents |
| --- | --- | --- |
| `today.csv` | `Field`, `Value` | Country, as-of month, balances, and, for a mortgage, the home and loan fields. Monthly payment is the resolved Budget payment. |
| `people.csv` | `Name`, `Id`, `Pension (£)` | Each person's display name, optional id, and pension. |
| `income.csv` | `Person`, `Id`, `Yearly salary before tax (£)`, `Pension from pay (%)`, `Employer pension (%)`, `Bonus (%)`, `Bonus amount (£)`, `Bonus paid in` | One row per current job. |
| `budget_lines.csv` | `Name`, `Type`, `Monthly (£)`, `Id`, `Target (£)`, `Due month` | Every Budget use of pay, with the resolved household monthly amount. Personal lines publish the household total. |
| `more.csv` | `Field`, `Person`, `Value` | More fields, when filled. Person is blank for a household setting. |

As of and other calendar months export as `YYYY-MM`. Percents export with two decimals. A
Rent snapshot uses the same files. Today then omits purchase price, outstanding balance,
interest rate, remaining term, and monthly payment, and the housing line has type Rent.

The sheet updates the fields it holds. Scenarios, shared events, the market file, and any
starting-setup field the sheet leaves empty stay as they are.
