"""Tests for the four stress cases, on synthetic inputs and stored public series."""

from __future__ import annotations

import zipfile
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from household_planner.config import (
    DEFAULT_CONFIG_FOLDER,
    ConfigError,
    RentConfig,
    load_market_priors,
)
from household_planner.engine import run_simulation
from household_planner.events.scenario import load_scenarios
from household_planner.stress_cases import (
    BANK,
    CASES,
    CRASH,
    INFLATION,
    JOB_LOSS,
    BankOfEnglandScenario,
    HistoricalSeries,
    MarketStarts,
    bank_of_england_paths,
    check_source,
    find_hpi_file,
    historical_paths,
    load_bank_of_england,
    load_historical_series,
    market_starts,
    run_stress_case,
    run_stress_cases,
)
from tests.example_fixture import EARLIER_EXAMPLE
from tests.synthetic_fits import synthetic_fits

SCENARIOS = load_scenarios(EARLIER_EXAMPLE)
SCENARIO = SCENARIOS[0]
PRIORS = load_market_priors(DEFAULT_CONFIG_FOLDER / "example_market.yaml")
FITS = synthetic_fits()
PATHS = 8
MONTHS = 6
SEED = 7
STARTS = MarketStarts(
    bank_rate=0.04,
    reference_mortgage_rate=0.045,
    savings_rate=0.03,
    gilt_yield=0.04,
    usd_to_gbp=0.78,
)


def _ordinary(months: int = MONTHS) -> dict[str, np.ndarray]:
    """Return a flat ordinary median path for each supplied driver."""
    flat = {
        "cpi": 0.02,
        "rpi": 0.002,
        "bank_rate": 0.04,
        "reference_mortgage_rate": 0.045,
        "savings_rate": 0.03,
        "gilt_yield": 0.04,
        "house_prices_nominal": 0.002,
        "equity_developed": 0.004,
        "equity_us_large_cap": 0.005,
        "usd_to_gbp": 0.78,
    }
    return {name: np.full(months, value) for name, value in flat.items()}


def _series() -> HistoricalSeries:
    """Return synthetic monthly series covering both historical windows."""
    months = _span("2006-09", "2023-12")
    cpi = {month: 100.0 for month in months}
    rpi = {month: 200.0 for month in months}
    bank = {month: 0.04 for month in months}
    mortgage = {month: 0.05 for month in months}
    savings = {month: 0.02 for month in months}
    gilt = {month: 0.04 for month in months}
    houses = {month: 200_000.0 for month in months}
    developed = {month: 0.01 for month in months}
    us = {month: 0.01 for month in months}
    fx = {month: 0.70 for month in months}

    cpi["2007-09"] = 81.90
    cpi["2008-09"] = 85.80
    bank["2007-09"] = 0.0575
    bank["2009-03"] = 0.0050
    houses["2007-09"] = 175_052.0
    houses["2009-03"] = 142_278.0
    # Hold the March 2009 price through the months before it so the landmark is the level.
    for month in _span("2007-10", "2009-02"):
        houses[month] = 175_052.0
    developed["2007-10"] = -0.02
    fx["2007-09"] = 0.4908
    fx["2007-10"] = 0.7015

    cpi["2021-12"] = 100.0
    cpi["2022-10"] = 111.09
    # The 12-month rate needs October 2021. Set a level that yields 11.09% in October 2022.
    cpi["2021-10"] = 100.0
    rpi["2022-09"] = 347.60
    rpi["2022-10"] = 356.20
    mortgage["2021-12"] = 0.0157
    mortgage["2022-10"] = 0.0599
    savings["2021-12"] = 0.0019
    savings["2022-10"] = 0.0170
    return HistoricalSeries(cpi, rpi, bank, mortgage, savings, gilt, houses, developed, us, fx)


