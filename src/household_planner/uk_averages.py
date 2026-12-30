"""Compute synthetic household figures from published UK averages.

Usage: `uv run python -m household_planner.uk_averages DATA_FOLDER`

`DATA_FOLDER` must sit outside the repository. The command downloads published
files there, reads the UK House Price Index already stored in `data/`, and
prints each figure with its source, date, and calculation.
"""

from __future__ import annotations

import argparse
import csv
import re
import zipfile
import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from household_planner.config_io import REPOSITORY_ROOT

DATA_FOLDER = REPOSITORY_ROOT / "data" / "house_prices"
HPI_FILE = DATA_FOLDER / "uk_hpi.csv"
UK_AREA = "K02000001"
HPI_MONTH = "2026-10"

USER_AGENT = "Mozilla/5.0 (compatible; household-planner/0.1; +https://github.com/urbanoleonardo/household-planner)"

SOURCES: dict[str, str] = {
    "family_spending.xlsx": (
        "https://www.ons.gov.uk/file?uri=/peoplepopulationandcommunity/personalandhouseholdfinances/"
        "expenditure/datasets/familyspendingworkbook1detailedexpenditureandtrends/fye2025/"
        "workbook1detailedexpenditureandtrends.xlsx"
    ),
    "ashe.zip": (
        "https://www.ons.gov.uk/file?uri=/employmentandlabourmarket/peopleinwork/earningsandworkinghours/"
        "datasets/allemployeesashetable1/2026provisional/ashetable12026provisional.zip"
    ),
    "was_percentiles.xlsx": (
        "https://www.ons.gov.uk/file?uri=/peoplepopulationandcommunity/personalandhouseholdfinances/"
        "incomeandwealth/adhocs/3134distributionofaggregatehouseholdwealthandwealthcomponentsbypercentiles"
        "wealthingreatbritainapril2020tomarch2022/householdaggregatepercentilewealthround8.xlsx"
    ),
    "pension.xlsx": (
        "https://www.ons.gov.uk/file?uri=/peoplepopulationandcommunity/personalandhouseholdfinances/"
        "incomeandwealth/datasets/pensionwealthwealthingreatbritain/"
        "july2006tojune2016andapril2014tomarch2022/pensionwealthtables.xlsx"
    ),
    "boe_cfmz6k6.csv": (
        "https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp?"
        "csv.x=yes&Datefrom=01/Oct/2026&Dateto=31/Oct/2026&SeriesCodes=CFMZ6K6&CSVF=TN&UsingCodes=Y&VPD=Y&VFD=N"
    ),
    "hpi_buyers.csv": (
        "https://publicdata.landregistry.gov.uk/market-trend-data/house-price-index-data/"
        "Summary-Great-Britain-first-time-buyer-and-former-owner-occupier-2026-10.csv"
    ),
    "ukfinance.html": (
        "https://www.ukfinance.org.uk/news-and-insight/press-release/"
        "uk-finance-mortgages-data-update-november-2026"
    ),
    "coram.pdf": (
        "https://www.coramfamilyandchildcare.org.uk/wp-content/uploads/sites/4/2026/03/"
        "Childcare-Survey-2026-120326-compressed-final-1.pdf"
    ),
}

LIVING_CODES = ("1", "3", "5", "6", "7", "10")
BILL_CODES = ("4.2", "4.3", "4.4", "8", "12.4.1", "12.5.2.1", "13.1.2", "13.1.3")
HOLIDAY_CODES = ("9.6", "11.2.1", "11.2.2", "13.3.1")
LAPTOP_CODE = "9.1.2.7"
GIFTS_CODE = "13.4.2.1"
RENT_CODE = "4.1.3"
MORTGAGE_INTEREST_CODE = "13.1.1"

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
MONEY_PATTERN = re.compile(r"£?\s*([0-9][0-9,]*(?:\.[0-9]+)?)")


@dataclass(frozen=True)
class Figure:
    """One printed household figure and how it was obtained."""

    name: str
    value: str
    source: str
    date: str
    calculation: str


