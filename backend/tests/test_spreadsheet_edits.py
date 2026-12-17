"""Edits to a workbook are a fixed set of checked operations on a copy (#1294).

Feedback: "I wish the tool had a way to create or directly modify the
spreadsheets rather than having to introduce coding myself." These cover what
each operation writes, that the rest of the workbook is left alone, what a
formula may contain, and the size limits.
"""

import io
import zipfile

import openpyxl
import pytest
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Font

from app.services import spreadsheet_edits as se
from app.services.spreadsheet_edits import CellWrite, EditError, SheetEdit, apply_edits, check_formula

ROWS = [("Salaries", 1000, 300, 50), ("Students", 2000, 0, 25.5), ("Equipment", 0, 0, 0)]


def _book(rows=ROWS, *, notes=True, title_row=False) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Budget"
    if title_row:
        ws.append(["FY26 budget request"])
        ws.append([])
    ws.append(["Item", "Personnel", "Fringe", "Travel"])
    for cell in ws[ws.max_row]:
        cell.font = Font(bold=True)
    for row in rows:
        ws.append(list(row))
    if notes:
        other = wb.create_sheet("Notes")
        other["A1"] = "keep me"
        other["A1"].font = Font(italic=True, color="FF0000")
        other["B2"] = "=SUM(Budget!B2:B4)"
        other["C3"] = 0.25
        other["C3"].number_format = "0.0%"
        other.column_dimensions["A"].width = 42
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _edit(data, *ops, sheet="Budget", header_row=None):
    result = apply_edits(data, list(ops), sheet=sheet, header_row=header_row)
    return result, openpyxl.load_workbook(io.BytesIO(result.data))


def _error(data, *ops, sheet="Budget", header_row=None) -> EditError:
    with pytest.raises(EditError) as raised:
        apply_edits(data, list(ops), sheet=sheet, header_row=header_row)
    return raised.value


def test_a_total_column_is_a_formula_on_every_row_and_nothing_else_changes():
    data = _book()
    result, wb = _edit(data, SheetEdit(op="add_column", header="Total", formula="={Personnel}+{Fringe}+{travel}"))
    ws = wb["Budget"]
    assert [ws.cell(row=r, column=5).value for r in range(1, 5)] == ["Total", "=B2+C2+D2", "=B3+C3+D3", "=B4+C4+D4"]
    assert ws["E2"].data_type == "f" and ws["E1"].font.bold  # the header looks like its neighbours
    assert [(row[0].value, row[1].value) for row in ws.iter_rows(min_row=2, max_row=4)] == [(r[0], r[1]) for r in ROWS]
    notes = wb["Notes"]
    assert notes["A1"].value == "keep me" and notes["A1"].font.italic and notes["A1"].font.color.rgb == "00FF0000"
    assert notes["B2"].value == "=SUM(Budget!B2:B4)" and notes["C3"].number_format == "0.0%"
    assert notes.column_dimensions["A"].width == 42
    assert result.summaries == [
        "Sheet “Budget”: add column E “Total” with the formula =B2+C2+D2 (adjusted for each row) in rows 2–4"
    ]
    assert [(c.cell, c.before, c.after, c.kind) for c in result.cells] == [
        ("E1", "", "Total", "value"), ("E2", "", "=B2+C2+D2", "formula"),
        ("E3", "", "=B3+C3+D3", "formula"), ("E4", "", "=B4+C4+D4", "formula"),
    ]
    # The bytes handed in are the original: they are not what was edited.
    assert openpyxl.load_workbook(io.BytesIO(data))["Budget"].max_column == 4


def test_a_formula_names_columns_that_exist():
    error = _error(_book(), SheetEdit(op="add_column", header="Total", formula="={Personnel}+{Supplies}"))
    assert "There is no column “Supplies” in row 1" in str(error)
    assert "B “Personnel”" in error.hint and "D “Travel”" in error.hint