def _span(start: str, end: str) -> list[str]:
    year, month = (int(part) for part in start.split("-"))
    last_year, last_month = (int(part) for part in end.split("-"))
    months = []
    while (year, month) <= (last_year, last_month):
        months.append(f"{year:04d}-{month:02d}")
        month += 1
        if month == 13:
            year += 1
            month = 1
    return months


def _boe() -> BankOfEnglandScenario:
    """Return a short published-style scenario with the note's landmark levels."""
    quarters = ["Q4 2023", "Q1 2024", "Q2 2024", "Q3 2024", "Q4 2024"]
    cpi = {quarter: 100.0 for quarter in quarters}
    houses = {quarter: 100.0 for quarter in quarters}
    uk = {quarter: 100.0 for quarter in quarters}
    us = {quarter: 100.0 for quarter in quarters}
    bank = {quarter: 4.85 for quarter in quarters}
    gilt = {quarter: 4.32 for quarter in quarters}
    year, quarter = 2025, 1
    for index in range(20):
        label = f"Q{quarter} {year}"
        cpi[label] = 110.0 if index >= 3 else 100.0 + index
        houses[label] = 72.0 if label == "Q4 2025" else 100.0 - index
        uk[label] = 51.70 if index >= 3 else 100.0 - 10.0 * index
        us[label] = 43.40 if index >= 3 else 100.0 - 12.0 * index
        bank[label] = 8.00 if index >= 3 else 4.85 + index
        gilt[label] = 6.41 if index >= 3 else 4.32 + 0.4 * index
        quarter += 1
        if quarter == 5:
            quarter = 1
            year += 1
    cpi["Q4 2024"] = 100.0
    cpi["Q4 2025"] = 110.0
    houses["Q4 2024"] = 100.0
    return BankOfEnglandScenario(cpi, houses, uk, us, bank, gilt)


def _settings() -> dict[str, object]:
    return {"n_paths": PATHS, "months": MONTHS, "seed": SEED}


def test_crash_bank_rate_floors_at_zero() -> None:
    """The note's 2008 Bank Rate example floors a cut below zero at 0.00%."""
    paths = historical_paths(CRASH, _series(), STARTS, 18, 2, _ordinary(18))
    # March 2009 is month 17 when month 0 is October 2007.
    assert paths["bank_rate"][17, 0] == pytest.approx(0.0)
    assert paths["bank_rate"][17, 0] != pytest.approx(0.005)


def test_crash_house_price_follows_the_uk_average() -> None:
    """The note's 2008 house-price example compounds to the March 2009 average."""
    months = 18
    paths = historical_paths(CRASH, _series(), STARTS, months, 1, _ordinary(months))
    value = 272_566.0
    for month in range(months):
        value *= 1.0 + paths["house_prices_nominal"][month, 0]
    assert value == pytest.approx(221_535.0, abs=1.0)


def test_crash_supplies_dollar_equity_and_the_exchange_rate() -> None:
    """The crash supplies the dollar return and the exchange-rate change separately."""
    paths = historical_paths(CRASH, _series(), STARTS, 1, 1, _ordinary(1))
    assert paths["equity_developed"][0, 0] == pytest.approx(-0.02)
    assert paths["usd_to_gbp"][0, 0] == pytest.approx(0.78 * 0.7015 / 0.4908)


def test_inflation_supplies_historical_cpi_and_the_mortgage_change() -> None:
    """The 2022 case supplies the historical CPI rate and the mortgage-rate change."""
    months = 10
    paths = historical_paths(INFLATION, _series(), STARTS, months, 1, _ordinary(months))
    # October 2022 is month 9 when month 0 is January 2022.
    assert paths["cpi"][9, 0] == pytest.approx(0.1109)
    assert paths["rpi"][9, 0] == pytest.approx(356.20 / 347.60 - 1.0)
    assert paths["reference_mortgage_rate"][9, 0] == pytest.approx(0.045 + 0.0599 - 0.0157)
    assert "savings_rate" in paths
    crash = historical_paths(CRASH, _series(), STARTS, 1, 1, _ordinary(1))
    assert "savings_rate" not in crash