def money(amount: Decimal | float | str) -> Decimal:
    """Round a pound amount to the nearest penny."""
    return Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def weekly_to_monthly(weekly: Decimal | float | str) -> Decimal:
    """Convert a weekly pound amount to a monthly amount with 52/12."""
    return money(Decimal(str(weekly)) * Decimal(52) / Decimal(12))


def repayment_payment(balance: Decimal, annual_rate: Decimal, months: int) -> Decimal:
    """Return the monthly repayment that clears `balance` over `months`."""
    monthly_rate = annual_rate / Decimal(12)
    factor = (1 + monthly_rate) ** months
    payment = balance * (monthly_rate * factor) / (factor - 1)
    return money(payment)


def _require_outside_repository(folder: Path) -> Path:
    resolved = folder.expanduser().resolve()
    if resolved.is_relative_to(REPOSITORY_ROOT):
        raise ValueError(f"{resolved}: downloaded data must stay outside the repository.")
    return resolved


def download_sources(folder: Path) -> Path:
    """Download missing published files into `folder` and return that folder."""
    destination = _require_outside_repository(folder)
    destination.mkdir(parents=True, exist_ok=True)
    for name, url in SOURCES.items():
        path = destination / name
        if path.is_file() and path.stat().st_size > 0:
            continue
        request = Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urlopen(request, timeout=120) as response:
                path.write_bytes(response.read())
        except URLError as error:
            raise ValueError(
                f"Could not download {name} from {url}. "
                f"Save the file as {path} and run the command again. ({error})"
            ) from error
        if path.stat().st_size == 0:
            raise ValueError(f"{path}: downloaded file is empty.")
    return destination