@pytest.mark.parametrize("formula,said", [
    ('=WEBSERVICE("http://example.com/x")', "uses WEBSERVICE"),
    ('=HYPERLINK("http://example.com","open")', "uses HYPERLINK"),
    ('=INDIRECT("A1")', "uses INDIRECT"),
    ("=cmd|' /C calc'!A0", "not a sheet of this workbook"),
    ("=cmd|A0", "contains “|”"),
    ("=[other.xlsx]Sheet1!A1", "refers to “Sheet1”"),
    ("=[other.xlsx]Budget!A1", "contains “[”"),
    ("='C:\\x\\[b.xlsx]S'!A1", "not a sheet of this workbook"),
    ("=Payroll!A1", "refers to “Payroll”"),
    ("=SUM(A1", "brackets"),
    ("=SUM(A1))", "brackets"),
    ("=A1;B1", "contains “;”"),
    ('="abc', "never closed"),
    ("=@SUM(A1)", "contains “@”"),
    ("={1,2}", "contains “{”"),
    ("=A1\n+B1", "not allowed"),
    ("SUM(A1)", "starts with ="),
    ("=", "starts with ="),
    ("=1+" + "1+" * 300 + "1", "characters long"),
])
def test_a_formula_that_reaches_outside_the_workbook_or_is_malformed_is_refused(formula, said):
    with pytest.raises(EditError) as raised:
        check_formula(formula, ["Budget", "Notes"])
    assert said in str(raised.value)


@pytest.mark.parametrize("formula,stored", [
    ('=IF(B2>0,"yes (ok); fine","no")', '=IF(B2>0,"yes (ok); fine","no")'),
    ("=Notes!A1+1", "=Notes!A1+1"),
    ("='Budget'!B2*2", "='Budget'!B2*2"),
    ("=ROUND(SUM($B$2:B4)/3, 2)", "=ROUND(SUM($B$2:B4)/3, 2)"),
    ("=B2*10%", "=B2*10%"),
    ("=XLOOKUP(A2,A:A,B:B)", "=_xlfn.XLOOKUP(A2,A:A,B:B)"),
    ("=_xlfn.XLOOKUP(A2,A:A,B:B)", "=_xlfn.XLOOKUP(A2,A:A,B:B)"),
    ('=ifs(B2>1,"IFS(x)",TRUE,"")', '=_xlfn.IFS(B2>1,"IFS(x)",TRUE,"")'),
])
def test_arithmetic_over_this_workbooks_cells_is_stored_as_written(formula, stored):
    assert check_formula(formula, ["Budget", "Notes"]) == stored


def test_a_value_that_starts_with_an_equals_sign_is_stored_as_text_never_as_a_formula():
    result, wb = _edit(_book(), SheetEdit(op="set_cells", cells=[CellWrite(cell="F2", value='=HYPERLINK("http://x","y")')]))
    cell = wb["Budget"]["F2"]
    assert cell.data_type == "s" and cell.value == '=HYPERLINK("http://x","y")'
    sheet_xml = zipfile.ZipFile(io.BytesIO(result.data)).read("xl/worksheets/sheet1.xml").decode()
    assert "<f>" not in sheet_xml
    assert any("written as text, not as a formula" in note for note in result.notes)


def test_fill_column_replaces_or_fills_only_the_gaps():
    data = _book([("a", 1, None, 5), ("b", 2, 7, 6)])
    _result, wb = _edit(data, SheetEdit(op="fill_column", column="Fringe", value=0, only_blank=True))
    assert [wb["Budget"][f"C{r}"].value for r in (2, 3)] == [0, 7]
    result, wb = _edit(data, SheetEdit(op="fill_column", column="fringe", formula="=ROUND({Personnel}*0.3,2)"))
    assert [wb["Budget"][f"C{r}"].value for r in (1, 2, 3)] == ["Fringe", "=ROUND(B2*0.3,2)", "=ROUND(B3*0.3,2)"]
    assert "replacing what is there" in result.summaries[0]
    assert [(c.cell, c.before) for c in result.cells] == [("C2", ""), ("C3", "7")]
    assert "no empty cells" in str(_error(_book(), SheetEdit(op="fill_column", column="Fringe", value=1, only_blank=True)))
    assert "needs a formula or a value" in str(_error(_book(), SheetEdit(op="fill_column", column="Fringe")))
    both = _error(_book(), SheetEdit(op="fill_column", column="Fringe", value=1, formula="=1"))
    assert "not both" in str(both)