def test_bank_path_uses_published_changes_and_holds_the_exchange_rate() -> None:
    """The Bank of England case applies published changes to the run's own start."""
    months = 12
    paths = bank_of_england_paths(
        _boe(), STARTS, FITS, SCENARIO.calendar, months, 1, _ordinary(months)
    )
    # Q4 2025 is months 9 to 11.
    assert paths["bank_rate"][9, 0] == pytest.approx(0.04 + 0.08 - 0.0485)
    assert paths["cpi"][9, 0] == pytest.approx(0.10)
    # Month 9 is October 2030, after the February 2030 RPI reform.
    gap = float(np.median(FITS["rpi_gap_post_reform"].draws["mean"]))
    assert paths["rpi"][9, 0] == pytest.approx((1.10 + gap) ** (1.0 / 12.0) - 1.0)
    assert paths["usd_to_gbp"][0, 0] == pytest.approx(STARTS.usd_to_gbp)
    assert "reference_mortgage_rate" not in paths
    value = 272_566.0
    for month in range(months):
        value *= 1.0 + paths["house_prices_nominal"][month, 0]
    trough = 272_566.0 * 72.0 / 100.0
    assert value == pytest.approx(trough, rel=1e-6)


def test_window_then_ordinary_median() -> None:
    """After the stress window, a supplied driver follows the ordinary median."""
    months = 40
    ordinary = _ordinary(months)
    ordinary["cpi"][:] = 0.03
    paths = historical_paths(CRASH, _series(), STARTS, months, 2, ordinary)
    assert paths["cpi"][36, 0] == pytest.approx(0.03)
    assert paths["cpi"].shape == (months, 2)


def test_short_simulation_uses_only_the_months_it_needs() -> None:
    """A simulation shorter than the window uses only those months."""
    paths = historical_paths(CRASH, _series(), STARTS, 3, 1, _ordinary(3))
    assert paths["cpi"].shape == (3, 1)


def test_each_case_returns_finite_typical_wealth() -> None:
    """Each case returns ending typical wealth, and the ordinary result stays the same."""
    settings = _settings()
    before = run_simulation(SCENARIO, PRIORS, fits=FITS, **settings)
    supplied = {
        case: historical_paths(CRASH, _series(), market_starts(FITS), MONTHS, PATHS, _ordinary())
        if case == CRASH
        else historical_paths(INFLATION, _series(), market_starts(FITS), MONTHS, PATHS, _ordinary())
        if case == INFLATION
        else bank_of_england_paths(
            _boe(), market_starts(FITS), FITS, SCENARIO.calendar, MONTHS, PATHS, _ordinary()
        )
        for case in (CRASH, INFLATION, BANK)
    }
    results = []
    for case in CASES:
        results.append(
            run_stress_case(
                case,
                SCENARIO,
                PRIORS,
                FITS,
                supplied_paths=None if case == JOB_LOSS else supplied[case],
                **settings,
            )
        )
    after = run_simulation(SCENARIO, PRIORS, fits=FITS, **settings)
    assert after.end_wealth_p50 == before.end_wealth_p50
    assert after.end_wealth_p10 == before.end_wealth_p10
    assert [item.case for item in results] == list(CASES)
    for item in results:
        assert np.isfinite(item.end_wealth_p50)
        assert item.scenario == SCENARIO.name
    assert results[2].end_wealth_p50 < before.end_wealth_p50
    assert results[0].end_wealth_p50 != before.end_wealth_p10


def test_rent_household_runs_when_new_home_checks_follow_the_horizon() -> None:
    """A rent household still runs a historical case when a New home check is past the horizon."""
    rent = replace(
        SCENARIO,
        household=replace(SCENARIO.household, mortgage=None, rent=RentConfig(1_400.0)),
    )
    months = 60
    ordinary = _ordinary(months)
    for case, builder in (
        (CRASH, historical_paths),
        (INFLATION, historical_paths),
    ):
        paths = builder(case, _series(), market_starts(FITS), months, PATHS, ordinary)
        result = run_stress_case(
            case,
            rent,
            PRIORS,
            FITS,
            n_paths=PATHS,
            months=months,
            seed=SEED,
            supplied_paths=paths,
        )
        assert np.isfinite(result.end_wealth_p50)