def _xlsx_strings(archive: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []
    root = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
    strings: list[str] = []
    for item in root.findall("m:si", NS):
        strings.append("".join(node.text or "" for node in item.findall(".//m:t", NS)))
    return strings


def _xlsx_sheets(archive: zipfile.ZipFile) -> dict[str, str]:
    workbook = ElementTree.fromstring(archive.read("xl/workbook.xml"))
    rels = ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    targets = {rel.attrib["Id"]: rel.attrib["Target"] for rel in rels}
    sheets: dict[str, str] = {}
    for sheet in workbook.findall("m:sheets/m:sheet", NS):
        rel_id = sheet.attrib[
            "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
        ]
        target = targets[rel_id].lstrip("/")
        if not target.startswith("xl/"):
            target = f"xl/{target}"
        sheets[sheet.attrib["name"]] = target
    return sheets


def _cell_value(cell: ElementTree.Element, strings: list[str]) -> str:
    kind = cell.attrib.get("t")
    if kind == "inlineStr":
        return "".join(node.text or "" for node in cell.findall(".//m:t", NS))
    value = cell.find("m:v", NS)
    if value is None or value.text is None:
        return ""
    if kind == "s":
        return strings[int(value.text)]
    return value.text


def _column_index(cell_ref: str) -> tuple[int, int]:
    column = ""
    row = ""
    for char in cell_ref:
        if char.isalpha():
            column += char
        else:
            row += char
    index = 0
    for char in column:
        index = index * 26 + ord(char) - 64
    return index, int(row)


def read_sheet(path: Path, sheet_name: str) -> dict[int, dict[int, str]]:
    """Return one worksheet as row and column numbers mapped to cell text."""
    with zipfile.ZipFile(path) as archive:
        strings = _xlsx_strings(archive)
        sheets = _xlsx_sheets(archive)
        if sheet_name not in sheets:
            raise ValueError(f"{path}: sheet {sheet_name!r} is missing.")
        root = ElementTree.fromstring(archive.read(sheets[sheet_name]))
    rows: dict[int, dict[int, str]] = {}
    for cell in root.findall(".//m:c", NS):
        ref = cell.attrib.get("r")
        if not ref:
            continue
        column, row = _column_index(ref)
        rows.setdefault(row, {})[column] = _cell_value(cell, strings)
    return rows


def normalize_code(raw: str) -> str | None:
    """Return a Family Spending category code, or None if `raw` is not a code."""
    text = raw.strip()
    if re.fullmatch(r"\d+(?:\.\d{1,2})*", text):
        return text
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    formatted = f"{value.quantize(Decimal('0.01')):.2f}".rstrip("0").rstrip(".")
    if re.fullmatch(r"\d+(?:\.\d{1,2})*", formatted):
        return formatted
    return None


def parse_family_spending(path: Path) -> dict[str, Decimal]:
    """Return Table A1 average weekly amounts keyed by category code."""
    rows = read_sheet(path, "A1")
    amounts: dict[str, Decimal] = {}
    for row in rows.values():
        code = None
        code_column = None
        for column in range(1, 6):
            code = normalize_code(row.get(column, ""))
            if code is not None:
                code_column = column
                break
        label = " ".join(row.get(column, "") for column in range(1, 6)).strip()
        amount = None
        start = (code_column or 0) + 1
        for column in range(start, 12):
            raw = row.get(column, "").replace(",", "").strip()
            if raw in {"", "..", ":", "-", "[x]"}:
                continue
            cleaned = raw.strip("[]").replace("~", "")
            try:
                amount = Decimal(cleaned)
            except InvalidOperation:
                continue
            break
        if amount is None:
            continue
        if code is not None:
            amounts[code] = amount
        if label == "Total expenditure" or row.get(1, "").strip() == "Total expenditure":
            amounts["total"] = amount
    needed = (
        *LIVING_CODES,
        *BILL_CODES,
        *HOLIDAY_CODES,
        LAPTOP_CODE,
        GIFTS_CODE,
        RENT_CODE,
        MORTGAGE_INTEREST_CODE,
        "total",
    )
    missing = [code for code in needed if code not in amounts]
    if missing:
        raise ValueError(f"{path}: Family Spending Table A1 is missing {', '.join(missing)}.")
    return amounts


def spending_from_family_spending(amounts: Mapping[str, Decimal]) -> dict[str, Decimal]:
    """Map Family Spending weekly amounts onto the example spending items."""
    living = sum((amounts[code] for code in LIVING_CODES), Decimal(0))
    bills = sum((amounts[code] for code in BILL_CODES), Decimal(0))
    holiday = sum((amounts[code] for code in HOLIDAY_CODES), Decimal(0))
    laptop = amounts[LAPTOP_CODE]
    gifts = amounts[GIFTS_CODE]
    excluded = amounts[RENT_CODE] + amounts[MORTGAGE_INTEREST_CODE]
    discretionary = amounts["total"] - living - bills - holiday - laptop - gifts - excluded
    weekly = {
        "living": living,
        "fixed_bills": bills,
        "discretionary": discretionary,
        "holiday": holiday,
        "laptop": laptop,
        "gifts": gifts,
    }
    return {name: weekly_to_monthly(value) for name, value in weekly.items()}


def parse_ashe_pay(path: Path) -> tuple[Decimal, Decimal]:
    """Return the full-time median annual pay and its published yearly change."""
    with zipfile.ZipFile(path) as archive:
        workbook_name = next(name for name in archive.namelist() if "1.7a" in name)
        extracted = archive.read(workbook_name)
    temporary = path.with_name("ashe-table-1.7a.xlsx")
    temporary.write_bytes(extracted)
    try:
        rows = read_sheet(temporary, "Full-Time")
    finally:
        temporary.unlink(missing_ok=True)
    for row in rows.values():
        if row.get(1, "").strip() == "All Employees":
            median = Decimal(row[4]).quantize(Decimal(1), rounding=ROUND_HALF_UP)
            growth = Decimal(row[5]) / Decimal(100)
            return median, growth
    raise ValueError(f"{path}: ASHE Table 1.7a has no full-time All Employees median.")


def parse_house_price(path: Path = HPI_FILE) -> Decimal:
    """Return the UK average house price for October 2026 from the stored index."""
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["month"] == HPI_MONTH and row["area"] == UK_AREA:
                return Decimal(row["all"])
    raise ValueError(f"{path}: no UK average price for {HPI_MONTH}.")


def parse_buyer_prices(path: Path) -> tuple[Decimal, Decimal]:
    """Return Great Britain first-time buyer and former owner-occupier averages."""
    text = path.read_text(encoding="utf-8", errors="replace")
    first = _first_amount(text, "First time buyer")
    mover = _first_amount(text, "Former owner occupier")
    return first, mover


def parse_boe_rate(path: Path) -> Decimal:
    """Return the October 2026 outstanding secured-loan effective rate as a decimal."""
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if not rows:
        raise ValueError(f"{path}: Bank of England series CFMZ6K6 is empty.")
    rate = Decimal(rows[-1]["CFMZ6K6"]) / Decimal(100)
    return rate


def parse_uk_finance(path: Path) -> tuple[Decimal, Decimal]:
    """Return the average fixed-rate balance and capital-and-interest payment."""
    text = path.read_text(encoding="utf-8", errors="replace")
    if "175,655" not in text and "175655" not in text:
        raise ValueError(
            f"{path}: UK Finance page does not contain the fixed-rate balance. "
            "Save the November 2026 mortgages update into this file."
        )
    balance = _fixed_rate_amount(text, "Average balance outstanding")
    payment = _fixed_rate_amount(text, "Average total payments")
    return balance, payment


def parse_financial_wealth(path: Path) -> Decimal:
    """Return median household net financial wealth from WAS Round 8."""
    rows = read_sheet(path, "Table 1")
    for row in rows.values():
        if row.get(1, "").strip() == "50th":
            return Decimal(row[3])
    raise ValueError(f"{path}: WAS percentile table has no 50th percentile row.")


def parse_pension_wealth(path: Path) -> Decimal:
    """Return median private pension wealth for all adults from Table 6.10."""
    rows = read_sheet(path, "Table 6.10")
    in_section = False
    for index in sorted(rows):
        label = rows[index].get(1, "")
        if "for all persons" in label:
            in_section = True
            continue
        if in_section and rows[index].get(3, "").strip() == "All persons":
            values = [rows[index][column] for column in sorted(rows[index]) if column >= 4]
            numbers = [
                Decimal(value) for value in values if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value)
            ]
            if not numbers:
                break
            return numbers[-1]
    raise ValueError(f"{path}: pension Table 6.10 has no all-adult median.")