def test_rename_and_the_header_rules():
    result, wb = _edit(_book(), SheetEdit(op="rename_column", column="Travel", header="  Travel   (domestic) "))
    assert wb["Budget"]["D1"].value == "Travel (domestic)"
    assert result.summaries == ["Sheet “Budget”: rename column D from “Travel” to “Travel (domestic)”"]
    assert "already a column headed “fringe”" in str(_error(_book(), SheetEdit(op="rename_column", column="Travel", header="fringe")))
    assert "already a column headed “TRAVEL”" in str(_error(_book(), SheetEdit(op="add_column", header="TRAVEL", value=1)))
    assert "needs a header" in str(_error(_book(), SheetEdit(op="add_column", header="  ")))
    assert "limited to 100" in str(_error(_book(), SheetEdit(op="add_column", header="x" * 101)))


def test_headers_that_repeat_are_addressed_by_letter():
    wb = openpyxl.Workbook()
    wb.active.append(["Name", "Amount", "Amount"])
    wb.active.append(["a", 1, 2])
    out = io.BytesIO()
    wb.save(out)
    error = _error(out.getvalue(), SheetEdit(op="format_column", column="Amount", format="currency"), sheet=None)
    assert "2 columns are headed “Amount”" in str(error) and error.hint == "Say which by its letter: B or C."
    _result, book = _edit(out.getvalue(), SheetEdit(op="format_column", column="C", format="currency"), sheet=None)
    assert book.active["C2"].number_format == '"$"#,##0.00' and book.active["B2"].number_format == "General"


def test_set_cells_writes_clears_and_refuses_what_it_cannot_address():
    result, wb = _edit(_book(), SheetEdit(op="set_cells", cells=[
        CellWrite(cell="b2", value=1500), CellWrite(cell="$A$4", value=""), CellWrite(cell="F1", value="Note"),
        CellWrite(cell="E5", formula="=SUM(B2:B4)"), CellWrite(cell="F2", value=True),
    ]))
    ws = wb["Budget"]
    assert (ws["B2"].value, ws["A4"].value, ws["F1"].value, ws["E5"].value, ws["F2"].value) == (1500, None, "Note", "=SUM(B2:B4)", True)
    assert {c.cell: (c.before, c.after) for c in result.cells}["B2"] == ("1000", "1500")
    assert {c.cell: (c.before, c.after) for c in result.cells}["A4"] == ("Equipment", "")
    assert "not a cell address" in str(_error(_book(), SheetEdit(op="set_cells", cells=[CellWrite(cell="Total", value=1)])))
    assert "outside" in str(_error(_book(), SheetEdit(op="set_cells", cells=[CellWrite(cell="A999999", value=1)])))
    assert "needs the cells" in str(_error(_book(), SheetEdit(op="set_cells")))
    many = [CellWrite(cell=f"F{n}", value=n) for n in range(1, se.MAX_CELLS_PER_SET + 2)]
    assert "at most 500 cells" in str(_error(_book(), SheetEdit(op="set_cells", cells=many)))
    long_text = _error(_book(), SheetEdit(op="set_cells", cells=[CellWrite(cell="F2", value="x" * 2001)]))
    assert "limited to 2,000 characters" in str(long_text)


