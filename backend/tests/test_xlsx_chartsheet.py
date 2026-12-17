"""An Excel workbook with a chartsheet is read, not failed (#1303).

A chartsheet is a tab that holds only a chart. openpyxl lists it in
``sheetnames`` next to the worksheets, but it has no cells and none of the
worksheet API, so reading every listed name as a worksheet failed the whole
workbook with "'Chartsheet' object has no attribute 'max_row'".
"""

from pathlib import Path

import openpyxl
import pytest
from openpyxl.chart import BarChart, Reference

from app.services.document_readers import (
    extract_sheet_json_from_xlsx,
    extract_text_from_xlsx,
)
from app.services.kb_test_query_import import (
    TestQueryImportError,
    parse_test_query_import,
)


def _workbook(
    tmp_path: Path,
    *,
    chart_first: bool = False,
    chart_active: bool = False,
    chart_only: bool = False,
    formula: bool = False,
) -> str:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Budget"
    ws.append(["query", "amount"])
    ws.append(["Salaries", 100])
    ws.append(["Travel", 25])
    if formula:
        # Written by openpyxl, so the formula has no saved result.
        ws.append(["Total", "=SUM(B2:B3)"])

    chartsheet = wb.create_chartsheet("Spending chart")
    chart = BarChart()
    chart.add_data(Reference(ws, min_col=2, min_row=1, max_row=3), titles_from_data=True)
    chartsheet.add_chart(chart)

    notes = wb.create_sheet("Notes")
    notes.append(["note"])
    notes.append(["After the chart"])

    if chart_first:
        wb.move_sheet("Spending chart", -1)
    if chart_active:
        wb.active = wb.sheetnames.index("Spending chart")
    if chart_only:
        del wb["Budget"]
        del wb["Notes"]

    path = tmp_path / "book.xlsx"
    wb.save(path)
    return str(path)


@pytest.mark.parametrize("chart_first", [False, True])
def test_text_reader_skips_chartsheet(tmp_path: Path, chart_first: bool) -> None:
    text = extract_text_from_xlsx(_workbook(tmp_path, chart_first=chart_first))

    assert "## Budget" in text
    assert "| Salaries | 100 |" in text
    # The worksheet after the chartsheet is read too.
    assert "## Notes" in text
    assert "After the chart" in text
    assert "Spending chart" not in text


@pytest.mark.parametrize("chart_first", [False, True])
def test_viewer_reader_skips_chartsheet(tmp_path: Path, chart_first: bool) -> None:
    data = extract_sheet_json_from_xlsx(_workbook(tmp_path, chart_first=chart_first))

    assert [s["name"] for s in data["sheets"]] == ["Budget", "Notes"]
    budget = data["sheets"][0]
    assert budget["headers"] == ["query", "amount"]
    assert budget["rows"] == [["Salaries", "100"], ["Travel", "25"]]
    assert data["sheets"][1]["rows"] == [["After the chart"]]


def test_uncached_formula_is_still_evaluated_beside_a_chartsheet(tmp_path: Path) -> None:
    path = _workbook(tmp_path, formula=True)

    assert "| Total | 125 |" in extract_text_from_xlsx(path)
    budget = extract_sheet_json_from_xlsx(path)["sheets"][0]
    assert budget["rows"][-1] == ["Total", "125"]


def test_workbook_of_only_chartsheets_reads_as_empty(tmp_path: Path) -> None:
    path = _workbook(tmp_path, chart_only=True)

    assert extract_text_from_xlsx(path) == ""
    assert extract_sheet_json_from_xlsx(path) == {"sheets": []}


def test_query_import_reads_first_worksheet_when_saved_on_a_chartsheet(tmp_path: Path) -> None:
    path = _workbook(tmp_path, chart_first=True, chart_active=True)

    rows, errors = parse_test_query_import("book.xlsx", Path(path).read_bytes())

    assert [r["query"] for r in rows] == ["Salaries", "Travel"]
    assert errors == []


def test_query_import_of_only_chartsheets_says_the_file_is_empty(tmp_path: Path) -> None:
    path = _workbook(tmp_path, chart_only=True)

    with pytest.raises(TestQueryImportError, match="The file is empty"):
        parse_test_query_import("book.xlsx", Path(path).read_bytes())


def _add_chartsheet(wb: openpyxl.Workbook) -> None:
    """A chart tab named Chart1, charting the first worksheet."""
    chart = BarChart()
    chart.add_data(Reference(wb.worksheets[0], min_col=1, min_row=1, max_row=2))
    wb.create_chartsheet("Chart1").add_chart(chart)


def _import_workbook(tmp_path: Path, sheets: list[tuple[str, list[list[str]], str]]) -> bytes:
    """A workbook of (title, rows, sheet_state) tabs, saved on a chartsheet."""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows, state in sheets:
        ws = wb.create_sheet(title)
        for row in rows:
            ws.append(row)
        ws.sheet_state = state
    _add_chartsheet(wb)
    wb.active = wb.sheetnames.index("Chart1")
    path = tmp_path / "import.xlsx"
    wb.save(path)
    return path.read_bytes()


def test_query_import_prefers_a_visible_sheet_over_a_hidden_first_one(tmp_path: Path) -> None:
    data = _import_workbook(tmp_path, [
        ("HiddenFirst", [["query"], ["Old hidden question"]], "hidden"),
        ("Visible", [["query"], ["Current question"]], "visible"),
    ])

    rows, errors = parse_test_query_import("import.xlsx", data)

    assert [r["query"] for r in rows] == ["Current question"]
    assert errors == []


def test_query_import_skips_an_empty_first_sheet(tmp_path: Path) -> None:
    data = _import_workbook(tmp_path, [
        ("Blank", [], "visible"),
        ("Questions", [["query"], ["Later question"]], "visible"),
    ])

    rows, _errors = parse_test_query_import("import.xlsx", data)

    assert [r["query"] for r in rows] == ["Later question"]


def test_query_import_reads_a_hidden_sheet_when_no_visible_one_has_data(tmp_path: Path) -> None:
    data = _import_workbook(tmp_path, [
        ("Blank", [], "visible"),
        ("HiddenData", [["query"], ["Hidden question"]], "hidden"),
    ])

    rows, _errors = parse_test_query_import("import.xlsx", data)

    assert [r["query"] for r in rows] == ["Hidden question"]


def test_query_import_still_reads_the_active_worksheet(tmp_path: Path) -> None:
    """An ordinary active worksheet is read as before, even with others around."""
    wb = openpyxl.Workbook()
    first = wb.active
    first.title = "First"
    first.append(["query"])
    first.append(["First question"])
    second = wb.create_sheet("Second")
    second.append(["query"])
    second.append(["Active question"])
    _add_chartsheet(wb)
    wb.active = wb.sheetnames.index("Second")
    path = tmp_path / "active.xlsx"
    wb.save(path)

    rows, _errors = parse_test_query_import("active.xlsx", path.read_bytes())

    assert [r["query"] for r in rows] == ["Active question"]