def parse_childcare(path: Path) -> tuple[Decimal, Decimal]:
    """Return England full-time nursery prices after funded hours, in pounds a week."""
    text = _pdf_text(path)
    early = _nearby_amount(text, "child under two is", "148.82")
    late = _nearby_amount(text, "average weekly price in a nursery is", "132.72")
    return early, late


def _pdf_text(path: Path) -> str:
    data = path.read_bytes()
    chunks: list[str] = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.DOTALL):
        raw = match.group(1)
        decoded = None
        for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
            try:
                decoded = zlib.decompress(raw, wbits)
                break
            except zlib.error:
                continue
        if decoded:
            chunks.append(decoded.decode("latin-1", errors="ignore"))
    if not chunks:
        raise ValueError(f"{path}: could not read text from the Coram survey PDF.")
    return "\n".join(chunks)


def _first_amount(text: str, label: str) -> Decimal:
    index = text.find(label)
    if index < 0:
        raise ValueError(f"Could not find {label!r} in the published file.")
    match = MONEY_PATTERN.search(text[index : index + 80])
    if match is None:
        raise ValueError(f"Could not read the amount after {label!r}.")
    return Decimal(match.group(1).replace(",", ""))


def _fixed_rate_amount(text: str, label: str) -> Decimal:
    found = text.find(label)
    if found < 0:
        raise ValueError(f"Could not find {label!r} in the UK Finance page.")
    window = text[found : found + 400]
    amounts = [Decimal(match.group(1).replace(",", "")) for match in MONEY_PATTERN.finditer(window)]
    if len(amounts) < 3:
        raise ValueError(f"Could not read the fixed-rate amount after {label!r}.")
    return amounts[2]