def test_a_merged_cell_is_not_written():
    wb = openpyxl.load_workbook(io.BytesIO(_book(notes=False)))
    wb.active.merge_cells("F2:G3")
    out = io.BytesIO()
    wb.save(out)
    error = _error(out.getvalue(), SheetEdit(op="set_cells", cells=[CellWrite(cell="G3", value=1)]))
    assert "Cell G3 is part of a merged range" in str(error)


def test_format_column_sets_the_number_format_of_the_rows_only():
    result, wb = _edit(_book(), SheetEdit(op="format_column", column="Personnel", format="currency", decimals=0),
                       SheetEdit(op="format_column", column="Travel", format="percent", decimals=1))
    ws = wb["Budget"]
    assert ws["B2"].number_format == '"$"#,##0' and ws["B1"].number_format == "General" and ws["B2"].value == 1000
    assert ws["D3"].number_format == "0.0%"
    assert all(c.kind == "format" for c in result.cells) and len(result.cells) == 6
    assert any("2000%" in note for note in result.notes)
    assert "between 0 and 6" in str(_error(_book(), SheetEdit(op="format_column", column="Travel", format="number", decimals=9)))
    assert "needs a format" in str(_error(_book(), SheetEdit(op="format_column", column="Travel")))


def test_clean_column_tidies_text_and_turns_written_amounts_into_numbers():
    data = _book([("  Salaries ", " $1,200.50 ", 1, 1), ("a   b", "(500)", 1, 1), ("ok", "02134", 1, 1), ("x", "12%", 1, 1),
                  ("y", 7, 1, 1), ("z", "=1+1", 1, 1)], notes=False)
    result, wb = _edit(data, SheetEdit(op="clean_column", column="Personnel", clean=["trim", "to_number"]),
                       SheetEdit(op="clean_column", column="Item", clean=["collapse_spaces", "upper"]))
    ws = wb["Budget"]
    assert [ws[f"B{r}"].value for r in range(2, 8)] == [1200.5, -500, "02134", 0.12, 7, "=1+1"]
    assert ws["B2"].number_format == '"$"#,##0.00' and ws["B5"].number_format == "0%"
    assert [ws[f"A{r}"].value for r in range(2, 5)] == ["SALARIES", "A B", "OK"]
    assert "3 cells changed" in result.summaries[0]
    nothing = _error(data, SheetEdit(op="clean_column", column="Fringe", clean=["trim"]))
    assert "needed cleaning" in str(nothing)
    assert "needs the fixes" in str(_error(data, SheetEdit(op="clean_column", column="Fringe")))


def test_text_that_only_changes_type_is_still_a_change():
    data = _book([("a", "5", 1, 1)], notes=False)
    result, wb = _edit(data, SheetEdit(op="clean_column", column="Personnel", clean=["to_number"]))
    assert wb["Budget"]["B2"].value == 5
    assert [(c.cell, c.before, c.after) for c in result.cells] == [("B2", "5 (text)", "5 (number)")]


def test_a_total_row_sums_the_rows_above_and_keeps_their_format():
    wb = openpyxl.load_workbook(io.BytesIO(_book(notes=False)))
    for row in range(2, 5):
        wb.active[f"B{row}"].number_format = '"$"#,##0'
    out = io.BytesIO()
    wb.save(out)
    result, book = _edit(out.getvalue(), SheetEdit(op="add_total_row", columns=["Personnel", "Travel"]))
    ws = book["Budget"]
    assert (ws["A5"].value, ws["B5"].value, ws["C5"].value, ws["D5"].value) == ("Total", "=SUM(B2:B4)", None, "=SUM(D2:D4)")
    assert ws["B5"].number_format == '"$"#,##0'
    assert "add a row 5 “Total” with =SUM() of rows 2–4" in result.summaries[0]
    assert any("already a total or subtotal" in note for note in result.notes)
    _result, book = _edit(out.getvalue(), SheetEdit(op="add_total_row", column="Fringe", function="average", label="Mean"))
    assert (book["Budget"]["A5"].value, book["Budget"]["C5"].value) == ("Mean", "=AVERAGE(C2:C4)")
    assert "needs the columns" in str(_error(out.getvalue(), SheetEdit(op="add_total_row")))


