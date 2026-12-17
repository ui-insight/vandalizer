"""A fixed set of edits to an .xlsx workbook, applied to a copy of its bytes (#1294).

Feedback: "I wish the tool had a way to create or directly modify the
spreadsheets rather than having to introduce coding myself." Chat answered a
request such as "add a Total column" with a formula or VBA for the person to
apply in Excel.

``apply_edits`` takes a workbook's bytes and a list of operations and returns
new bytes with every cell it changed. It never touches the bytes it was given
and never runs anything: each operation is one of the kinds below, checked
before it is applied, and a formula is text written into a cell for Excel to
work out (``check_formula`` says what such text may contain).

Only what can be done without moving existing cells is here, because openpyxl
does not rewrite the formulas, charts or named ranges that point at a cell
when rows or columns shift: a new column goes to the right of everything on
the sheet and a total row below everything. Deleting rows, sorting in place
and inserting a column in the middle are not offered.
"""

from __future__ import annotations

import datetime
import io
import math
import re
import zipfile
from copy import copy
from dataclasses import dataclass, field
from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, Field

MAX_FILE_BYTES = 15 * 1024 * 1024
MAX_UNPACKED_BYTES = 80 * 1024 * 1024
MAX_OPERATIONS = 20
MAX_SHEET_ROWS = 20_000
MAX_SHEET_COLUMNS = 200
MAX_SHEET_CELLS = 500_000
MAX_CELLS_CHANGED = 50_000
MAX_CELLS_PER_SET = 500
MAX_FORMULA_CHARS = 500
MAX_TEXT_CHARS = 2_000
MAX_HEADER_CHARS = 100
MAX_TOTAL_COLUMNS = 50
HEADER_SCAN_ROWS = 50

OPERATIONS = ("add_column", "fill_column", "rename_column", "set_cells", "format_column", "clean_column",
              "add_total_row")
CLEAN_STEPS = ("trim", "collapse_spaces", "upper", "lower", "title", "to_number")
TOTAL_FUNCTIONS = {"sum": "SUM", "average": "AVERAGE", "count": "COUNT", "min": "MIN", "max": "MAX"}

# What a formula may call. Everything here computes from cells; nothing reads
# a file, a web address or another program (WEBSERVICE, HYPERLINK, RTD, CALL,
# REGISTER.ID, DDE and INDIRECT are absent on purpose).
ALLOWED_FUNCTIONS = frozenset({
    "SUM", "SUMIF", "SUMIFS", "SUMPRODUCT", "AVERAGE", "AVERAGEIF", "AVERAGEIFS", "MEDIAN", "MIN", "MAX",
    "MINIFS", "MAXIFS", "COUNT", "COUNTA", "COUNTBLANK", "COUNTIF", "COUNTIFS", "ROUND", "ROUNDUP",
    "ROUNDDOWN", "INT", "TRUNC", "ABS", "MOD", "POWER", "SQRT", "CEILING", "FLOOR", "IF", "IFS", "IFERROR",
    "IFNA", "AND", "OR", "NOT", "XOR", "SWITCH", "ISBLANK", "ISNUMBER", "ISTEXT", "ISERROR", "LEFT", "RIGHT",
    "MID", "LEN", "TRIM", "CLEAN", "UPPER", "LOWER", "PROPER", "CONCAT", "CONCATENATE", "TEXTJOIN",
    "SUBSTITUTE", "REPLACE", "FIND", "SEARCH", "TEXT", "VALUE", "EXACT", "REPT", "DATE", "YEAR", "MONTH",
    "DAY", "TODAY", "NOW", "EDATE", "EOMONTH", "DATEDIF", "DAYS", "WEEKDAY", "NETWORKDAYS", "WORKDAY",
    "DATEVALUE", "VLOOKUP", "HLOOKUP", "XLOOKUP", "INDEX", "MATCH", "ROW", "COLUMN", "N", "T", "TRUE", "FALSE",
})
# Functions newer than the file format: Excel shows #NAME? for them unless
# the file stores them with this prefix.
_NEWER_FUNCTIONS = frozenset({"CONCAT", "IFS", "MAXIFS", "MINIFS", "SWITCH", "TEXTJOIN", "XLOOKUP", "IFNA",
                              "DAYS", "XOR"})
_XLFN = "_xlfn."

