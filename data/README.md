# Data sources

This folder holds the public economic series used to fit and check the market models. Each
subfolder has one CSV file per series and a `metadata.yaml` that records its source, period,
release and retrieval dates, version, SHA-256 checksum, and licence.

All stored series remain under the
[Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/).
The repository's [MIT license](../LICENSE) does not cover them. Sources whose terms restrict
redistribution are downloaded locally and kept outside the repository.

## Inflation

Monthly consumer price indices from the Office for National Statistics (ONS) dataset MM23.
See the [inflation model](../docs/modeling/inflation.md) and
[`inflation/metadata.yaml`](inflation/metadata.yaml).

| Series | Source | File | Period |
| --- | --- | --- | --- |
| CPI | [ONS D7BT](https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/d7bt/mm23) | [`inflation/d7bt.csv`](inflation/d7bt.csv) | 1988-01 to 2026-11 |
| RPI | [ONS CHAW](https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/chaw/mm23) | [`inflation/chaw.csv`](inflation/chaw.csv) | 1987-01 to 2026-11 |
| CPIH | [ONS L522](https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/l522/mm23) | [`inflation/l522.csv`](inflation/l522.csv) | 1988-01 to 2026-11 |
| Long-run RPI | [ONS CDKO](https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/cdko/mm23) | [`inflation/cdko.csv`](inflation/cdko.csv) | 1947-06 to 2026-11 |

Source: Office for National Statistics. © Crown copyright 2026.
Contains public sector information licensed under the Open Government Licence v3.0.

## Interest rates