def test_market_case_without_sources_stops() -> None:
    """A market case with no source folder stops with a clear error."""
    with pytest.raises(ConfigError, match="outside the repository"):
        run_stress_case(CRASH, SCENARIO, PRIORS, FITS, **_settings())


def test_sources_inside_the_repository_are_refused(tmp_path: Path) -> None:
    """Raw market series are not read from inside the repository."""
    del tmp_path
    with pytest.raises(ConfigError, match="outside the repository"):
        load_historical_series(DEFAULT_CONFIG_FOLDER)


def test_missing_source_file_stops(tmp_path: Path) -> None:
    """A missing downloaded series blocks the market cases."""
    with pytest.raises(ConfigError, match="UK-HPI-full-file-YYYY-MM.csv"):
        load_historical_series(tmp_path)


def test_public_series_match_the_note_landmarks() -> None:
    """Stored public series reproduce the note's inflation and rate landmarks."""
    from household_planner.inflation_model import load_series
    from household_planner.interest_rates_model import load_rates
    from household_planner.investment_model import load_gilt_yield

    inflation = load_series()
    rates = load_rates()
    gilt = load_gilt_yield()
    cpi = dict(zip(inflation["D7BT"].months, inflation["D7BT"].index, strict=True))
    rpi = dict(zip(inflation["CHAW"].months, inflation["CHAW"].index, strict=True))
    assert cpi["2008-09"] / cpi["2007-09"] - 1.0 == pytest.approx(0.0513, abs=5e-5)
    assert cpi["2022-10"] / cpi["2021-10"] - 1.0 == pytest.approx(0.1109, abs=5e-5)
    assert rpi["2022-10"] / rpi["2022-09"] - 1.0 == pytest.approx(0.0247, abs=5e-5)
    bank = dict(zip(rates["IUDBEDR"].months, rates["IUDBEDR"].rates, strict=True))
    mortgage = dict(zip(rates["IUMBV34"].months, rates["IUMBV34"].rates, strict=True))
    yields = dict(zip(gilt.months, gilt.values, strict=True))
    assert bank["2007-09"] == pytest.approx(0.0575)
    assert bank["2009-03"] == pytest.approx(0.0050)
    assert mortgage["2021-12"] == pytest.approx(0.0157)
    assert mortgage["2022-10"] == pytest.approx(0.0599)
    assert yields["2007-09"] == pytest.approx(0.049505)
    assert yields["2022-09"] == pytest.approx(0.041021)


def test_loaders_read_synthetic_external_files(tmp_path: Path) -> None:
    """External loaders read synthetic files kept outside the repository."""
    _write_sources(tmp_path)
    series = load_historical_series(tmp_path)
    assert series.house_prices["2007-09"] == pytest.approx(175_052.0)
    assert series.equity_developed["2007-10"] == pytest.approx(0.035)
    assert series.equity_us_large_cap["2007-10"] == pytest.approx(0.0203)
    assert series.usd_to_gbp["2007-09"] == pytest.approx(1.0 / 2.0)
    scenario = load_bank_of_england(tmp_path)
    assert scenario.bank_rate["Q4 2025"] == pytest.approx(8.0)
    assert scenario.gilt_yield["Q4 2024"] == pytest.approx(4.32)
    assert scenario.house_prices["Q4 2027"] == pytest.approx(72.0)