def test_operations_apply_in_order_and_a_later_one_can_use_an_earlier_ones_column():
    result, wb = _edit(
        _book(),
        SheetEdit(op="add_column", header="Total", formula="={Personnel}+{Fringe}+{Travel}", format="currency"),
        SheetEdit(op="add_column", header="Share", formula="={Total}/SUM({Total})"),
        SheetEdit(op="add_total_row", columns=["Total"]),
    )
    ws = wb["Budget"]
    assert ws["E3"].number_format == '"$"#,##0.00' and ws["F3"].value == "=E3/SUM(E3)"
    assert ws["E5"].value == "=SUM(E2:E4)" and ws["E5"].number_format == '"$"#,##0.00'
    assert len(result.summaries) == 3


def test_nothing_is_returned_when_any_operation_fails():
    error = _error(_book(), SheetEdit(op="add_column", header="Total", value=1),
                   SheetEdit(op="format_column", column="Missing", format="currency"))
    assert str(error).startswith("Operation 2 (format_column): There is no column “Missing”")


def test_the_header_row_is_found_below_a_title_or_given():
    data = _book(title_row=True, notes=False)
    result, wb = _edit(data, SheetEdit(op="add_column", header="Total", formula="={Personnel}+{Fringe}"))
    assert result.header_row == 3 and wb["Budget"]["E3"].value == "Total" and wb["Budget"]["E4"].value == "=B4+C4"
    assert wb["Budget"]["A1"].value == "FY26 budget request"
    forced, wb = _edit(data, SheetEdit(op="add_column", header="Flag", value="x"), header_row=4)
    assert forced.header_row == 4 and wb["Budget"]["E4"].value == "Flag" and wb["Budget"]["E5"].value == "x"
    assert "Row 2 of sheet “Budget” is empty" in str(_error(data, SheetEdit(op="add_column", header="x"), header_row=2))


def test_blank_rows_inside_the_table_are_left_blank():
    data = _book([("a", 1, 1, 1), (None, None, None, None), ("b", 2, 2, 2)], notes=False)
    result, wb = _edit(data, SheetEdit(op="add_column", header="Total", formula="={Personnel}+{Fringe}"))
    assert [wb["Budget"][f"E{r}"].value for r in (2, 3, 4)] == ["=B2+C2", None, "=B4+C4"]
    assert "2 rows from 2 to 4 (blank rows skipped)" in result.summaries[0]


def test_the_sheet_must_be_chosen_exist_and_be_unprotected():
    data = _book()
    choose = _error(data, SheetEdit(op="add_column", header="x"), sheet=None)
    assert str(choose) == "Say which sheet to edit." and "“Budget”, “Notes”" in choose.hint
    assert "There is no sheet “Payroll”" in str(_error(data, SheetEdit(op="add_column", header="x"), sheet="Payroll"))
    _result, wb = _edit(_book(notes=False), SheetEdit(op="add_column", header="x", value=1), sheet=None)
    assert wb.active["E1"].value == "x"
    book = openpyxl.load_workbook(io.BytesIO(data))
    book["Budget"].protection.sheet = True
    out = io.BytesIO()
    book.save(out)
    assert "is protected" in str(_error(out.getvalue(), SheetEdit(op="add_column", header="x", value=1)))


def test_an_edit_that_changes_nothing_says_so():
    error = _error(_book(), SheetEdit(op="set_cells", cells=[CellWrite(cell="B2", value=1000)]))
    assert "change nothing" in str(error)