_STRING = re.compile(r'"(?:[^"]|"")*"')
_QUOTED_SHEET = re.compile(r"'((?:[^']|'')+)'!")
_PLAIN_SHEET = re.compile(r"([A-Za-z_][A-Za-z0-9_.]*)!")
_FUNCTION = re.compile(r"([A-Za-z_][A-Za-z0-9_.]*)\s*\(")
_FORMULA_CHARS = re.compile(r"[A-Za-z0-9_.$:,()+\-*/^&=<>% ]*")
_PLACEHOLDER = re.compile(r"\{([^{}]{1,%d})\}" % MAX_HEADER_CHARS)
_CELL = re.compile(r"^\$?([A-Za-z]{1,3})\$?([1-9]\d{0,6})$")
_LETTERS = re.compile(r"^[A-Za-z]{1,3}$")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

Scalar = Union[bool, int, float, str]


class EditError(ValueError):
    """An edit that cannot be made as asked. ``hint`` says what to pass instead."""

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.hint = hint


class CellWrite(BaseModel):
    cell: str = Field(description="The cell's address, e.g. H2.")
    value: Optional[Scalar] = Field(default=None, description="Text, a number or true/false. Empty clears the cell.")
    formula: Optional[str] = Field(default=None, description="An Excel formula starting with =, instead of value.")


class SheetEdit(BaseModel):
    """One change to a sheet. Which fields apply depends on ``op``."""

    op: Literal["add_column", "fill_column", "rename_column", "set_cells", "format_column", "clean_column",
                "add_total_row"]
    column: Optional[str] = Field(
        default=None, description="An existing column, by its header (or its letter when headers repeat).",
    )
    header: Optional[str] = Field(default=None, description="add_column: the new column's header. rename_column: the new name.")
    formula: Optional[str] = Field(
        default=None,
        description="add_column / fill_column: an Excel formula for every row, starting with =. Refer to a column "
                    "by its header in braces: ={Personnel}+{Fringe}+{Travel}.",
    )
    value: Optional[Scalar] = Field(default=None, description="add_column / fill_column: one value for every row, instead of a formula.")
    only_blank: bool = Field(default=False, description="fill_column: write only the cells that are empty.")
    cells: Optional[list[CellWrite]] = Field(default=None, description="set_cells: the cells to write.")
    format: Optional[Literal["currency", "percent", "number", "integer", "date", "text"]] = Field(
        default=None, description="format_column, or add_column / add_total_row to format what they write.",
    )
    decimals: Optional[int] = Field(default=None, description="Decimal places for currency, percent or number (0 to 6).")
    clean: Optional[list[Literal["trim", "collapse_spaces", "upper", "lower", "title", "to_number"]]] = Field(
        default=None, description="clean_column: the fixes to apply to the column's text cells, in order.",
    )
    columns: Optional[list[str]] = Field(default=None, description="add_total_row: the columns to total.")
    function: Optional[Literal["sum", "average", "count", "min", "max"]] = Field(default=None, description="add_total_row: defaults to sum.")
    label: Optional[str] = Field(default=None, description='add_total_row: the row\'s label, "Total" unless given.')


@dataclass
class CellChange:
    cell: str
    before: str
    after: str
    kind: str = "value"  # value, formula or format


@dataclass
class EditResult:
    data: bytes
    sheet: str
    header_row: int
    summaries: list[str] = field(default_factory=list)
    cells: list[CellChange] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Formulas
# ---------------------------------------------------------------------------


def check_formula(formula: str, sheet_names: list[str]) -> str:
    """*formula* as it is stored, or ``EditError`` saying why it is refused.

    A formula is only ever text in a cell: nothing here evaluates it. What it
    may contain is still limited to arithmetic over cells of this workbook
    with the functions in ``ALLOWED_FUNCTIONS``, so a formula that came from
    a document the model read cannot reach outside the file (a link to
    another workbook, a web request, a DDE command).
    """
    text = (formula or "").strip()
    if not text.startswith("=") or len(text) < 2:
        raise EditError("A formula starts with = and says what to calculate.", hint="For example =D2+E2 or =SUM(D2:D48).")
    if len(text) > MAX_FORMULA_CHARS:
        raise EditError(f"The formula is {len(text):,} characters long; the limit is {MAX_FORMULA_CHARS:,}.")
    body = _STRING.sub('""', text[1:])
    if '"' in body.replace('""', ""):
        raise EditError(f"The formula {_clip(text)} has a quotation mark that is never closed.")
    known = {name.casefold() for name in sheet_names}

    def sheet(match: "re.Match[str]") -> str:
        name = match.group(1).replace("''", "'")
        if name.casefold() not in known:
            raise EditError(
                f"The formula {_clip(text)} refers to “{_clip(name, 40)}”, which is not a sheet of this workbook.",
                hint="A formula may use cells of this workbook only. Sheets: " + _listed(sheet_names) + ".",
            )
        return "A1:"

    body = _PLAIN_SHEET.sub(sheet, _QUOTED_SHEET.sub(sheet, body))
    body = body.replace('""', "0")
    if not _FORMULA_CHARS.fullmatch(body):
        bad = next(ch for ch in body if not _FORMULA_CHARS.fullmatch(ch))
        hint = {
            ";": "Separate a function's arguments with commas.",
            "{": "Braces name a column by its header, e.g. {Personnel}; array constants are not supported.",
            "}": "Braces name a column by its header, e.g. {Personnel}; array constants are not supported.",
            "!": "A formula may use cells of this workbook only. Sheets: " + _listed(sheet_names) + ".",
            "[": "A formula may use cells of this workbook only, by address (D2) or by header in braces.",
            "]": "A formula may use cells of this workbook only, by address (D2) or by header in braces.",
        }.get(bad, "Use cell addresses, numbers, text in double quotes, + - * / ^ & and comparison operators.")
        raise EditError(f"The formula {_clip(text)} contains “{bad}”, which is not allowed here.", hint=hint)
    for match in _FUNCTION.finditer(body):
        name = match.group(1).upper().removeprefix(_XLFN.upper())
        if name not in ALLOWED_FUNCTIONS:
            raise EditError(
                f"The formula {_clip(text)} uses {_clip(name, 40)}, which is not one of the functions allowed here.",
                hint="Allowed: " + ", ".join(sorted(ALLOWED_FUNCTIONS)) + ".",
            )
    depth = 0
    for ch in body:
        depth += ch == "("
        depth -= ch == ")"
        if depth < 0:
            break
    if depth != 0:
        raise EditError(f"The brackets in the formula {_clip(text)} do not match.")
    return "=" + _stored(text[1:])