Monthly rates in percent a year from the
[Bank of England Database](https://www.bankofengland.co.uk/boeapps/database/).
See the [interest rate models](../docs/modeling/interest-rates.md) and
[`interest_rates/metadata.yaml`](interest_rates/metadata.yaml).

| Series | Source | File | Period |
| --- | --- | --- | --- |
| Bank Rate | Bank of England IUDBEDR | [`interest_rates/iudbedr.csv`](interest_rates/iudbedr.csv) | 1975-01 to 2026-11 |
| 2-year fixed mortgage, 60% LTV | Bank of England IUMZICQ | [`interest_rates/iumzicq.csv`](interest_rates/iumzicq.csv) | 2012-01 to 2026-11 |
| 2-year fixed mortgage, 75% LTV | Bank of England IUMBV34 | [`interest_rates/iumbv34.csv`](interest_rates/iumbv34.csv) | 1995-01 to 2026-11 |
| 2-year fixed mortgage, 85% LTV | Bank of England IUMZICR | [`interest_rates/iumzicr.csv`](interest_rates/iumzicr.csv) | 2012-01 to 2026-11 |
| 2-year fixed mortgage, 90% LTV | Bank of England IUMB482 | [`interest_rates/iumb482.csv`](interest_rates/iumb482.csv) | 2008-05 to 2026-11 |
| 2-year fixed mortgage, 95% LTV | Bank of England IUM2WTL | [`interest_rates/ium2wtl.csv`](interest_rates/ium2wtl.csv) | 1995-12 to 2026-11 |
| Variable cash ISA rate | Bank of England IUMB6VL | [`interest_rates/iumb6vl.csv`](interest_rates/iumb6vl.csv) | 2011-01 to 2026-11 |

Bank Rate is the last daily observation of each month. Months the Bank did not publish are left
out.

Source: Bank of England. Copyright the Governor and Company of the Bank of England.
Contains public sector information licensed under the Open Government Licence v3.0.
See the [Bank of England's terms](https://www.bankofengland.co.uk/legal).

## House prices

Average house prices in pounds. See the [house price model](../docs/modeling/house-prices.md)
and [`house_prices/metadata.yaml`](house_prices/metadata.yaml).

| Series | Source | File | Period |
| --- | --- | --- | --- |
| UK House Price Index by area and property type | [HM Land Registry UK HPI](https://www.gov.uk/government/statistical-data-sets/uk-house-price-index-data-downloads-october-2026) | [`house_prices/uk_hpi.csv`](house_prices/uk_hpi.csv) | 1996-10 to 2026-10 |
| UK House Price Index, United Kingdom annual average | [HM Land Registry UK HPI](https://www.gov.uk/government/statistical-data-sets/uk-house-price-index-data-downloads-october-2026) | [`house_prices/uk_hpi_annual.csv`](house_prices/uk_hpi_annual.csv) | 1969 to 2025 |
| Historical UK house prices | [ONS Table 22](https://www.ons.gov.uk/economy/inflationandpriceindices/datasets/housepriceindexannualtables2039/current/previous) | [`house_prices/ons_table22.csv`](house_prices/ons_table22.csv) | 1949 to 1969 |

`uk_hpi.csv` holds the October price of each year for the United Kingdom, its four nations, and
the nine English regions, for all properties and for detached, semi-detached, terraced, and flat
properties. Some property-type series start later; the metadata lists each one. The annual
average is the mean of the twelve monthly UK prices in each calendar year.

To fit another area, the house price model can read a downloaded UK HPI full file with
`--hpi-file`.

Source: HM Land Registry, UK House Price Index. © Crown copyright and database right 2026.
Contains HM Land Registry data © Crown copyright and database right 2026. This data is licensed
under the Open Government Licence v3.0.

Source: Office for National Statistics. © Crown copyright 2016.
Contains public sector information licensed under the Open Government Licence v3.0.

## Investment

Month-end values in percent a year from the
[Bank of England Database](https://www.bankofengland.co.uk/boeapps/database/).
See the [investment models](../docs/modeling/investment.md) and
[`investment/metadata.yaml`](investment/metadata.yaml).

| Series | Source | File | Period |
| --- | --- | --- | --- |
| 10-year gilt yield | Bank of England IUDMNZC | [`investment/iudmnzc.csv`](investment/iudmnzc.csv) | 1982-01 to 2026-11 |

Source: Bank of England. Copyright the Governor and Company of the Bank of England.
Contains public sector information licensed under the Open Government Licence v3.0.
See the [Bank of England's terms](https://www.bankofengland.co.uk/legal).

## Sources downloaded locally

These sources are not stored in the repository. Keep them in a folder outside it and follow
each publisher's terms.

### Stress cases

```bash
uv run python -m household_planner.stress_download [folder]
```

This downloads the three investment files that the stress cases need, the latest UK House
Price Index full file, and the 2025 Bank Capital Stress Test workbook into
`~/.household-planner/stress-data` or another folder outside the repository. It checks each
file and keeps usable files already there. The
[stress cases note](../docs/modeling/stress-cases.md#sources) names the publishers.

### Investment

| Series | Source | Local file | Terms |
| --- | --- | --- | --- |
| US large-cap equity | [Kenneth R. French Data Library](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html), Portfolios Formed on ME | `Portfolios_Formed_on_ME_CSV.zip` | Copyright Eugene F. Fama and Kenneth R. French. Redistribution is not allowed. |
| Developed-market equity | [Kenneth R. French Data Library](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html), Developed 3 Factors | `Developed_3_Factors_CSV.zip` | Copyright Eugene F. Fama and Kenneth R. French. Redistribution is not allowed. |
| USD/GBP exchange rate | [Bank of England XUDLUSS](https://www.bankofengland.co.uk/statistics/details/further-details-about-spot-exchange-rates-data) | `XUDLUSS.csv` | Includes LSEG and Bloomberg BFIX content. Redistribution needs permission. |
| Long-run returns | [Jordà-Schularick-Taylor Macrohistory Database](https://www.macrohistory.net/database/) R6 | `JSTdatasetR6.xlsx` | [Creative Commons Attribution-NonCommercial-ShareAlike 4.0](https://www.macrohistory.net/database/licence-terms/) |

```bash
uv run python -m household_planner.investment_model <fits folder> <data folder> --download
```

This downloads the files into the data folder and records their provenance in
`provenance.yaml` there. The command refuses folders inside the repository. The download links
are under `local` in [`investment/metadata.yaml`](investment/metadata.yaml).

The Macrohistory Database asks users to cite:

- Òscar Jordà, Moritz Schularick, and Alan M. Taylor. 2017. "Macrofinancial History and the New
  Business Cycle Facts." In *NBER Macroeconomics Annual 2016*, volume 31, edited by Martin
  Eichenbaum and Jonathan A. Parker. Chicago: University of Chicago Press.
- Òscar Jordà, Katharina Knoll, Dmitry Kuvshinov, Moritz Schularick, and Alan M. Taylor. 2019.
  "The Rate of Return on Everything, 1870–2015." *Quarterly Journal of Economics*, 134(3),
  1225–1298.

### Interest rates

The optional long record since 1950 comes from the Bank of England's
[A millennium of macroeconomic data](https://www.bankofengland.co.uk/statistics/research-datasets),
version 3.1. The [Bank's website terms](https://www.bankofengland.co.uk/legal) do not allow
redistribution. Download the workbook yourself and copy these columns into a folder outside the
repository:

| Series id | Series | Workbook column |
| --- | --- | --- |
| `LONG_BANK_RATE` | End-of-month Bank Rate | Sheet M9, column C |
| `LONG_MORTGAGE_RATE` | Spliced variable mortgage rate | Sheet M12, column Q |
| `LONG_SAVINGS_RATE` | Spliced sight deposit rate | Sheet M9, column AC |

The folder follows the layout of `interest_rates/`. Each CSV has `month` (`YYYY-MM`) and `rate`
(percent a year) columns and starts in 1950-01. `metadata.yaml` lists each series id under `series` with its `file`,
`source.publisher`, `source.series_id`, a quoted `release_date`, and `version`. Pass the folder
with `--long-record`:

```bash
uv run python -m household_planner.interest_rates_model <fits folder> --long-record <data folder>
```

The [investment](../docs/modeling/investment.md) and
[interest rate](../docs/modeling/interest-rates.md) notes report fitted parameters and summary
statistics derived from these local sources.

## Updating the data

When you add or refresh a series, update its `metadata.yaml` entry, including the checksum, and
this page. `.gitattributes` keeps CSV files with LF line endings so the checksums match on every
platform.