def test_limits_on_operations_sheet_size_cells_changed_and_file_size(monkeypatch):
    data = _book()
    op = SheetEdit(op="add_column", header="x", value=1)
    assert "at most 20 operations; this has 21" in str(_error(data, *[op] * 21))
    assert "no operations" in str(_error(data))
    monkeypatch.setattr(se, "MAX_CELLS_CHANGED", 3)
    assert "change more than 3 cells" in str(_error(data, op))
    monkeypatch.setattr(se, "MAX_CELLS_CHANGED", 50_000)
    monkeypatch.setattr(se, "MAX_SHEET_ROWS", 3)
    too_large = _error(data, op)
    assert "too large to edit here: 4 rows by 4 columns" in str(too_large)
    monkeypatch.setattr(se, "MAX_SHEET_ROWS", 20_000)
    monkeypatch.setattr(se, "MAX_SHEET_COLUMNS", 4)
    assert "already has 4 columns; the limit is 4" in str(_error(data, op))
    monkeypatch.setattr(se, "MAX_SHEET_COLUMNS", 200)
    monkeypatch.setattr(se, "MAX_UNPACKED_BYTES", 100)
    assert "too large to edit here once unpacked" in str(_error(data, op))
    monkeypatch.setattr(se, "MAX_FILE_BYTES", 100)
    assert "chat edits workbooks up to" in str(_error(data, op))


def test_a_file_that_is_not_a_workbook_or_has_macros_is_refused():
    op = SheetEdit(op="add_column", header="x", value=1)
    assert "not a readable .xlsx workbook" in str(_error(b"Item,Amount\na,1\n", op))
    with_macros = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(_book())) as source, zipfile.ZipFile(with_macros, "w") as target:
        for item in source.infolist():
            target.writestr(item, source.read(item.filename))
        target.writestr("xl/vbaProject.bin", b"macro")
    assert "contains macros" in str(_error(with_macros.getvalue(), op))
    not_a_workbook = io.BytesIO()
    with zipfile.ZipFile(not_a_workbook, "w") as target:
        target.writestr("hello.txt", "hi")
    assert "could not be opened for editing" in str(_error(not_a_workbook.getvalue(), op))


def test_a_workbook_with_a_chart_is_edited_with_a_warning():
    wb = openpyxl.load_workbook(io.BytesIO(_book(notes=False)))
    chart = BarChart()
    chart.add_data(Reference(wb.active, min_col=2, min_row=1, max_row=4), titles_from_data=True)
    wb.active.add_chart(chart, "H2")
    out = io.BytesIO()
    wb.save(out)
    result, _wb = _edit(out.getvalue(), SheetEdit(op="add_column", header="x", value=1))
    assert len(result.warnings) == 1 and "charts, images or shapes" in result.warnings[0]
    assert apply_edits(_book(), [SheetEdit(op="add_column", header="x", value=1)], sheet="Budget").warnings == []


def test_renaming_the_header_of_an_excel_table_renames_the_tables_column_too():
    from openpyxl.worksheet.table import Table

    wb = openpyxl.load_workbook(io.BytesIO(_book(notes=False)))
    wb.active.add_table(Table(displayName="Costs", ref="A1:D4"))
    out = io.BytesIO()
    wb.save(out)
    _result, book = _edit(out.getvalue(), SheetEdit(op="rename_column", column="Travel", header="Trips"))
    table = book["Budget"].tables["Costs"]
    assert book["Budget"]["D1"].value == "Trips" and [c.name for c in table.tableColumns] == ["Item", "Personnel", "Fringe", "Trips"]
    assert table.ref == "A1:D4"
    cleared = _error(out.getvalue(), SheetEdit(op="set_cells", cells=[CellWrite(cell="B1", value="")]))
    assert "Cell B1 is the header of a table column" in str(cleared)
    formula = _error(out.getvalue(), SheetEdit(op="set_cells", cells=[CellWrite(cell="B1", formula="=1+1")]))
    assert "cannot hold a formula" in str(formula)
