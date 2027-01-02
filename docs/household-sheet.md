# Household sheet

This page describes a private workbook a household can fill by hand, then export as a
snapshot of today. Today, the mortgage, pensions, balances, named spending, the
savings pot, the estate charge, and most of More use the values from
[`configs/example_household.yaml`](../configs/example_household.yaml), which follow
published UK averages. To show a person without a job, this sheet leaves out Primary earner's
job and keeps Partner's pay flat. Budget take-home pay and the monthly saving plan are invented
example figures for the sheet. Everyday costs, Bill lines, and Can cut lines add up to
that household's living costs, fixed bills, and discretionary spending. The filled sheet, the CSV export, and any converted household file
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
- **Set-aside, Goal, and Pocket.** A Set-aside has a Cost (£) for the yearly amount. When
  Monthly is blank, the sheet sets Monthly to Cost divided by 12. A Goal can be filled with
  a typed Monthly alone. Target, Due month, and Months left stay optional. When Monthly is
  blank, the sheet may fill Monthly from the target and the time left. A Pocket has
  Monthly (£) and an optional Target (£).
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
adult. In this example, Everyday costs add to living costs of 1080.30, Bill lines add to
fixed bills of 533.87, and Can cut lines add to discretionary spending of 655.63.

| Name | Type | Monthly (£) | Yearly (£) | Note |
| --- | --- | ---: | ---: | --- |
| Council tax | Bill | 139.97 | | |
| Home insurance | Bill | formula, 16.47 | 197.64 | |
| Broadband | Bill | 48.54 | | |
| Other household bills | Bill | 280.36 | | |

| Name | Type | Primary earner Monthly (£) | Partner Monthly (£) | Primary earner Yearly (£) | Partner Yearly (£) |
| --- | --- | ---: | ---: | ---: | ---: |
| Phone | Bill | 24.27 | 24.26 | | |

The estate charge is listed only if the household pays it. The household is not asked
whether a run turns the charge on.

| Name | Type | Monthly (£) | Yearly (£) |
| --- | --- | ---: | ---: |
| Estate charge | Estate charge | 150 | |

### Everyday spending

| Name | Type | Monthly (£) | Unit cost (£) | People | Times per week | Weeks |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Groceries | Everyday costs | 319.37 | | | | |
| Local travel | Everyday costs | 760.93 | | | | |
| Meals out | Can cut | 213.20 | | | | |

| Name | Type | Primary earner Monthly (£) | Partner Monthly (£) |
| --- | --- | ---: | ---: |
| Gym | Can cut | 221.22 | 221.21 |

### Housing

A generic month has one housing type: Rent or Mortgage payment. The sheet flags a second
housing payment type. The household types one regular payment. Mortgage overpayment is
available only with Mortgage payment.

| Name | Type | Monthly (£) |
| --- | --- | ---: |
| Mortgage payment | Mortgage payment | 931.06 |

A renting household uses the same columns, with type Rent and the name they use for the
rent. When the type is Rent, Today does not ask for purchase price, mortgage balance, rate,
or term.

The housing payment is typed once, on Budget. When the type is Mortgage payment, Today shows
that payment by formula. A Budget-only mortgage plan may record the full payment. The wealth
split waits until Today has the loan balance, rate, and term. Until then, the sheet says the
wealth split needs those loan fields.

### Set-asides and goals

Set-aside is money saved to spend on a bill. Goal is money saved to spend on a named plan.
The same name with a different type means a different use of pay. A pocket that keeps the
money belongs under Kept money, with type Pocket. The household must choose Pocket,
Set-aside, or Goal. A bank or app name never selects the type.

| Name | Type | Monthly (£) | Cost (£) | Target (£) | Due month | Months left |
| --- | --- | ---: | ---: | ---: | --- | ---: |
| Gifts | Set-aside | formula, 21.23 | 254.76 | | | |
| Holiday | Goal | formula, 252.63 | | 3031.56 | January 2031 | formula, 12 |
| New laptop | Goal | 6.50 | | | | |

Gifts shows Cost filled and Monthly left to the sheet: 254.76 divided by 12 is 21.23. Holiday
uses the as-of month of January 2030, so Months left is 12. New laptop is a Goal filled
with a typed Monthly alone. Target and Due month stay blank. A typed Monthly would win on
Holiday if the household filled it.

### Kept money

Pocket means money the household keeps. Cash saving and Invested saving are this month's
plan to add money. They are not the balances on Today.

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

In this example, take-home pay is 6000, spent and committed lines are 3631.22, kept money
and the saving plan are 1000, and 1368.78 is left unallocated. If planned uses are above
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
| Emergency cash (£) | 10400 |
| Invested savings (£) | 0 |
| Pension, Primary earner (£) | 19700 |
| Pension, Partner (£) | 19700 |
| Purchase price (£) | 272566 |
| Outstanding balance (£) | 175655 |
| Interest rate (%) | 4.04 |
| Remaining term (months) | 300 |
| Monthly payment (£) | formula, from the Mortgage payment line on Budget |

The home and mortgage rows appear when the housing type is Mortgage payment. Emergency cash
and Invested savings are what the household holds now. Emergency cash is everyday and
emergency cash as one figure. Invested savings stay separate. The row label stays Invested
savings. Cash saving and Invested saving on Budget are this month's plan, not these
balances. Remaining term may be typed as years and months, or as an end month. The sheet
then shows months left.

Each pension is typed once, on the Field table above. People have a display name. Id is
left blank unless it is already filled, or derived from the display name. Employer names
stay off the required fields.