def _stored(body: str) -> str:
    """The formula body with newer functions prefixed, outside text in quotes."""
    def prefix(match: "re.Match[str]") -> str:
        name = match.group(1)
        bare = name.upper().removeprefix(_XLFN.upper())
        return f"{_XLFN}{bare}(" if bare in _NEWER_FUNCTIONS else match.group(0)

    parts = re.split(r'("(?:[^"]|"")*")', body)
    return "".join(part if index % 2 else _FUNCTION.sub(prefix, part) for index, part in enumerate(parts))


# ---------------------------------------------------------------------------
# Reading the sheet
# ---------------------------------------------------------------------------


def _clip(value: Any, size: int = 80) -> str:
    text = str(value)
    return text if len(text) <= size else text[: size - 1] + "…"


def _listed(names: list[str], most: int = 12) -> str:
    shown = ", ".join(f"“{_clip(name, 40)}”" for name in names[:most])
    return shown + (f" and {len(names) - most} more" if len(names) > most else "")


def _norm(text: Any) -> str:
    return " ".join(str(text).split()).casefold()


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _shown(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    return _clip(value, 120)


def _kind(value: Any, formula: bool) -> str:
    if formula:
        return "formula"
    return "text" if isinstance(value, str) else "number" if isinstance(value, (int, float)) else "value"


def _letter(column: int) -> str:
    from openpyxl.utils import get_column_letter

    return str(get_column_letter(column))


@dataclass
class _View:
    """The table on a sheet as the edits address it."""

    header_row: int
    last_row: int
    last_column: int
    headers: dict[int, str]  # column number -> header text
    filled_rows: set[int]

    @property
    def data_rows(self) -> list[int]:
        return [row for row in range(self.header_row + 1, self.last_row + 1) if row in self.filled_rows]

    def described(self) -> str:
        return ", ".join(f"{_letter(c)} “{_clip(name, 40)}”" for c, name in sorted(self.headers.items())[:40])


def _cells(ws: Any) -> dict[tuple[int, int], Any]:
    # The cells that exist. Walking ws.iter_rows() would create a cell for
    # every position in the used rectangle, and those would then be saved.
    cells: dict[tuple[int, int], Any] = ws._cells
    return cells


def _view(ws: Any, header_row: int | None) -> _View:
    filled: dict[int, list[int]] = {}
    for (row, column), cell in _cells(ws).items():
        if not _blank(cell.value):
            filled.setdefault(row, []).append(column)
    if not filled:
        raise EditError(f"Sheet “{ws.title}” is empty.", hint="Pick a sheet that has a header row.")
    last_row = max(filled)
    last_column = max(max(columns) for columns in filled.values())
    if last_row > MAX_SHEET_ROWS or last_column > MAX_SHEET_COLUMNS or last_row * last_column > MAX_SHEET_CELLS:
        raise EditError(
            f"Sheet “{ws.title}” is too large to edit here: {last_row:,} rows by {last_column:,} columns. "
            f"The limit is {MAX_SHEET_ROWS:,} rows, {MAX_SHEET_COLUMNS:,} columns and {MAX_SHEET_CELLS:,} cells.",
            hint="Tell the user this sheet is too large for chat to edit; do not offer code as if it had been applied.",
        )
    if header_row is None:
        scanned = [row for row in sorted(filled) if row <= HEADER_SCAN_ROWS]

        def texts(row: int) -> bool:
            return all(isinstance(_cells(ws)[(row, column)].value, str) for column in filled[row])

        header_row = next((row for row in scanned if len(filled[row]) >= 2 and texts(row)), None) or next(
            (row for row in scanned if len(filled[row]) >= 2), None) or min(filled)
    elif header_row < 1 or header_row not in filled:
        raise EditError(
            f"Row {header_row} of sheet “{ws.title}” is empty, so it cannot be the header row.",
            hint="Give the number of the row that holds the column names, as Excel numbers rows.",
        )
    headers = {column: " ".join(str(_cells(ws)[(header_row, column)].value).split()) for column in filled[header_row]}
    return _View(header_row, last_row, last_column, headers, set(filled))


def _column(view: _View, name: str | None, what: str = "column") -> int:
    wanted = (name or "").strip()
    if not wanted:
        raise EditError(f"This operation needs a {what}.", hint="Columns: " + view.described() + ".")
    matches = [column for column, header in view.headers.items() if _norm(header) == _norm(wanted)]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise EditError(
            f"{len(matches)} columns are headed “{_clip(wanted, 40)}”.",
            hint="Say which by its letter: " + " or ".join(_letter(column) for column in sorted(matches)) + ".",
        )
    if _LETTERS.fullmatch(wanted):
        from openpyxl.utils import column_index_from_string

        index = int(column_index_from_string(wanted.upper()))
        if index <= view.last_column:
            return index
    raise EditError(f"There is no column “{_clip(wanted, 40)}” in row {view.header_row}.",
                    hint="Columns: " + view.described() + ". If the header is on another row, pass header_row.")


def _rows_said(rows: list[int]) -> str:
    if not rows:
        return "no rows"
    if rows == list(range(rows[0], rows[-1] + 1)):
        return f"row {rows[0]}" if len(rows) == 1 else f"rows {rows[0]}–{rows[-1]}"
    return f"{len(rows):,} rows from {rows[0]} to {rows[-1]} (blank rows skipped)"


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


class _Editor:
    def __init__(self, wb: Any, ws: Any, header_row: int | None) -> None:
        self.wb = wb
        self.ws = ws
        self.forced_header = header_row
        self.view = _view(ws, header_row)
        self.sheet_names = [str(name) for name in wb.sheetnames]
        self.changes: dict[str, CellChange] = {}
        self.summaries: list[str] = []
        self.notes: list[str] = []

    def refresh(self) -> None:
        self.view = _view(self.ws, self.forced_header or self.view.header_row)

    def _cell(self, row: int, column: int) -> Any:
        from openpyxl.cell.cell import MergedCell

        cell = self.ws.cell(row=row, column=column)
        if isinstance(cell, MergedCell):
            raise EditError(
                f"Cell {_letter(column)}{row} is part of a merged range, so it cannot be written.",
                hint="Tell the user which cell is merged; they can unmerge it in Excel, or choose another cell.",
            )
        return cell

    def _table_column(self, row: int, column: int) -> Any:
        """The Excel table column whose header cell this is, if any.

        A table (Insert > Table) stores its column names a second time, and
        Excel reports the file as damaged when a header cell disagrees.
        """
        from openpyxl.worksheet.cell_range import CellRange

        for table in getattr(self.ws, "tables", {}).values():
            if not table.ref or table.headerRowCount == 0:
                continue
            area = CellRange(table.ref)
            index = column - area.min_col
            if row == area.min_row and 0 <= index < len(table.tableColumns) and column <= area.max_col:
                return table.tableColumns[index]
        return None

    def _record(self, cell: Any, before: str, after: str, kind: str) -> None:
        address = str(cell.coordinate)
        earlier = self.changes.get(address)
        if earlier is not None:
            before = earlier.before
        elif len(self.changes) >= MAX_CELLS_CHANGED:
            raise EditError(
                f"These operations change more than {MAX_CELLS_CHANGED:,} cells, the limit for one edit.",
                hint="Split the work into smaller edits, or tell the user the sheet is too large for chat to edit.",
            )
        self.changes[address] = CellChange(address, before, after, kind)

    def write(self, row: int, column: int, value: Optional[Scalar]) -> None:
        cell = self._cell(row, column)
        old, was_formula = cell.value, cell.data_type == "f"
        table_column = self._table_column(row, column)
        if table_column is not None:
            if not isinstance(value, str) or _blank(value):
                raise EditError(f"Cell {cell.coordinate} is the header of a table column; it needs a name in text.")
            table_column.name = _CONTROL.sub("", value)
        if isinstance(value, str):
            if len(value) > MAX_TEXT_CHARS:
                raise EditError(f"A cell's text is limited to {MAX_TEXT_CHARS:,} characters.")
            value = _CONTROL.sub("", value)
        if isinstance(value, float) and not math.isfinite(value):
            raise EditError("A cell's number must be finite.")
        if _blank(value):
            if _blank(old):
                return
            cell.value = None
        else:
            cell.value = value
            if isinstance(value, str) and value.startswith("="):
                # Text the user asked to see, not a calculation: stored as a
                # string so Excel shows it and never evaluates it.
                cell.data_type = "s"
                note = "Text starting with = was written as text, not as a formula. Use formula to calculate."
                if note not in self.notes:
                    self.notes.append(note)
        new = cell.value
        if type(old) is type(new) and old == new and not was_formula:
            return
        before, after = _shown(old), _shown(new)
        if before == after:  # "5" as text becoming the number 5
            before, after = f"{before} ({_kind(old, was_formula)})", f"{after} ({_kind(new, False)})"
        self._record(cell, before, after, "value")

    def write_formula(self, row: int, column: int, formula: str) -> None:
        cell = self._cell(row, column)
        if self._table_column(row, column) is not None:
            raise EditError(f"Cell {cell.coordinate} is the header of a table column, so it cannot hold a formula.")
        before, was_formula = _shown(cell.value), cell.data_type == "f"
        cell.value = formula
        if before != formula or not was_formula:
            self._record(cell, before, formula, "formula")

    def formula_for(self, template: str, row: int) -> str:
        """*template* with each {Header} replaced by that column's cell in *row*."""
        def cell(match: "re.Match[str]") -> str:
            return f"{_letter(_column(self.view, match.group(1)))}{row}"

        return _PLACEHOLDER.sub(cell, template.strip())

    def fill(self, column: int, rows: list[int], *, formula: str | None, value: Optional[Scalar]) -> str:
        """Write *formula* or *value* down *column*; returns how to say it."""
        if formula is not None and not _blank(value):
            raise EditError("Give a formula or a value, not both.")
        if formula is not None:
            if not rows:
                raise EditError("There are no rows under the header to fill.")
            first = check_formula(self.formula_for(formula, rows[0]), self.sheet_names)
            self.write_formula(rows[0], column, first)
            for row in rows[1:]:
                self.write_formula(row, column, "=" + _stored(self.formula_for(formula, row)[1:]))
            return f"the formula {_clip(first, 120)} (adjusted for each row)"
        if _blank(value):
            return "no values"
        for row in rows:
            self.write(row, column, value)
        return f"the value {_shown(value)!r}"

    def number_format(self, column: int, rows: list[int], kind: str, decimals: int | None) -> str:
        code, said = _number_format(kind, decimals)
        for row in rows:
            cell = self._cell(row, column)
            if cell.number_format != code:
                before = str(cell.number_format)
                cell.number_format = code
                if str(cell.coordinate) not in self.changes:
                    self._record(cell, before, code, "format")
        return said


def _number_format(kind: str, decimals: int | None) -> tuple[str, str]:
    if decimals is not None and not 0 <= decimals <= 6:
        raise EditError("decimals must be between 0 and 6.")
    def places(default: int) -> str:
        count = default if decimals is None else decimals
        return "." + "0" * count if count else ""

    if kind == "currency":
        return f'"$"#,##0{places(2)}', "currency"
    if kind == "percent":
        return f"0{places(0)}%", "a percentage"
    if kind == "number":
        return f"#,##0{places(2)}", "a number"
    if kind == "integer":
        return "#,##0", "a whole number"
    if kind == "date":
        return "yyyy-mm-dd", "a date"
    if kind == "text":
        return "@", "text"
    raise EditError(f"Unknown format “{_clip(kind, 20)}”.", hint="Use currency, percent, number, integer, date or text.")


def _header_text(text: str | None, what: str) -> str:
    header = " ".join((text or "").split())
    if not header:
        raise EditError(f"{what} needs a header.")
    if len(header) > MAX_HEADER_CHARS:
        raise EditError(f"A header is limited to {MAX_HEADER_CHARS} characters.")
    return header


def _add_column(editor: _Editor, op: SheetEdit) -> None:
    view, ws = editor.view, editor.ws
    header = _header_text(op.header, "add_column")
    if any(_norm(existing) == _norm(header) for existing in view.headers.values()):
        raise EditError(f"There is already a column headed “{_clip(header, 40)}”.",
                        hint="Use fill_column to change it, or give the new column another header.")
    column = view.last_column + 1
    if column > MAX_SHEET_COLUMNS:
        raise EditError(f"The sheet already has {view.last_column} columns; the limit is {MAX_SHEET_COLUMNS}.")
    rows = view.data_rows
    editor.write(view.header_row, column, header)
    beside = _cells(ws).get((view.header_row, column - 1))
    if beside is not None and beside.has_style:
        ws.cell(row=view.header_row, column=column)._style = copy(beside._style)
    said = editor.fill(column, rows, formula=op.formula, value=op.value)
    formatted = f", shown as {editor.number_format(column, rows, op.format, op.decimals)}" if op.format else ""
    editor.summaries.append(
        f"add column {_letter(column)} “{header}” with {said} in {_rows_said(rows)}{formatted}"
        if said != "no values" else f"add an empty column {_letter(column)} “{header}”{formatted}"
    )


def _fill_column(editor: _Editor, op: SheetEdit) -> None:
    view = editor.view
    column = _column(view, op.column)
    if op.formula is None and _blank(op.value):
        raise EditError("fill_column needs a formula or a value.")
    rows = view.data_rows
    if op.only_blank:
        rows = [row for row in rows if _blank(getattr(_cells(editor.ws).get((row, column)), "value", None))]
        if not rows:
            raise EditError(f"Column “{view.headers.get(column, _letter(column))}” has no empty cells to fill.")
    said = editor.fill(column, rows, formula=op.formula, value=op.value)
    formatted = f", shown as {editor.number_format(column, rows, op.format, op.decimals)}" if op.format else ""
    editor.summaries.append(
        f"fill column {_letter(column)} “{view.headers.get(column, '')}” with {said} in {_rows_said(rows)}"
        f"{' (empty cells only)' if op.only_blank else ', replacing what is there'}{formatted}"
    )


def _rename_column(editor: _Editor, op: SheetEdit) -> None:
    view = editor.view
    column = _column(view, op.column)
    header = _header_text(op.header, "rename_column")
    if any(_norm(existing) == _norm(header) for other, existing in view.headers.items() if other != column):
        raise EditError(f"There is already a column headed “{_clip(header, 40)}”.")
    old = view.headers.get(column, "")
    editor.write(view.header_row, column, header)
    editor.summaries.append(f"rename column {_letter(column)} from “{old}” to “{header}”")


def _set_cells(editor: _Editor, op: SheetEdit) -> None:
    cells = op.cells or []
    if not cells:
        raise EditError("set_cells needs the cells to write.", hint='Pass cells, e.g. [{"cell": "H2", "value": 100}].')
    if len(cells) > MAX_CELLS_PER_SET:
        raise EditError(f"set_cells writes at most {MAX_CELLS_PER_SET} cells at a time; this has {len(cells):,}.",
                        hint="To write a whole column use add_column or fill_column.")
    from openpyxl.utils import column_index_from_string

    written: list[str] = []
    for item in cells:
        match = _CELL.match((item.cell or "").strip())
        if not match:
            raise EditError(f"“{_clip(item.cell, 20)}” is not a cell address.", hint="Use a letter and a row number, e.g. H2.")
        column, row = int(column_index_from_string(match.group(1).upper())), int(match.group(2))
        if row > MAX_SHEET_ROWS or column > MAX_SHEET_COLUMNS:
            raise EditError(f"Cell {match.group(1).upper()}{row} is outside the {MAX_SHEET_ROWS:,} rows and "
                            f"{MAX_SHEET_COLUMNS} columns chat can edit.")
        if item.formula is not None:
            if not _blank(item.value):
                raise EditError(f"Cell {match.group(1).upper()}{row} has both a formula and a value; give one.")
            editor.write_formula(row, column, check_formula(editor.formula_for(item.formula, row), editor.sheet_names))
        else:
            editor.write(row, column, item.value)
        written.append(f"{match.group(1).upper()}{row}")
    editor.summaries.append(
        f"write {len(written)} cell{'s' if len(written) != 1 else ''}: {', '.join(written[:8])}"
        f"{' and more' if len(written) > 8 else ''}"
    )


def _format_column(editor: _Editor, op: SheetEdit) -> None:
    view = editor.view
    column = _column(view, op.column)
    if not op.format:
        raise EditError("format_column needs a format.", hint="Use currency, percent, number, integer, date or text.")
    rows = view.data_rows
    said = editor.number_format(column, rows, op.format, op.decimals)
    editor.summaries.append(f"show column {_letter(column)} “{view.headers.get(column, '')}” as {said} in {_rows_said(rows)}")
    if op.format == "percent":
        note = "A percentage format shows 0.2 as 20%; a cell holding 20 will show 2000%."
        if note not in editor.notes:
            editor.notes.append(note)


def _as_number(text: str) -> tuple[Any, str | None] | None:
    """A text cell that is wholly a number ("$1,200.50", "12%", "(500)") as (number, format)."""
    from app.services.chat_tools import _xlsx_cell

    value, number_format, bold, italic = _xlsx_cell(text)
    if bold or italic or isinstance(value, (str, bool)) or not isinstance(value, (int, float)):
        return None
    return value, number_format


def _clean_column(editor: _Editor, op: SheetEdit) -> None:
    view = editor.view
    column = _column(view, op.column)
    steps = list(op.clean or [])
    if not steps:
        raise EditError("clean_column needs the fixes to apply.", hint="Use any of: " + ", ".join(CLEAN_STEPS) + ".")
    changed = 0
    for row in view.data_rows:
        cell = _cells(editor.ws).get((row, column))
        if cell is None or not isinstance(cell.value, str) or cell.data_type == "f":
            continue
        value: Any = cell.value
        number_format = None
        for step in steps:
            if not isinstance(value, str):
                break
            if step == "trim":
                value = value.strip()
            elif step == "collapse_spaces":
                value = " ".join(value.split())
            elif step == "upper":
                value = value.upper()
            elif step == "lower":
                value = value.lower()
            elif step == "title":
                value = value.title()
            elif step == "to_number":
                number = _as_number(value)
                if number is not None:
                    value, number_format = number
        if value == cell.value:
            continue
        editor.write(row, column, value)
        if number_format:
            editor._cell(row, column).number_format = number_format
        changed += 1
    if not changed:
        raise EditError(f"Nothing in column “{view.headers.get(column, _letter(column))}” needed cleaning that way.")
    editor.summaries.append(
        f"clean column {_letter(column)} “{view.headers.get(column, '')}” ({', '.join(steps).replace('_', ' ')}): "
        f"{changed:,} cell{'s' if changed != 1 else ''} changed"
    )


def _add_total_row(editor: _Editor, op: SheetEdit) -> None:
    view, ws = editor.view, editor.ws
    names = list(op.columns or ([op.column] if op.column else []))
    if not names:
        raise EditError("add_total_row needs the columns to total.", hint="Columns: " + view.described() + ".")
    if len(names) > MAX_TOTAL_COLUMNS:
        raise EditError(f"add_total_row totals at most {MAX_TOTAL_COLUMNS} columns at a time.")
    columns = list(dict.fromkeys(_column(view, name) for name in names))
    rows = view.data_rows
    if not rows:
        raise EditError("There are no rows under the header to total.")
    function = TOTAL_FUNCTIONS[op.function or "sum"]
    row = view.last_row + 1
    if row > MAX_SHEET_ROWS:
        raise EditError(f"The sheet already has {view.last_row:,} rows; the limit is {MAX_SHEET_ROWS:,}.")
    first, last = view.header_row + 1, view.last_row
    for column in columns:
        letter = _letter(column)
        editor.write_formula(row, column, f"={function}({letter}{first}:{letter}{last})")
        above = _cells(ws).get((last, column))
        if op.format:
            editor.number_format(column, [row], op.format, op.decimals)
        elif above is not None and function != "COUNT":
            ws.cell(row=row, column=column).number_format = above.number_format
    label = " ".join((op.label if op.label is not None else "Total").split())[:MAX_HEADER_CHARS]
    label_column = next((column for column in sorted(view.headers) if column not in columns), None)
    if label and label_column is not None:
        editor.write(row, label_column, label)
    editor.summaries.append(
        f"add a row {row} “{label or function.title()}” with ={function}() of rows {first}–{last} for "
        + ", ".join(f"{_letter(column)} “{view.headers.get(column, '')}”" for column in columns[:8])
        + (" and more" if len(columns) > 8 else "")
    )
    editor.notes.append(
        f"The {function.lower()} in row {row} covers every row from {first} to {last}. If one of those rows is "
        "already a total or subtotal, it is counted too."
    )


_APPLY = {
    "add_column": _add_column,
    "fill_column": _fill_column,
    "rename_column": _rename_column,
    "set_cells": _set_cells,
    "format_column": _format_column,
    "clean_column": _clean_column,
    "add_total_row": _add_total_row,
}


# ---------------------------------------------------------------------------
# The workbook
# ---------------------------------------------------------------------------


def _package_warnings(data: bytes) -> list[str]:
    """What the workbook holds that may not survive being saved again."""
    if len(data) > MAX_FILE_BYTES:
        raise EditError(
            f"This workbook is {len(data) / (1024 * 1024):.1f} MB; chat edits workbooks up to "
            f"{MAX_FILE_BYTES // (1024 * 1024)} MB.",
            hint="Tell the user the file is too large for chat to edit.",
        )
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            names = package.namelist()
            unpacked = sum(info.file_size for info in package.infolist())
            if unpacked > MAX_UNPACKED_BYTES:
                raise EditError("This workbook is too large to edit here once unpacked.",
                                hint="Tell the user the file is too large for chat to edit.")
            # openpyxl drops a sheet's extension list when it saves.
            extended = any(b"<extLst" in package.read(name) for name in names
                           if name.startswith("xl/worksheets/") and name.endswith(".xml"))
    except (zipfile.BadZipFile, OSError) as exc:
        raise EditError("This file is not a readable .xlsx workbook.",
                        hint="Tell the user to open it in Excel and save it as an Excel Workbook (.xlsx).") from exc
    if any(name.lower().endswith("vbaproject.bin") for name in names):
        raise EditError("This workbook contains macros, which an edit here would remove.",
                        hint="Tell the user chat does not edit workbooks with macros.")
    warnings = []
    if extended:
        warnings.append("This workbook uses newer Excel formatting (such as sparklines or some drop-down lists and "
                        "colour rules) that may be missing in the edited copy. The original file is kept.")
    if any(name.startswith(("xl/charts/", "xl/drawings/", "xl/media/")) for name in names):
        warnings.append("This workbook has charts, images or shapes. They may not look the same, or may be missing, "
                        "in the edited copy. The original file is kept.")
    if any(name.startswith(("xl/slicers/", "xl/slicerCaches/", "xl/timelines/", "xl/pivotTables/")) for name in names):
        warnings.append("This workbook has pivot tables or slicers. They may need refreshing, or may be missing, "
                        "in the edited copy. The original file is kept.")
    return warnings


def _pick_sheet(wb: Any, sheet: str | None) -> Any:
    sheets = list(wb.worksheets)
    names = [str(ws.title) for ws in sheets]
    if not sheets:
        raise EditError("This workbook has no worksheets to edit.")
    wanted = (sheet or "").strip()
    if wanted:
        found = [ws for ws in sheets if _norm(ws.title) == _norm(wanted)]
        if len(found) != 1:
            raise EditError(f"There is no sheet “{_clip(wanted, 40)}” in this workbook.", hint="Sheets: " + _listed(names) + ".")
        return found[0]
    visible = [ws for ws in sheets if ws.sheet_state == "visible"]
    if len(visible) != 1:
        raise EditError("Say which sheet to edit.", hint="Pass sheet: " + _listed(names) + ".")
    return visible[0]


def apply_edits(data: bytes, operations: list[SheetEdit], *, sheet: str | None = None,
                header_row: int | None = None) -> EditResult:
    """*operations* applied, in order, to one sheet of a copy of the workbook *data*.

    Raises ``EditError`` when any operation cannot be made; nothing is then
    returned, so a workbook is never saved with half of what was asked.
    """
    import openpyxl

    if not operations:
        raise EditError("There are no operations to apply.", hint="Use any of: " + ", ".join(OPERATIONS) + ".")
    if len(operations) > MAX_OPERATIONS:
        raise EditError(f"One edit takes at most {MAX_OPERATIONS} operations; this has {len(operations)}.",
                        hint="Make the first ones now and the rest in a second edit of the new version.")
    warnings = _package_warnings(data)
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data))
    except Exception as exc:
        raise EditError("This workbook could not be opened for editing.",
                        hint="Tell the user to open it in Excel and save it as an Excel Workbook (.xlsx).") from exc
    ws = _pick_sheet(wb, sheet)
    if ws.protection.sheet:
        raise EditError(f"Sheet “{ws.title}” is protected, so it is not edited.",
                        hint="Tell the user the sheet is protected; they can unprotect it in Excel and try again.")
    editor = _Editor(wb, ws, header_row)
    for number, op in enumerate(operations, start=1):
        try:
            _APPLY[op.op](editor, op)
        except EditError as exc:
            if len(operations) > 1:
                raise EditError(f"Operation {number} ({op.op}): {exc}", hint=exc.hint) from exc
            raise
        editor.refresh()
    if not editor.changes:
        raise EditError("These operations change nothing: the sheet already reads that way.")
    out = io.BytesIO()
    wb.save(out)
    payload = out.getvalue()
    if len(payload) > MAX_FILE_BYTES * 2:
        raise EditError("The edited workbook is too large to save.")
    return EditResult(
        data=payload, sheet=str(ws.title), header_row=editor.view.header_row,
        summaries=[f"Sheet “{ws.title}”: {summary}" for summary in editor.summaries],
        cells=list(editor.changes.values()), notes=editor.notes, warnings=warnings,
    )
