"""The uncached-formula scan must not re-measure the sheet on every row.

openpyxl's ``Worksheet.max_column`` is not cached: every read scans all the
sheet's cells. Reading it once per row made ``extract_text_from_xlsx`` and
``extract_sheet_json_from_xlsx`` quadratic in sheet size, so dense workbooks
took minutes or timed out (#1278).
"""

from __future__ import annotations

import openpyxl
import pytest
from openpyxl.worksheet.worksheet import Worksheet

from app.services import document_readers
from app.services.document_readers import (
    extract_sheet_json_from_xlsx,
    extract_text_from_xlsx,
)

ROWS = 300


@pytest.fixture
def workbook_path(tmp_path):
    """A sheet whose only uncached formula is in its last row.

    The scan stops at the first uncached formula, so it has to walk every row
    to get here. (A workbook saved by Excel has cached values throughout and
    is walked in full the same way.)
    """
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append(["Item", "Amount", "Double"])
    for i in range(2, ROWS + 2):
        ws.append([f"row {i}", i, i * 2])
    # openpyxl writes a formula with no cached value.
    ws.append(["Total", f"=SUM(B2:B{ROWS + 1})", ""])
    path = tmp_path / "dense.xlsx"
    wb.save(path)
    return str(path)


@pytest.fixture
def dimension_reads(monkeypatch):
    """Count reads of the two uncached openpyxl dimension properties."""
    reads = {"max_row": 0, "max_column": 0}
    real_row = Worksheet.max_row
    real_col = Worksheet.max_column

    def max_row(self):
        reads["max_row"] += 1
        return real_row.fget(self)

    def max_column(self):
        reads["max_column"] += 1
        return real_col.fget(self)

    monkeypatch.setattr(Worksheet, "max_row", property(max_row))
    monkeypatch.setattr(Worksheet, "max_column", property(max_column))
    return reads


@pytest.fixture
def no_formula_engine(monkeypatch):
    """Keep the test on the scan: skip the (slow, separate) formula engine."""
    calls: list[str] = []

    def fake(path):
        calls.append(path)
        return {}

    monkeypatch.setattr(document_readers, "_evaluate_xlsx_formulas", fake)
    return calls


@pytest.mark.parametrize("reader", [extract_text_from_xlsx, extract_sheet_json_from_xlsx])
def test_dimension_reads_do_not_grow_with_rows(
    reader, workbook_path, dimension_reads, no_formula_engine
):
    reader(workbook_path)
    # A handful per sheet is fine; one per row (300+) is the regression.
    assert dimension_reads["max_column"] < 20, dimension_reads


def test_uncached_formula_still_triggers_the_engine(workbook_path, no_formula_engine):
    extract_text_from_xlsx(workbook_path)
    assert no_formula_engine == [workbook_path]


def test_workbook_without_formulas_skips_the_engine(tmp_path, no_formula_engine):
    wb = openpyxl.Workbook()
    wb.active.append(["Item", "Amount"])
    wb.active.append(["a", 1])
    path = tmp_path / "plain.xlsx"
    wb.save(path)

    text = extract_text_from_xlsx(str(path))

    assert no_formula_engine == []
    assert "Amount" in text


def test_uncached_formula_on_a_later_sheet_is_found(tmp_path, no_formula_engine):
    wb = openpyxl.Workbook()
    wb.active.append(["Item", "Amount"])
    second = wb.create_sheet("Totals")
    second.append(["Total", "=1+1"])
    path = tmp_path / "second.xlsx"
    wb.save(path)

    extract_sheet_json_from_xlsx(str(path))

    assert no_formula_engine == [str(path)]
