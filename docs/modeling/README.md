# Modeling notes

Each note describes one modeling assumption: its rule, sources, parameters, worked examples,
expected effect, and limits. A note is accepted by a maintainer before its assumption is built.

Figures in these notes for the Offer A and Offer B scenarios come from an earlier version of
`configs/example_household.yaml`. That version is kept as
`tests/fixtures/earlier_example_household.yaml`.

| Note | Assumption | Status |
| --- | --- | --- |
| [Inflation model](inflation.md) | CPI is a yearly autoregression, and RPI is CPI plus a gap that changes after the February 2030 reform. | Accepted |
| [House price model](house-prices.md) | Real house price growth for an area and property type is a yearly autoregression, blended with a broader group for local series. | Accepted |
| [Interest rate models](interest-rates.md) | Bank Rate is mean-reverting and responds to CPI. Mortgage rates add a spread by LTV, and the savings rate subtracts a spread. | Accepted |
| [Investment models](investment.md) | Equity returns are independent monthly draws, bond returns follow a mean-reverting gilt yield, and USD/GBP is a random walk with no trend. | Accepted |
| [Correlations between drivers](correlations.md) | The yearly shocks of seven drivers are drawn together with fitted correlations, and the gilt yield reverts toward a level that moves with Bank Rate. | Accepted |
| [Linked growth for pay and spending](linked-growth.md) | Pay and spending can grow at a fixed yearly rate or follow CPI plus or minus a margin, with personal variation off by default. | Accepted |
| [Sign-on bonus](sign-on-bonus.md) | A New job can pay a one-off bonus in its start month, taxed like its annual bonus. | Accepted |
| [Tax on bonuses and share awards](bonus-tax.md) | Bonuses and share awards are taxed at marginal rates, an income cap moves only the excess into the pension, and the pension allowance applies per simulation year. | Accepted |
| [Childcare support based on income](childcare-support.md) | Childcare support is paid while every adult holds a job and has adjusted net income at or below the country's limit. | Accepted |
| [Tax on pensions in later life](pension-tax.md) | Pension balances are reported after an effective tax rate, 15% by default, and total wealth uses that figure. | Accepted |
| [Amounts for future events](future-amounts.md) | Amounts for a later event entered in today's money are scaled by the CPI accumulated before the event's start month. | Accepted |
| [Spending change](spending-change.md) | A Spending change adds, changes, or stops a named spending item from its start month, and the latest change for an item applies. | Accepted |
| [Rent housing](rent-housing.md) | A rent start treats rent as monthly housing spending, with no mortgage, no home-value growth, no remortgage, and no home equity. | Accepted |
| [Living costs and rent growth](living-costs.md) | Living costs vary around a level that follows CPI, with noise that does not carry over, and rent follows CPI. | Accepted |
| [Mortgage payoff](mortgage-payoff.md) | The mortgage payment stops when the loan is paid off. A remaining balance at term end is left in place, with no balloon payment. | Accepted |
| [Savings drawdown](savings-drawdown.md) | When cash cannot cover the month, savings pots are spent first, then the ISA. The remortgage pot, pensions, and child savings are not drawn. | Accepted |
| [Unpaid shortfalls](unpaid-shortfalls.md) | Spending that savings cannot cover is carried as an interest-free unpaid balance, repaid first from later surplus and subtracted from total wealth. | Accepted |
| [Home equity](home-equity.md) | Total wealth includes home equity: the home's market value minus the mortgage still owed. Accessible savings stay a separate line, and a rent start adds zero equity. Wealth by person splits that equity equally among the adults. | Accepted |
| [Mortgage interest shortfall](mortgage-interest-shortfall.md) | When the mortgage payment is smaller than that month's interest, the unpaid interest is added to the balance. | Accepted |
| [Data-driven market run](default-market-run.md) | Every quoted wealth range uses a complete saved-fit set. The ordinary run uses the UK historical saved fits stored in `fits/uk`. CI and the golden baseline use a synthetic fit set labeled synthetic. A missing fit stops the run. Raw investment series stay outside the repository. | Accepted |
| [Stress cases](stress-cases.md) | Four named cases sit beside the wealth range: a 2008-style crash, 2022-style inflation, job loss, and a Bank of England stress path. Each stays separate from the 10th percentile. | Accepted |
| [Temporary job loss](temporary-job-loss.md) | The job loss case pauses the highest-paid job for six months. One command downloads the market data for the other cases. | Accepted |
| [New home purchase](new-home.md) | A New home buys a priced home in its start month, selling the current home when the household owns one. A future that cannot afford the price stays put. | Accepted |
| [New home price growth and lending limits](new-home-limits.md) | A New home price in today's money follows house prices, and the loan is capped at 4.5 times household income and 95% of the price by default. | Accepted |

Every quoted wealth range uses a complete saved-fit set. The ordinary run loads the UK
historical saved fits in `fits/uk`. CI and the golden baseline use the synthetic Models fits.
A missing fit stops the run. The
[module map](../modules.md#fitting-and-simulation) shows which modules fit and run each model.