def test_latest_dated_house_price_file_is_used(tmp_path: Path) -> None:
    """Any monthly release is accepted, and the latest one wins."""
    _write_sources(tmp_path)
    old = tmp_path / "UK-HPI-full-file-2026-10.csv"
    new = tmp_path / "UK-HPI-full-file-2027-02.csv"
    new.write_text(old.read_text(encoding="utf-8").replace("175052", "180000"), encoding="utf-8")
    (tmp_path / "UK-HPI-full-file-2027-13.csv").touch()
    (tmp_path / "UK-HPI-full-file-latest.csv").touch()
    assert find_hpi_file(tmp_path) == new
    assert load_historical_series(tmp_path).house_prices["2007-09"] == pytest.approx(180_000.0)


def test_source_check_needs_every_month(tmp_path: Path) -> None:
    """A source file that misses months a case needs fails the check."""
    _write_sources(tmp_path)
    with pytest.raises(ConfigError, match="2007-10"):
        check_source(tmp_path / "UK-HPI-full-file-2026-10.csv")
    write_complete_sources(tmp_path)
    for path in tmp_path.iterdir():
        check_source(path)


def write_complete_sources(folder: Path) -> None:
    """Write synthetic external source files that cover both historical windows."""
    months = _span("2007-09", "2024-01")
    houses = [f"01/{m[5:]}/{m[:4]},K02000001,200000" for m in months]
    (folder / "UK-HPI-full-file-2026-10.csv").write_text(
        "\n".join(["Date,AreaCode,AveragePrice", *houses]) + "\n", encoding="utf-8"
    )
    names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    rates = [f"15 {names[int(m[5:]) - 1]} {m[:4]},1.5" for m in months]
    (folder / "XUDLUSS.csv").write_text("\n".join(["DATE,XUDLUSS", *rates]), encoding="utf-8")
    keys = [m.replace("-", "") for m in months]
    _write_french(
        folder / "Developed_3_Factors_CSV.zip",
        "d.csv",
        ",Mkt-RF,RF\n" + "".join(f"{k},0.5,0.1\n" for k in keys),
    )
    _write_french(
        folder / "Portfolios_Formed_on_ME_CSV.zip",
        "u.csv",
        ",Hi 30\n" + "".join(f"{k},0.5\n" for k in keys),
    )
    _write_workbook(folder / "variable-paths-for-the-2025-bank-capital-stress-test.xlsx")


def test_run_stress_cases_needs_sources_for_market_cases() -> None:
    """Running every case without sources stops on the first market case."""
    with pytest.raises(ConfigError, match="2008-style crash"):
        run_stress_cases(SCENARIO, PRIORS, FITS, **_settings())


def test_unknown_case_stops() -> None:
    """An unknown case name is refused."""
    with pytest.raises(ConfigError, match="unknown stress case"):
        run_stress_case("storm", SCENARIO, PRIORS, FITS, **_settings())


def _write_sources(folder: Path) -> None:
    """Write synthetic external source files for the loader tests."""
    rows = ["Date,RegionName,AreaCode,AveragePrice"]
    for month, price in (("09/2007", 175052), ("03/2009", 142278), ("12/2021", 245189)):
        month_number, year = month.split("/")
        rows.append(f"01/{month_number}/{year},United Kingdom,K02000001,{price}")
    (folder / "UK-HPI-full-file-2026-10.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    _write_french(
        folder / "Developed_3_Factors_CSV.zip",
        "Developed_3_Factors.csv",
        ",Mkt-RF,RF\n200710,3.00,0.50\n200711,1.00,0.40\n",
    )
    _write_french(
        folder / "Portfolios_Formed_on_ME_CSV.zip",
        "Portfolios_Formed_on_ME.csv",
        ",Hi 30\n200710,2.03\n200711,1.00\n",
    )
    (folder / "XUDLUSS.csv").write_text(
        "DATE,XUDLUSS\n28 Sep 2007,2.0\n31 Oct 2007,2.0\n30 Nov 2007,2.0\n",
        encoding="utf-8",
    )
    _write_workbook(folder / "variable-paths-for-the-2025-bank-capital-stress-test.xlsx")