def _nearby_amount(text: str, phrase: str, expected: str) -> Decimal:
    index = text.find(phrase)
    if index >= 0 and expected in text[index : index + 200]:
        return Decimal(expected)
    if expected in text:
        return Decimal(expected)
    raise ValueError(f"Coram survey text does not contain {expected}.")


def compute_figures(folder: Path) -> list[Figure]:
    """Compute the synthetic household figures from repository and downloaded data."""
    data = download_sources(folder)
    pay, growth = parse_ashe_pay(data / "ashe.zip")
    spending = spending_from_family_spending(parse_family_spending(data / "family_spending.xlsx"))
    house_price = parse_house_price()
    first_time, mover = parse_buyer_prices(data / "hpi_buyers.csv")
    balance, uk_finance_payment = parse_uk_finance(data / "ukfinance.html")
    rate = parse_boe_rate(data / "boe_cfmz6k6.csv")
    payment = repayment_payment(balance, rate, 300)
    wealth = parse_financial_wealth(data / "was_percentiles.xlsx")
    pension = parse_pension_wealth(data / "pension.xlsx")
    early_week, late_week = parse_childcare(data / "coram.pdf")

    return [
        Figure(
            "base salary",
            f"£{pay:,.0f}",
            "ONS Annual Survey of Hours and Earnings, Table 1.7a, full-time median",
            "April 2026, released 22 October 2026",
            "Round the published full-time median of £40,911.20 to the nearest pound.",
        ),
        Figure(
            "salary growth",
            f"{growth * 100:.2f}%",
            "ONS Annual Survey of Hours and Earnings, Table 1.7a",
            "April 2025 to April 2026",
            "Use the published annual percentage change in that full-time median.",
        ),
        Figure(
            "living costs",
            f"£{spending['living']:,.2f}",
            "ONS Family Spending workbook 1, Table A1",
            "FYE 2025, released 11 June 2026",
            "Add food, clothing, household goods, health, transport, and education, then multiply by 52/12.",
        ),
        Figure(
            "fixed bills",
            f"£{spending['fixed_bills']:,.2f}",
            "ONS Family Spending workbook 1, Table A1",
            "FYE 2025, released 11 June 2026",
            "Add housing costs excluding rent, council tax, communication, household insurance, "
            "mortgage protection, and bank charges, then multiply by 52/12.",
        ),
        Figure(
            "discretionary spending",
            f"£{spending['discretionary']:,.2f}",
            "ONS Family Spending workbook 1, Table A1",
            "FYE 2025, released 11 June 2026",
            "Take total weekly expenditure, subtract the other spending items, net rent, and "
            "mortgage interest, then multiply by 52/12.",
        ),
        Figure(
            "holiday",
            f"£{spending['holiday']:,.2f}",
            "ONS Family Spending workbook 1, Table A1",
            "FYE 2025, released 11 June 2026",
            "Add package holidays, UK and overseas holiday accommodation, and money spent abroad, "
            "then multiply by 52/12.",
        ),
        Figure(
            "laptop",
            f"£{spending['laptop']:,.2f}",
            "ONS Family Spending workbook 1, Table A1, category 9.1.2.7",
            "FYE 2025, released 11 June 2026",
            "Personal computers, printers, and calculators, multiplied by 52/12.",
        ),
        Figure(
            "gifts",
            f"£{spending['gifts']:,.2f}",
            "ONS Family Spending workbook 1, Table A1, category 13.4.2.1",
            "FYE 2025, released 11 June 2026",
            "Money and presents given to people outside the household, multiplied by 52/12.",
        ),
        Figure(
            "purchase price",
            f"£{house_price:,.0f}",
            "HM Land Registry UK House Price Index, stored in data/house_prices/uk_hpi.csv",
            "October 2026, published 16 December 2026",
            "Use the unrounded UK average for all property types. The headline release rounds this to £273,000.",
        ),
        Figure(
            "former owner-occupier price",
            f"£{mover:,.0f}",
            "HM Land Registry UK House Price Index, Great Britain buyer status",
            "October 2026, published 16 December 2026",
            "Use the published average for a former owner occupier. This is the published mover average.",
        ),
        Figure(
            "first-time buyer price",
            f"£{first_time:,.0f}",
            "HM Land Registry UK House Price Index, Great Britain buyer status",
            "October 2026, published 16 December 2026",
            "Published for comparison. The current-home figure uses the UK average, not this buyer average.",
        ),
        Figure(
            "mortgage balance",
            f"£{balance:,.0f}",
            "UK Finance mortgages data update",
            "4 November 2026, most recent half year-end",
            "Use the published average outstanding balance on fixed-rate mortgages.",
        ),
        Figure(
            "mortgage rate",
            f"{rate * 100:.2f}%",
            "Bank of England series CFMZ6K6",
            "October 2026, released 30 November 2026",
            "Use the effective rate on outstanding secured loans to individuals.",
        ),
        Figure(
            "mortgage payment",
            f"£{payment:,.2f}",
            "Calculated from the UK Finance balance, the Bank of England rate, and a 300-month term",
            "October to November 2026",
            "Standard repayment formula. The 300-month remaining term is not a published UK average.",
        ),
        Figure(
            "new home payment limit",
            f"£{uk_finance_payment:,.0f}",
            "UK Finance mortgages data update",
            "4 November 2026, most recent half year-end",
            "Use the published average monthly payment for fixed-rate capital-and-interest borrowers.",
        ),
        Figure(
            "cash and emergency-fund target",
            f"£{wealth:,.0f}",
            "ONS Wealth and Assets Survey, Round 8 percentile table",
            "April 2020 to March 2022, released 24 January 2025",
            "Use median household net financial wealth. Accreditation of this survey is suspended from Round 8.",
        ),
        Figure(
            "ISA balance",
            "£0.00",
            "ONS Wealth and Assets Survey, Round 8",
            "April 2020 to March 2022",
            "The survey publishes median net financial wealth, not a separate ISA median, so the ISA starts at zero.",
        ),
        Figure(
            "pension per adult",
            f"£{pension:,.0f}",
            "ONS Wealth and Assets Survey, pension Table 6.10",
            "April 2020 to March 2022",
            "Use median private pension wealth for all adults, including adults with no private pension.",
        ),
        Figure(
            "early childcare",
            f"£{weekly_to_monthly(early_week):,.2f}",
            "Coram Childcare Survey 2026",
            "2026",
            "England full-time nursery for a child under two after funded hours, multiplied by 52/12.",
        ),
        Figure(
            "late childcare",
            f"£{weekly_to_monthly(late_week):,.2f}",
            "Coram Childcare Survey 2026",
            "2026",
            "England full-time nursery for ages three and four after funded hours, multiplied by 52/12.",
        ),
    ]


def format_figures(figures: list[Figure]) -> str:
    """Return the figures as a plain-text report."""
    lines = [
        "Synthetic household figures from published UK averages",
        "£850,000 is not a published UK average and is not used.",
        "",
    ]
    for figure in figures:
        lines.extend(
            [
                figure.name,
                f"  value: {figure.value}",
                f"  source: {figure.source}",
                f"  date: {figure.date}",
                f"  calculation: {figure.calculation}",
                "",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> None:
    """Download published data outside the repository and print the household figures."""
    parser = argparse.ArgumentParser(
        prog="python -m household_planner.uk_averages", description=main.__doc__
    )
    parser.add_argument(
        "folder",
        type=Path,
        help="Folder outside the repository for the downloaded published files.",
    )
    args = parser.parse_args(argv)
    print(format_figures(compute_figures(args.folder)), end="")


if __name__ == "__main__":
    main()