| Name | Id |
| --- | --- |
| Primary earner | primary |
| Partner | partner |

## Income

Income can stay empty until a simulation is wanted. It is required, with Today, before a
snapshot can replace a starting setup. Budget take-home pay and Income salary before tax
are different figures. Workplace pension taken from pay before take-home stays on Income.

| Person | Yearly salary before tax (£) | Pension from pay (%) | Employer pension (%) | Bonus (%) | Bonus amount (£) | Bonus paid in | Monthly salary before tax (£) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| Partner | 40911 | 3.00 | 5.00 | 8.00 | | April | formula, 3409.25 |

Bonus is a percent or an amount, in separate cells. The month the bonus is paid is its own
cell. The monthly salary column is yearly salary divided by 12. Primary earner has a pension
row on Today and no current job in this sheet's example, so Income has no row for that
person. A person with no job keeps the pension row and leaves Income blank.

Other current-job settings belong on More or stay in the household file.

## Month

Month can stay empty. It is tracking only, and it is not part of the snapshot. Line names
and types come from Budget by formula, so every Budget line has a row. The household types
this month's actual amount beside each line. The tracking month is named in the column
heading. This example uses the as-of month, January 2030. Older months can sit in further
columns. Holding balances stay optional.

| Name | Type | January 2030 actual (£) |
| --- | --- | ---: |
| Council tax | Bill | typed |
| Home insurance | Bill | typed |
| Broadband | Bill | typed |
| Other household bills | Bill | typed |
| Phone | Bill | typed |
| Estate charge | Estate charge | typed |
| Groceries | Everyday costs | typed |
| Local travel | Everyday costs | typed |
| Meals out | Can cut | typed |
| Gym | Can cut | typed |
| Mortgage payment | Mortgage payment | typed |
| Gifts | Set-aside | typed |
| Holiday | Goal | typed |
| New laptop | Goal | typed |
| Savings pot | Pocket | typed |
| Emergency cash top-up | Cash saving | typed |
| Invested top-up | Invested saving | typed |

Pocket, Set-aside, and Goal lines also have this month's balance and paid in. Paid in is
this month's amount put into that Pocket, Set-aside, or Goal.

| Name | Type | January 2030 balance (£) | January 2030 paid in (£) |
| --- | --- | ---: | ---: |
| Gifts | Set-aside | typed | typed |
| Holiday | Goal | typed | typed |
| New laptop | Goal | typed | typed |
| Savings pot | Pocket | typed | typed |

## More

More can stay empty. Until it is filled, those values stay in the household file. Headers
carry the unit. Household settings, remortgage settings, and each person's job settings
stay in separate tables.

Household settings:

| Field | Unit | Example |
| --- | --- | --- |
| Lowest living costs | Monthly (£) | 700 |
| Monthly variation in living costs | Monthly (£) | 100 |
| Yearly chance of an unexpected cost | % | 10.00 |
| Smallest one-off cost | £ | 1000 |
| Largest one-off cost | £ | 3000 |
| Emergency fund target | £ | 10400 |
| Later target | £ | 10400 |
| Later target from | Calendar month | January 2035 |
| Warn when cash falls below | £ | 3000 |

Remortgage settings apply when the household has a mortgage. They are loan settings, not
job settings:

| Field | Unit | Example |
| --- | --- | --- |
| Remortgage this home | On or off | On |
| Monthly saving toward the remortgage paydown | Monthly (£) | 400 |
| Current fixed rate ends | Calendar month | January 2032 |
| Target loan-to-value | % of home value | 80.00 |
| Later fixed rates last | months | 36 |
| Lump-sum paydown | | Use the remortgage savings only if the amount needed is within a limit |
| Paydown limit | £ | 8000 |

Repeat the job rows for each person who has a current job. This example has a current job
only for Partner. Primary earner has no current job, so More has no job rows for that
person. Partner's current job:

| Field | Unit | Example |
| --- | --- | --- |
| Salary growth | % per year | 4.50 |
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
| `today.csv` | `Field`, `Value` | Country, as-of month, balances, each pension typed once, and, for a mortgage, the home and loan fields. Monthly payment is the resolved Budget payment. |
| `people.csv` | `Name`, `Id`, `Pension (£)` | Each person's display name and optional id. Pension is copied from the Today field for that person. |
| `income.csv` | `Person`, `Id`, `Yearly salary before tax (£)`, `Pension from pay (%)`, `Employer pension (%)`, `Bonus (%)`, `Bonus amount (£)`, `Bonus paid in` | One row per current job. |
| `budget_lines.csv` | `Name`, `Type`, `Monthly (£)`, `Id`, `Target (£)`, `Due month` | Every Budget use of pay, with the resolved household monthly amount. Personal lines publish the household total. |
| `more.csv` | `Field`, `Person`, `Value` | More fields, when filled. Person is blank for a household setting. |

As of and other calendar months export as `YYYY-MM`. Percents export with two decimals. A
Rent snapshot uses the same files. Today then omits purchase price, outstanding balance,
interest rate, remaining term, and monthly payment, and the housing line has type Rent.

The sheet updates the fields it holds. In an existing household file, scenarios, shared
events, the market file, and any starting-setup field the sheet leaves empty stay as they are.

A first merge, with no `--household` file, builds current jobs only from the snapshot. A
person with no Income row has no job, and job settings left empty stay unset. Each Income
row needs Pay rules on More, and a flat salary also needs Bonus kept after tax. The result
has one scenario, Current path, with no life events. Other settings the sheet leaves empty come from the synthetic example.