def _write_french(path: Path, name: str, text: str) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(name, text)


def _write_workbook(path: Path) -> None:
    """Write a minimal stress-test workbook with the columns the loader reads."""
    macro_header = [
        "",
        "UK CPI",
        "UK residential property price index",
        "UK equity prices",
        "Bank Rate",
        "US equity prices",
    ]
    macro_rows = [[], macro_header]
    labels = ["Q4 2023", "Q1 2024", "Q2 2024", "Q3 2024", "Q4 2024"]
    for label in labels:
        macro_rows.append([label, "100", "100", "100", "4.85", "100"])
    year, quarter = 2025, 1
    for index in range(20):
        label = f"Q{quarter} {year}"
        house = "72" if label == "Q4 2027" else "90"
        bank = "8" if label == "Q4 2025" else "5"
        macro_rows.append([label, "110", house, "51.7", bank, "43.4"])
        quarter += 1
        if quarter == 5:
            quarter = 1
            year += 1
    yield_rows = [
        [],
        ["", "UK government bond yields", "", "UK government real bond yields"],
        ["Maturity:", "0.25", "10", "10"],
    ]
    for label in [*labels, *[row[0] for row in macro_rows[2 + len(labels) :]]]:
        gilt = "4.32" if label == "Q4 2024" else "5.00"
        yield_rows.append([label, "4.00", gilt, "1.00"])
    _write_xlsx(
        path,
        {
            "Macroeconomic variables": macro_rows,
            "Yield curves": yield_rows,
        },
    )


def _write_xlsx(path: Path, sheets: dict[str, list[list[str]]]) -> None:
    """Write a simple xlsx workbook that `read_sheet` can open."""
    strings: list[str] = []
    index: dict[str, int] = {}

    def shared(value: str) -> int:
        if value not in index:
            index[value] = len(strings)
            strings.append(value)
        return index[value]

    def cell(row: int, column: int, value: str) -> str:
        letters = ""
        number = column
        while number:
            number, remainder = divmod(number - 1, 26)
            letters = chr(65 + remainder) + letters
        ref = f"{letters}{row}"
        try:
            float(value)
        except ValueError:
            return f'<c r="{ref}" t="s"><v>{shared(value)}</v></c>'
        if value == "":
            return ""
        return f'<c r="{ref}"><v>{value}</v></c>'

    workbook_sheets = []
    sheet_xml = {}
    for number, (name, rows) in enumerate(sheets.items(), start=1):
        workbook_sheets.append(f'<sheet name="{name}" sheetId="{number}" r:id="rId{number}"/>')
        body = []
        for row_number, row in enumerate(rows, start=1):
            cells = "".join(
                cell(row_number, column, value) for column, value in enumerate(row, start=1)
            )
            body.append(f'<row r="{row_number}">{cells}</row>')
        sheet_xml[number] = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f"<sheetData>{''.join(body)}</sheetData></worksheet>"
        )
    shared_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        f'count="{len(strings)}" uniqueCount="{len(strings)}">'
        + "".join(f"<si><t>{value}</t></si>" for value in strings)
        + "</sst>"
    )
    # Shared strings must be written after cells are encoded, because encoding fills `strings`.
    shared_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        f'count="{len(strings)}" uniqueCount="{len(strings)}">'
        + "".join(f"<si><t>{_xml(value)}</t></si>" for value in strings)
        + "</sst>"
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f"<sheets>{''.join(workbook_sheets)}</sheets></workbook>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(
            f'<Relationship Id="rId{number}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            f'Target="worksheets/sheet{number}.xml"/>'
            for number in sheet_xml
        )
        + "</Relationships>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("xl/workbook.xml", workbook)
        archive.writestr("xl/_rels/workbook.xml.rels", rels)
        archive.writestr("xl/sharedStrings.xml", shared_xml)
        for number, xml in sheet_xml.items():
            archive.writestr(f"xl/worksheets/sheet{number}.xml", xml)


def _xml(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;")
