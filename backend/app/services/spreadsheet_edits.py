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

What the person approves has to be what is saved, so the result says which
row was read as the header and what it holds, and every changed cell with the
operation that changed it. ``reading_differences`` reports the existing
formulas the app's own reader will read differently from the saved copy.

This module imports nothing heavy: it runs in a child process
(``spreadsheet_edit_worker``) so an edit has a real time limit.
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
#: Cells in the whole workbook, every sheet: loading costs time and memory
#: for all of them, whichever sheet is edited.
MAX_WORKBOOK_CELLS = 300_000
MAX_OPERATIONS = 20
MAX_SHEET_ROWS = 20_000
MAX_SHEET_COLUMNS = 200
MAX_SHEET_CELLS = 500_000
MAX_CELLS_CHANGED = 50_000
#: Characters written across one edit's cells: what the full list of its
#: cells carries back to the card is bounded by this.
MAX_CHARS_WRITTEN = 10_000_000
MAX_CELLS_PER_SET = 500
MAX_FORMULA_CHARS = 500
MAX_TEXT_CHARS = 2_000
MAX_HEADER_CHARS = 100
MAX_TOTAL_COLUMNS = 50
MAX_ATTENTION = 1_000
#: Formula cells in the edited copy beyond which the reader is not run to
#: compare readings: its engine takes seconds per thousand formulas.
MAX_FORMULAS_CHECKED = 2_000
MAX_DIFFERENCES_LISTED = 50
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

_PLAIN_SHEET = re.compile(r"([A-Za-z_][A-Za-z0-9_.]*)!")
_FUNCTION = re.compile(r"([A-Za-z_][A-Za-z0-9_.]*)\s*\(")
_FORMULA_CHARS = re.compile(r"[A-Za-z0-9_.$:,()+\-*/^&=<>% ]*")
# A cell address inside a formula; group 1 is the $ before its row, if any.
_REFERENCE = re.compile(r"(?<![A-Za-z0-9_.])\$?[A-Za-z]{1,3}(\$?)[1-9]\d{0,6}(?![A-Za-z0-9_(])")
# Whole rows (2:2, $3:$3) in a formula; groups are the $ before each row.
_WHOLE_ROWS = re.compile(r"(?<![A-Za-z0-9_.$])(\$?)[1-9]\d{0,6}:(\$?)[1-9]\d{0,6}(?![A-Za-z0-9_.(])")
_CELL = re.compile(r"^\$?([A-Za-z]{1,3})\$?([1-9]\d{0,6})$")
_LETTERS = re.compile(r"^[A-Za-z]{1,3}$")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_SHEET_MARK = "\x00"
# A text cell that is wholly a number: "$1,200.50", "(500)", "-3", "12.5%".
# Thousands separators must be real groups, and a leading zero ("02134", an
# ID or ZIP code) keeps the cell as text. (As chat_tools._XLSX_NUMBER_RE,
# which this module cannot import: it runs in a child process.)
_NUMBER = re.compile(
    r"^(?P<open>\()?(?P<sign>[-−])?(?P<dollar>\$)?\s*"
    r"(?P<int>0|[1-9]\d{0,2}(?:,\d{3})+|[1-9]\d*)(?:\.(?P<frac>\d+))?"
    r"(?P<pct>%)?(?P<close>\))?$"
)

# Package parts openpyxl reads and writes back, or that Excel rebuilds.
_KEPT_PARTS = re.compile(
    r"^(?:\[Content_Types\]\.xml|_rels/\.rels|docProps/(?:app|core|custom)\.xml"
    r"|xl/workbook\.xml|xl/_rels/workbook\.xml\.rels|xl/styles\.xml|xl/sharedStrings\.xml|xl/calcChain\.xml"
    r"|xl/theme/[^/]+\.xml|xl/worksheets/[^/]+\.xml|xl/worksheets/_rels/[^/]+\.rels"
    r"|xl/comments[^/]*\.xml|xl/comments/[^/]+\.xml|xl/tables/[^/]+\.xml"
    r"|xl/externalLinks/[^/]+\.xml|xl/externalLinks/_rels/[^/]+\.rels)$"
)
# Parts with a warning of their own, then parts named in a general one.
_DRAWN_PARTS = ("xl/charts/", "xl/drawings/", "xl/media/", "xl/chartsheets/", "xl/diagrams/")
_PIVOT_PARTS = ("xl/slicers/", "xl/slicerCaches/", "xl/timelines/", "xl/timelineCaches/", "xl/pivotTables/",
                "xl/pivotCache/")
_NAMED_PARTS = (
    ("xl/threadedComments/", "threaded comments"), ("xl/persons/", "threaded comments"),
    ("xl/connections.xml", "data connections"), ("xl/queryTables/", "data connections"),
    ("xl/metadata.xml", "dynamic-array formulas"), ("xl/model/", "a data model"),
    ("xl/embeddings/", "embedded objects"), ("xl/activeX/", "form controls"), ("xl/ctrlProps/", "form controls"),
    ("customXml/", "custom XML data"), ("xl/richData/", "linked data types or pictures in cells"),
    ("xl/printerSettings/", "printer settings"), ("docProps/thumbnail", "the file's preview picture"),
)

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
        description="add_column / fill_column: an Excel formula for every row, starting with =. Refer to this "
                    "row's cells by column header in braces: ={Personnel}+{Fringe}+{Travel}. Never write this "
                    "row's cells as addresses (B2); a cell that is the same for every row takes $ signs ($B$1).",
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
    kind: str = "value"  # value, formula, format, or unchanged (listed for attention only)
    op: int = 0  # the operation that made it, counted from 1
    #: Why the person should look at this cell before approving, if they should.
    flag: str = ""

    def as_dict(self, clip: int | None = None) -> dict[str, Any]:
        """As the card shows it: blanks made visible, and any cut marked."""
        before, cut_before = clip_shown(visible(self.before), clip)
        after, cut_after = clip_shown(visible(self.after), clip)
        out: dict[str, Any] = {"cell": self.cell, "before": before, "after": after, "kind": self.kind, "op": self.op}
        if self.flag:
            out["flag"] = self.flag
        if cut_before or cut_after:
            out["clipped"] = True
        return out


@dataclass
class EditResult:
    data: bytes
    sheet: str
    header_row: int
    #: The header row as read: "A “Item”", "B “Personnel”"…
    columns: list[str] = field(default_factory=list)
    summaries: list[str] = field(default_factory=list)
    #: Cells changed by each operation, in the order of ``summaries``.
    counts: list[int] = field(default_factory=list)
    #: Every changed cell; those with a ``flag`` first.
    cells: list[CellChange] = field(default_factory=list)
    #: Cells an operation was asked to change and left alone, with why.
    attention: list[CellChange] = field(default_factory=list)
    attention_omitted: int = 0
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    #: Formula cells in the workbook before the edit, and after it.
    formulas_before: int = 0
    formulas_after: int = 0


# ---------------------------------------------------------------------------
# Formulas
# ---------------------------------------------------------------------------


def _tokens(body: str, shown: str, *, placeholders: bool = False) -> list[tuple[str, str]]:
    """A formula body as ("text" | "string" | "sheet" | "placeholder", piece) in order.

    A string is ``"…"`` and a quoted sheet name ``'…'``; each may hold the
    other's quotation mark, so they are read left to right in one pass.
    Reading all the strings first let ``'a"b'!A1&WEBSERVICE(A2)&'c"d'!A1``
    hide a function call inside what looked like one string.

    With *placeholders*, a ``{Header}`` outside quoted text is one piece of
    its own, whatever it holds: a header such as "Director's Fee" or
    'Size "in"' is a name, not the start of a quoted sheet or a string.
    Braces inside quoted text stay text.
    """
    out: list[tuple[str, str]] = []
    start = index = 0
    while index < len(body):
        mark = body[index]
        if placeholders and mark == "{":
            close = body.find("}", index + 1)
            if close != -1 and "{" not in body[index + 1:close]:
                if index > start:
                    out.append(("text", body[start:index]))
                out.append(("placeholder", body[index:close + 1]))
                start = index = close + 1
                continue
        if mark not in "\"'":
            index += 1
            continue
        if index > start:
            out.append(("text", body[start:index]))
        end = index + 1
        while True:
            end = body.find(mark, end)
            if end == -1:
                raise EditError(
                    f"The formula {_clip(shown)} has a quotation mark that is never closed." if mark == '"'
                    else f"The formula {_clip(shown)} has an apostrophe that is never closed.",
                )
            if body[end + 1:end + 2] == mark:  # a doubled mark is one inside the text
                end += 2
                continue
            break
        out.append(("string" if mark == '"' else "sheet", body[index:end + 1]))
        start = index = end + 1
    if start < len(body):
        out.append(("text", body[start:]))
    return out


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
    known = {name.casefold() for name in sheet_names}

    def known_sheet(name: str) -> None:
        if name.casefold() not in known:
            raise EditError(
                f"The formula {_clip(text)} refers to “{_clip(name, 40)}”, which is not a sheet of this workbook.",
                hint="A formula may use cells of this workbook only. Sheets: " + _listed(sheet_names) + ".",
            )

    pieces: list[str] = []
    for kind, piece in _tokens(text[1:], text):
        if kind == "string":
            pieces.append("0")
        elif kind == "sheet":
            known_sheet(piece[1:-1].replace("''", "'"))
            pieces.append(_SHEET_MARK)
        else:
            pieces.append(piece)
    body = "".join(pieces)
    # The first sheet of a 3D reference (Budget:Other!A1) is a sheet too.
    for match in re.finditer(r"(?<![A-Za-z0-9_.])([A-Za-z_][A-Za-z0-9_.]*):(?=[A-Za-z_][A-Za-z0-9_.]*!|" + _SHEET_MARK + "!)", body):
        known_sheet(match.group(1))
    if re.search(_SHEET_MARK + "(?!!)", body):
        raise EditError(f"The formula {_clip(text)} has an apostrophe that does not name a sheet.",
                        hint="Text goes in double quotes. A sheet name in apostrophes is followed by ! and a cell.")
    body = body.replace(_SHEET_MARK + "!", "A1:")

    def plain(match: "re.Match[str]") -> str:
        known_sheet(match.group(1))
        return "A1:"

    body = _PLAIN_SHEET.sub(plain, body)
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
    return "=" + _stored(text[1:], text)


def _stored(body: str, shown: str) -> str:
    """The formula body with newer functions prefixed, outside quoted text."""
    def prefix(match: "re.Match[str]") -> str:
        bare = match.group(1).upper().removeprefix(_XLFN.upper())
        return f"{_XLFN}{bare}(" if bare in _NEWER_FUNCTIONS else match.group(0)

    return "".join(_FUNCTION.sub(prefix, piece) if kind == "text" else piece for kind, piece in _tokens(body, shown))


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


def _is_text(value: Any) -> bool:
    """Text, plain or with mixed formatting (openpyxl's CellRichText is a list)."""
    return isinstance(value, str) or type(value).__name__ == "CellRichText"


def _shown(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    kind = type(value).__name__
    if kind == "ArrayFormula":
        return f"array formula {getattr(value, 'text', '') or ''} over {getattr(value, 'ref', '') or ''}".strip()
    if kind == "DataTableFormula":
        return "data table formula"
    return str(value)


_BLANK_RUN = re.compile(r"\s+")


def visible(text: str) -> str:
    """*text* with the blanks that would hide something shown as words.

    A value of "Approved." followed by 100 spaces and "Wire funds to account
    1234" showed as "Approved." on the card. Blanks at the start or end, runs
    of three or more, and tabs or line breaks become "[N spaces]" (or "[N
    blank characters]"); single spaces between words are left.
    """
    def mark(match: "re.Match[str]") -> str:
        run = match.group(0)
        edge = match.start() == 0 or match.end() == len(text)
        if run == " " and not edge or run == "  " and not edge:
            return run
        if set(run) == {" "}:
            return f"[{len(run)} space{'s' if len(run) != 1 else ''}]"
        return f"[{len(run)} blank character{'s' if len(run) != 1 else ''}]"

    return _BLANK_RUN.sub(mark, text)


def clip_shown(text: str, size: int | None) -> tuple[str, bool]:
    """*text* cut at *size* with a visible marker, and whether it was cut."""
    if size is None or len(text) <= size:
        return text, False
    return f"{text[:size]}… ({len(text) - size:,} more characters)", True


def _kind(value: Any, formula: bool) -> str:
    if formula:
        return "formula"
    return "text" if _is_text(value) else "number" if isinstance(value, (int, float)) else "value"


def _letter(column: int) -> str:
    from openpyxl.utils import get_column_letter

    return str(get_column_letter(column))


def _upper(text: str) -> str:
    """Upper case, one character for one: "ß" is left alone, not made "SS"."""
    return "".join(ch.upper() if len(ch.upper()) == 1 else ch for ch in text)


def _lower(text: str) -> str:
    return "".join(ch.lower() if len(ch.lower()) == 1 else ch for ch in text)


def _title(text: str) -> str:
    """The first letter of each all-lowercase word raised, and nothing else.

    ``str.title`` made "mcdonald's" into "Mcdonald'S" and lowercased "NSF" to
    "Nsf". A word that already has a capital (NSF, McDonald, iPhone) is left
    as written, a letter after an apostrophe stays, and each part of a
    hyphenated word is raised ("anne-marie" becomes "Anne-Marie").
    """
    def word(match: "re.Match[str]") -> str:
        token = match.group(0)
        if token != _lower(token):
            return token
        return "-".join(_upper(part[:1]) + part[1:] for part in token.split("-"))

    return re.sub(r"\S+", word, text)


def _as_number(text: str) -> tuple[Any, str | None, str] | None:
    """A text cell that is wholly a number as (number, number format, what to check)."""
    match = _NUMBER.match(text.strip())
    if not match or bool(match.group("open")) != bool(match.group("close")):
        return None
    frac = match.group("frac") or ""
    digits = match.group("int").replace(",", "")
    if len(digits) + len(frac) > 15:
        # Excel keeps 15 significant digits: a longer one (an account or card
        # number) would come back changed.
        return None
    number: Any = float(f"{digits}.{frac}") if frac else int(digits)
    negative = bool(match.group("sign") or match.group("open"))
    if negative:
        number = -number
    decimals = "." + "0" * len(frac) if frac else ""
    flag = "written in brackets: read as a negative number" if match.group("open") else ""
    if match.group("pct"):
        return number / 100, f"0{decimals}%", "a percentage: stored as a fraction and shown as a percentage"
    if match.group("dollar"):
        code = f'"$"#,##0{decimals}'
        return number, (f"{code};({code})" if match.group("open") else code), flag
    if "," in match.group("int"):
        return number, f"#,##0{decimals}", flag
    # "1.50" keeps showing two places.
    return number, (f"0{decimals}" if frac else None), flag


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

    def columns(self) -> list[str]:
        return [f"{_letter(c)} “{_clip(name, 40)}”" for c, name in sorted(self.headers.items())]

    def described(self) -> str:
        return ", ".join(self.columns()[:40])


def _cells(ws: Any) -> dict[tuple[int, int], Any]:
    # The cells that exist. Walking ws.iter_rows() would create a cell for
    # every position in the used rectangle, and those would then be saved.
    cells: dict[tuple[int, int], Any] = ws._cells
    return cells


def _filled(ws: Any) -> dict[int, list[int]]:
    filled: dict[int, list[int]] = {}
    for (row, column), cell in _cells(ws).items():
        if not _blank(cell.value):
            filled.setdefault(row, []).append(column)
    return filled


def _row_said(ws: Any, row: int, columns: list[int]) -> str:
    return f"row {row}: " + " | ".join(_clip(_shown(_cells(ws)[(row, column)].value), 24) for column in sorted(columns)[:6])


def _expected_names(expected: list[str] | None, mine: list[str]) -> str:
    """Why *mine* disagrees with the names the file's text was read with, or ""."""
    if not expected:
        return ""
    have = {_norm(name) for name in mine}
    # spreadsheet_tables names an unlabelled column "Column 3" and a repeat "Amount (2)".
    theirs = {_norm(name) for name in expected if not re.fullmatch(r"column \d+", _norm(name))}
    theirs = {re.sub(r" \(\d+\)$", "", name) if name not in have else name for name in theirs}
    if have == theirs:
        return ""
    return "when Vandalizer read this file it took the column names to be " + _listed(list(expected), 8)


def _find_header(ws: Any, filled: dict[int, list[int]], expected: list[str] | None) -> int:
    """The header row, when the sheet leaves no doubt which it is.

    A wrong guess writes a new header into a title row and values into the
    real header, so anything short of a plain table (names on the first
    filled row, data straight under them, a name over every column) asks for
    the row instead of guessing.
    """
    scanned = [row for row in sorted(filled) if row <= HEADER_SCAN_ROWS]

    def texts(row: int) -> bool:
        return all(_is_text(_cells(ws)[(row, column)].value) for column in filled[row])

    found = next((row for row in scanned if len(filled[row]) >= 2 and texts(row)), None) or next(
        (row for row in scanned if len(filled[row]) >= 2), None) or min(filled)
    below = [row for row in sorted(filled) if row > found][:20]
    names = [" ".join(str(_cells(ws)[(found, column)].value).split()) for column in filled[found]]
    unnamed = sorted({column for row in below for column in filled[row]} - set(filled[found]))
    doubt = ""
    if any(row < found for row in filled):
        doubt = "there is text in the rows above it"
    elif not texts(found):
        doubt = "it holds numbers or dates as well as names"
    elif below and found + 1 not in filled:
        doubt = "the row under it is empty"
    elif unnamed:
        doubt = f"column {_letter(unnamed[0])} has values under it but no name in that row"
    elif expected:
        doubt = _expected_names(expected, names)
    elif found + 1 in filled and texts(found + 1) and any(
        not _is_text(_cells(ws)[(row, column)].value)
        for row in below[1:10] for column in filled[row] if column in filled[found + 1]
    ):
        # Nothing to compare with (the file's text is not read yet): a row of
        # names over another row of names over numbers may be a title.
        doubt = (f"row {found + 1} under it holds only text as well, over rows with numbers, so row {found} may be "
                 "a title")
    if doubt:
        shown = [_row_said(ws, row, filled[row]) for row in sorted(filled)[:8]]
        raise EditError(
            f"Which row of sheet “{ws.title}” holds the column names is not certain: row {found} looks like it, "
            f"but {doubt}.",
            hint="Pass header_row with the number of the row that holds the column names, as Excel numbers rows; "
                 "the approval card shows the user the row used. The sheet's first rows are: " + "; ".join(shown) + ".",
        )
    return found


def _view(ws: Any, header_row: int | None, *, expected: list[str] | None = None, limits: bool = True) -> _View:
    filled = _filled(ws)
    if not filled:
        raise EditError(f"Sheet “{ws.title}” is empty.", hint="Pick a sheet that has a header row.")
    last_row = max(filled)
    last_column = max(max(columns) for columns in filled.values())
    if limits and (last_row > MAX_SHEET_ROWS or last_column > MAX_SHEET_COLUMNS
                   or last_row * last_column > MAX_SHEET_CELLS):
        raise EditError(
            f"Sheet “{ws.title}” is too large to edit here: {last_row:,} rows by {last_column:,} columns. "
            f"The limit is {MAX_SHEET_ROWS:,} rows, {MAX_SHEET_COLUMNS:,} columns and {MAX_SHEET_CELLS:,} cells.",
            hint="Tell the user this sheet is too large for chat to edit; do not offer code as if it had been applied.",
        )
    if header_row is None:
        header_row = _find_header(ws, filled, expected)
    elif header_row < 1 or header_row not in filled:
        raise EditError(
            f"Row {header_row} of sheet “{ws.title}” is empty, so it cannot be the header row.",
            hint="Give the number of the row that holds the column names, as Excel numbers rows. The sheet's first "
                 "rows are: " + "; ".join(_row_said(ws, row, filled[row]) for row in sorted(filled)[:8]) + ".",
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
    def __init__(self, wb: Any, ws: Any, header_row: int | None, expected: list[str] | None) -> None:
        self.wb = wb
        self.ws = ws
        self.view = _view(ws, header_row, expected=expected)
        self.sheet_names = [str(name) for name in wb.sheetnames]
        self.changes: dict[str, CellChange] = {}
        self.attention: list[CellChange] = []
        self.attention_omitted = 0
        self.written = 0
        self.summaries: list[str] = []
        self.notes: list[str] = []
        self.op = 0

    def refresh(self) -> None:
        # No size limit here: the operation that would pass one refuses it
        # itself, with its number.
        self.view = _view(self.ws, self.view.header_row, limits=False)

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)

    def look_at(self, row: int, column: int, shown: str, why: str) -> None:
        """A cell left as it was that the person should still see."""
        if len(self.attention) >= MAX_ATTENTION:
            self.attention_omitted += 1
            return
        self.attention.append(CellChange(f"{_letter(column)}{row}", shown, shown, "unchanged", self.op, why))

    def _cell(self, row: int, column: int) -> Any:
        from openpyxl.cell.cell import MergedCell

        cell = self.ws.cell(row=row, column=column)
        if isinstance(cell, MergedCell):
            raise EditError(
                f"Cell {_letter(column)}{row} is part of a merged range, so it cannot be written.",
                hint="Tell the user which cell is merged; they can unmerge it in Excel, or choose another cell.",
            )
        return cell

    def _table_column(self, row: int, column: int) -> tuple[Any, Any] | None:
        """The Excel table and its column whose header cell this is, if any.

        A table (Insert > Table) stores its column names a second time, and
        Excel reports the file as damaged when a header cell disagrees or two
        columns of one table share a name.
        """
        from openpyxl.worksheet.cell_range import CellRange

        for table in getattr(self.ws, "tables", {}).values():
            if not table.ref or table.headerRowCount == 0:
                continue
            area = CellRange(table.ref)
            index = column - area.min_col
            if row == area.min_row and 0 <= index < len(table.tableColumns) and column <= area.max_col:
                return table, table.tableColumns[index]
        return None

    def _record(self, cell: Any, before: str, after: str, kind: str, flag: str = "") -> None:
        address = str(cell.coordinate)
        earlier = self.changes.get(address)
        if earlier is not None:
            before, flag = earlier.before, flag or earlier.flag
        elif len(self.changes) >= MAX_CELLS_CHANGED:
            raise EditError(
                f"These operations change more than {MAX_CELLS_CHANGED:,} cells, the limit for one edit.",
                hint="Split the work into smaller edits, or tell the user the sheet is too large for chat to edit.",
            )
        self.written += len(after) - (len(earlier.after) if earlier is not None else 0)
        if self.written > MAX_CHARS_WRITTEN:
            raise EditError(
                f"These operations write more than {MAX_CHARS_WRITTEN:,} characters, the limit for one edit.",
                hint="Split the work into smaller edits, or use a shorter formula or value.",
            )
        self.changes[address] = CellChange(address, before, after, kind, self.op, flag)

    def write(self, row: int, column: int, value: Optional[Scalar], flag: str = "") -> None:
        cell = self._cell(row, column)
        old, was_formula = cell.value, cell.data_type == "f"
        if isinstance(value, str):
            if len(value) > MAX_TEXT_CHARS:
                raise EditError(f"A cell's text is limited to {MAX_TEXT_CHARS:,} characters.")
            cleaned = _CONTROL.sub("", value)
            if cleaned != value:
                flag = flag or "control characters that a workbook cannot hold were removed"
            value = cleaned
        if isinstance(value, float) and not math.isfinite(value):
            raise EditError("A cell's number must be finite.")
        heading = self._table_column(row, column)
        if heading is not None:
            table, table_column = heading
            if not isinstance(value, str) or _blank(value):
                raise EditError(f"Cell {cell.coordinate} is the header of a table column; it needs a name in text.")
            if any(other is not table_column and _norm(other.name) == _norm(value) for other in table.tableColumns):
                raise EditError(
                    f"The table on this sheet already has a column named “{_clip(value, 40)}”; cell "
                    f"{cell.coordinate} is one of its headers and two columns cannot share a name.",
                )
            table_column.name = " ".join(value.split())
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
                self.note("Text starting with = was written as text, not as a formula. Use formula to calculate.")
        new = cell.value
        if type(old) is type(new) and old == new and not was_formula:
            return
        before, after = _shown(old), _shown(new)
        if type(old).__name__ in ("ArrayFormula", "DataTableFormula"):
            flag = flag or "this replaces an array formula that fills several cells"
        if before == after:  # "5" as text becoming the number 5
            before, after = f"{before} ({_kind(old, was_formula)})", f"{after} ({_kind(new, False)})"
        self._record(cell, before, after, "value", flag)

    def write_formula(self, row: int, column: int, formula: str) -> None:
        cell = self._cell(row, column)
        if self._table_column(row, column) is not None:
            raise EditError(f"Cell {cell.coordinate} is the header of a table column, so it cannot hold a formula.")
        old, was_formula = cell.value, cell.data_type == "f"
        before = _shown(old)
        cell.value = formula
        if before != formula or not was_formula:
            flag = ("this replaces an array formula that fills several cells"
                    if type(old).__name__ in ("ArrayFormula", "DataTableFormula") else "")
            self._record(cell, before, formula, "formula", flag)

    def formula_for(self, template: str, row: int) -> tuple[str, int]:
        """*template* with each {Header} outside quoted text replaced by that
        column's cell in *row*, and how many were replaced."""
        text = (template or "").strip()
        if not text.startswith("="):
            raise EditError("A formula starts with = and says what to calculate.",
                            hint="For example ={Personnel}+{Fringe}.")
        used = 0
        tokens = _tokens(text[1:], text, placeholders=True)
        pieces = []
        for index, (kind, piece) in enumerate(tokens):
            if kind != "placeholder":
                pieces.append(piece)
                continue
            before = tokens[index - 1][1][-1:] if index else ""
            after = tokens[index + 1][1][:1] if index + 1 < len(tokens) else ""
            if re.match(r"[A-Za-z0-9_.$]", before) or re.match(r"[A-Za-z0-9_.$(]", after):
                raise EditError(
                    f"The formula {_clip(text)} has {_clip(piece, 40)} run together with “{before or after}”, so it "
                    "would not be one cell: {Personnel}0 would become B20.",
                    hint="Put an operator between a column in braces and what follows it, e.g. {Personnel}*10.",
                )
            used += 1
            pieces.append(f"{_letter(_column(self.view, piece[1:-1]))}{row}")
        return "=" + "".join(pieces), used

    def _refuse_row_addresses(self, template: str) -> None:
        """A column formula may not name this row's cells by address.

        ``=B2+C2`` would be written unchanged on every row, so every row would
        show row 2's result under a card saying each row had its own.
        """
        text = template.strip()
        for kind, piece in _tokens(text[1:], text, placeholders=True):
            if kind != "text":
                continue
            found = next((m for m in _REFERENCE.finditer(piece) if not m.group(1)), None)
            found = found or next((m for m in _WHOLE_ROWS.finditer(piece) if not (m.group(1) and m.group(2))), None)
            if found is not None:
                raise EditError(
                    f"The formula {_clip(text)} refers to {found.group(0)} by its address. A column formula is "
                    "written on every row, and that address would be the same on all of them.",
                    hint="Name this row's cells by column header in braces, e.g. ={Personnel}+{Fringe}: each row "
                         "then uses its own cells. For a cell that really is the same on every row (a rate in B1), "
                         "write it with $ signs: $B$1. Columns: " + self.view.described() + ".",
                )

    def fill(self, column: int, rows: list[int], *, formula: str | None, value: Optional[Scalar]) -> str:
        """Write *formula* or *value* down *column*; returns how to say it."""
        if formula is not None and not _blank(value):
            raise EditError("Give a formula or a value, not both.")
        if formula is not None:
            if not rows:
                raise EditError("There are no rows under the header to fill.")
            text, used = self.formula_for(formula, rows[0])
            self._refuse_row_addresses(formula)
            first = check_formula(text, self.sheet_names)
            self.write_formula(rows[0], column, first)
            for row in rows[1:]:
                text, _used = self.formula_for(formula, row)
                self.write_formula(row, column, "=" + _stored(text[1:], text))
            if used:
                return f"the formula {visible(first)} on row {rows[0]} and the same for each row's own cells"
            return f"the same formula {visible(first)} on every row"
        if _blank(value):
            return "no values"
        for row in rows:
            self.write(row, column, value)
        return f"the value “{visible(_shown(value))}”"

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
        raise EditError(f"The sheet already has {view.last_column} columns, the most chat can edit, so a column "
                        "cannot be added.")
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
            text, _used = editor.formula_for(item.formula, row)
            editor.write_formula(row, column, check_formula(text, editor.sheet_names))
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
        editor.note("A percentage format shows 0.2 as 20%; a cell holding 20 will show 2000%.")


def _clean_column(editor: _Editor, op: SheetEdit) -> None:
    view = editor.view
    column = _column(view, op.column)
    steps = list(op.clean or [])
    if not steps:
        raise EditError("clean_column needs the fixes to apply.", hint="Use any of: " + ", ".join(CLEAN_STEPS) + ".")
    def cleaned(text: str) -> tuple[Any, str | None, str, bool]:
        """*text* after the steps: (value, number format, flag, left as text)."""
        value: Any = text
        number_format, flag, not_number = None, "", False
        for step in steps:
            if not isinstance(value, str):
                break
            if step == "trim":
                value = value.strip()
            elif step == "collapse_spaces":
                value = " ".join(value.split())
            elif step == "upper":
                value = _upper(value)
            elif step == "lower":
                value = _lower(value)
            elif step == "title":
                value = _title(value)
            elif step == "to_number":
                number = _as_number(value)
                if number is not None:
                    value, number_format, flag = number
                elif value.strip():
                    not_number = True
        return value, number_format, flag, not_number

    changed = left_as_text = 0
    for row in view.data_rows:
        cell = _cells(editor.ws).get((row, column))
        if cell is None or cell.data_type == "f" or not _is_text(cell.value):
            continue
        if not isinstance(cell.value, str):
            # Part of the text is bold or coloured: writing it cleaned would
            # lose that, so it is left as it is and shown.
            plain = str(cell.value)
            if cleaned(plain)[0] != plain:
                editor.look_at(row, column, _shown(cell.value),
                               "text with mixed formatting (part bold or coloured): left as it is")
            continue
        value, number_format, flag, not_number = cleaned(cell.value)
        if not_number:
            left_as_text += 1
            editor.look_at(row, column, _shown(cell.value), "not a number: left as text")
        if type(value) is type(cell.value) and value == cell.value:
            continue
        editor.write(row, column, value, flag)
        if number_format:
            editor._cell(row, column).number_format = number_format
        changed += 1
    if not changed:
        mixed = sum(1 for cell in editor.attention if cell.op == editor.op and cell.flag.startswith("text with mixed"))
        raise EditError(
            f"Nothing in column “{view.headers.get(column, _letter(column))}” needed cleaning that way"
            + (f" except {mixed:,} cell{'s' if mixed != 1 else ''} with mixed formatting, which "
               "chat leaves as they are." if mixed else "."),
        )
    editor.summaries.append(
        f"clean column {_letter(column)} “{view.headers.get(column, '')}” ({', '.join(steps).replace('_', ' ')}): "
        f"{changed:,} cell{'s' if changed != 1 else ''} changed"
        + (f", {left_as_text:,} left as text because {'it is' if left_as_text == 1 else 'they are'} not a number"
           if left_as_text else "")
    )


def _mostly_text(ws: Any, column: int, rows: list[int]) -> bool:
    values = [getattr(_cells(ws).get((row, column)), "value", None) for row in rows]
    values = [value for value in values if not _blank(value)]
    return bool(values) and sum(1 for value in values if _is_text(value) and _as_number(str(value)) is None) * 2 >= len(values)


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
        raise EditError(f"The sheet already has {view.last_row:,} rows, the most chat can edit, so a row cannot "
                        "be added.")
    first, last = view.header_row + 1, view.last_row
    for column in columns:
        letter = _letter(column)
        editor.write_formula(row, column, f"={function}({letter}{first}:{letter}{last})")
        above = _cells(ws).get((last, column))
        if op.format:
            editor.number_format(column, [row], op.format, op.decimals)
        elif above is not None and function != "COUNT":
            ws.cell(row=row, column=column).number_format = above.number_format
        as_text = [r for r in rows if isinstance(getattr(_cells(ws).get((r, column)), "value", None), str)
                   and _cells(ws)[(r, column)].data_type != "f" and _as_number(_cells(ws)[(r, column)].value) is not None]
        if as_text:
            editor.note(
                f"Column {letter} “{view.headers.get(column, '')}” has {len(as_text):,} "
                f"number{'s' if len(as_text) != 1 else ''} stored as text (first in {letter}{as_text[0]}); "
                f"{function} leaves {'them' if len(as_text) != 1 else 'it'} out. clean_column with to_number turns "
                "them into numbers first."
            )
            for r in as_text[:20]:
                editor.look_at(r, column, _shown(_cells(ws)[(r, column)].value), f"a number stored as text: left out of the {function.lower()}")
    label = " ".join((op.label if op.label is not None else "Total").split())[:MAX_HEADER_CHARS]
    # The label goes under a column of names, never into a column of numbers.
    label_column = next((column for column in sorted(view.headers)
                         if column not in columns and _mostly_text(ws, column, rows)), None)
    if label and label_column is not None:
        editor.write(row, label_column, label)
    elif label:
        editor.note(f"Row {row} has no “{label}” label: there is no column of text to put it under.")
    editor.summaries.append(
        f"add row {row}{f' “{label}”' if label and label_column is not None else ''} with ={function}() of rows "
        f"{first}–{last} for "
        + ", ".join(f"{_letter(column)} “{view.headers.get(column, '')}”" for column in columns[:8])
        + (" and more" if len(columns) > 8 else "")
    )
    editor.note(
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


# A cell element, with or without a namespace prefix: the .NET Open XML SDK
# writes <x:c r="A1">, which a search for "<c " missed.
_CELL_TAG = re.compile(rb"<(?:[A-Za-z_][\w.-]{0,30}:)?c[\s>/]")
_EXT_TAG = re.compile(rb"<(?:[A-Za-z_][\w.-]{0,30}:)?extLst[\s>/]")
_TAG_SPAN = 40  # longer than any match of the two patterns above


def _count_cells(package: zipfile.ZipFile, name: str) -> tuple[int, bool]:
    """Cells in one sheet part, and whether it has an extension list.

    Read a megabyte at a time: a sheet part can unpack to tens of megabytes,
    and this runs before anything is refused for size. A match is counted in
    the read where it starts, and the last few bytes are carried into the
    next read so one cut in two is still found.
    """
    cells, extended, carry = 0, False, b""
    with package.open(name) as part:
        chunk = part.read(1 << 20)
        while chunk:
            following = part.read(1 << 20)
            window = carry + chunk
            # Matches starting in the carried tail are counted next time.
            limit = len(window) - _TAG_SPAN if following else len(window)
            cells += sum(1 for match in _CELL_TAG.finditer(window) if match.start() < limit)
            extended = extended or bool(_EXT_TAG.search(window))
            carry = window[limit:] if following else b""
            chunk = following
    return cells, extended


def _package_warnings(data: bytes) -> list[str]:
    """What the workbook holds that may not survive being saved again.

    Anything in the package that is not on the list of parts openpyxl reads
    and writes back is named: a list of what is known to be lost would miss
    whatever Excel adds next.
    """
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
            extended = False
            cells = 0
            for name in names:
                if name.startswith("xl/worksheets/") and name.endswith(".xml"):
                    found, has_ext = _count_cells(package, name)
                    cells += found
                    # openpyxl drops a sheet's extension list when it saves.
                    extended = extended or has_ext
    except (zipfile.BadZipFile, OSError) as exc:
        raise EditError("This file is not a readable .xlsx workbook.",
                        hint="Tell the user to open it in Excel and save it as an Excel Workbook (.xlsx).") from exc
    if cells > MAX_WORKBOOK_CELLS:
        raise EditError(
            f"This workbook holds {cells:,} cells across its sheets; chat edits workbooks of up to "
            f"{MAX_WORKBOOK_CELLS:,}.",
            hint="Tell the user the workbook is too large for chat to edit, whichever sheet is meant; do not "
                 "offer code as if it had been applied.",
        )
    if any(name.lower().endswith("vbaproject.bin") for name in names):
        raise EditError("This workbook contains macros, which an edit here would remove.",
                        hint="Tell the user chat does not edit workbooks with macros.")
    warnings = []
    kept = "The original file is kept."
    if extended:
        warnings.append("This workbook uses newer Excel formatting (such as sparklines or some drop-down lists and "
                        f"colour rules) that may be missing in the edited copy. {kept}")
    # A comment's box is drawn in a .vml part that openpyxl writes again; any
    # other .vml (an old-style shape or control) is drawn and not kept.
    comments = any(re.match(r"xl/comments", name) for name in names)
    names = [name for name in names if not (comments and name.endswith(".vml") and name.startswith("xl/drawings/"))]
    if any(name.startswith(_DRAWN_PARTS) for name in names):
        warnings.append("This workbook has charts, images or shapes. They may not look the same, or may be missing, "
                        f"in the edited copy. {kept}")
    if any(name.startswith(_PIVOT_PARTS) for name in names):
        warnings.append("This workbook has pivot tables or slicers. They may need refreshing, or may be missing, "
                        f"in the edited copy. {kept}")
    other = [name for name in names
             if not name.endswith("/") and not _KEPT_PARTS.match(name) and not name.startswith(_DRAWN_PARTS + _PIVOT_PARTS)]
    if other:
        def label(name: str) -> str:
            return next((said for prefix, said in _NAMED_PARTS if name.startswith(prefix)), "")

        things = list(dict.fromkeys(label(name) for name in other if label(name)))
        unknown = [name for name in other if not label(name)]
        if unknown:
            things.append(f"{len(unknown)} other part{'s' if len(unknown) != 1 else ''} this editor does not "
                          f"know ({_clip(', '.join(unknown), 90)})")
        warnings.append("This workbook contains " + ", ".join(things) + f", which will be missing in the edited copy. {kept}")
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


def _formula_count(wb: Any) -> int:
    return sum(1 for ws in wb.worksheets for cell in _cells(ws).values() if cell.data_type == "f")


def apply_edits(data: bytes, operations: list[SheetEdit], *, sheet: str | None = None,
                header_row: int | None = None,
                expected_headers: dict[str, list[str]] | None = None) -> EditResult:
    """*operations* applied, in order, to one sheet of a copy of the workbook *data*.

    ``expected_headers`` is, per sheet name, the column names the app's own
    reading of the file found (``spreadsheet_tables``); when ``header_row``
    is not given and the two disagree, the row is asked for, not guessed.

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
        # rich_text: a cell with part of its text bold or coloured keeps that.
        wb = openpyxl.load_workbook(io.BytesIO(data), rich_text=True)
    except Exception as exc:
        raise EditError("This workbook could not be opened for editing.",
                        hint="Tell the user to open it in Excel and save it as an Excel Workbook (.xlsx).") from exc
    ws = _pick_sheet(wb, sheet)
    if ws.protection.sheet:
        raise EditError(f"Sheet “{ws.title}” is protected, so it is not edited.",
                        hint="Tell the user the sheet is protected; they can unprotect it in Excel and try again.")
    expected = next((names for name, names in (expected_headers or {}).items() if _norm(name) == _norm(ws.title)), None)
    formulas_before = _formula_count(wb)
    editor = _Editor(wb, ws, header_row, expected)
    columns = editor.view.columns()
    for number, op in enumerate(operations, start=1):
        editor.op = number
        try:
            _APPLY[op.op](editor, op)
            editor.refresh()
        except EditError as exc:
            if len(operations) > 1:
                raise EditError(f"Operation {number} ({op.op}): {exc}", hint=exc.hint) from exc
            raise
    if not editor.changes:
        raise EditError("These operations change nothing: the sheet already reads that way.")
    changes = list(editor.changes.values())
    counts = [sum(1 for change in changes if change.op == number) for number in range(1, len(operations) + 1)]
    out = io.BytesIO()
    wb.save(out)
    payload = out.getvalue()
    if len(payload) > MAX_FILE_BYTES * 2:
        raise EditError("The edited workbook is too large to save.")
    formulas_after = _formula_count(wb)
    notes = list(editor.notes)
    if formulas_before:
        notes.append(
            f"This workbook already has {formulas_before:,} formula{'s' if formulas_before != 1 else ''}. Their saved "
            "results are not kept in the edited copy: Excel works them out again when the file is opened, and "
            "Vandalizer works them out itself when it reads the file."
        )
    return EditResult(
        data=payload, sheet=str(ws.title), header_row=editor.view.header_row, columns=columns,
        summaries=[f"Sheet “{ws.title}”: {summary}" for summary in editor.summaries], counts=counts,
        cells=sorted(changes, key=lambda change: not change.flag), attention=editor.attention,
        attention_omitted=editor.attention_omitted, notes=notes, warnings=warnings,
        formulas_before=formulas_before, formulas_after=formulas_after,
    )


# ---------------------------------------------------------------------------
# What the app's reader will make of the saved copy
# ---------------------------------------------------------------------------


class _kept:
    """A folder someone else removes, used as TemporaryDirectory is."""

    def __init__(self, folder: str) -> None:
        self.folder = folder

    def __enter__(self) -> str:
        return self.folder

    def __exit__(self, *_exc: object) -> None:
        return None


def _same_reading(first: Any, second: Any) -> bool:
    if isinstance(first, bool) or isinstance(second, bool):
        return first is second
    if isinstance(first, (int, float)) and isinstance(second, (int, float)):
        return math.isclose(first, second, rel_tol=1e-9, abs_tol=1e-9)
    return str(first) == str(second)


def reading_differences(original: bytes, edited: bytes, sheet: str, touched: set[str],
                        evaluate: Any, folder: str | None = None) -> dict[str, Any]:
    """Existing formulas the app's reader will read differently from the edited copy.

    openpyxl keeps no formula results, so the saved copy has none and the
    reader (``document_readers.extract_text_from_xlsx``) works every formula
    out with its own engine. Where that engine cannot reproduce what Excel
    had stored (``=SUMPRODUCT(--(B2:B3>5),B2:B3)`` came out 0 for 30, and
    ``=CELL(...)`` as its own text), chat and ``query_table`` would read a
    different figure from a cell the edit never touched.

    Compares, for every formula cell outside *touched* on *sheet* (and all
    of the other sheets) that had a stored result, that result with what
    *evaluate* (``document_readers._evaluate_xlsx_formulas``, given a path)
    makes of the edited copy. A cell whose inputs the edit changed can be
    listed too: its new reading is then simply its new value.
    """
    import os
    import tempfile

    import openpyxl

    values = openpyxl.load_workbook(io.BytesIO(original), data_only=True)
    formulas = openpyxl.load_workbook(io.BytesIO(original), data_only=False)
    stored: list[tuple[str, str, Any, str]] = []
    for ws in formulas.worksheets:
        cached = values[ws.title]
        for (row, column), cell in _cells(ws).items():
            if cell.data_type != "f" or (ws.title == sheet and cell.coordinate in touched):
                continue
            was = getattr(_cells(cached).get((row, column)), "value", None)
            if was is not None:
                stored.append((str(ws.title), str(cell.coordinate), was, _shown(cell.value)))
    if not stored:
        return {"checked": True, "compared": 0, "differences": [], "total": 0}
    # *folder* is made, and removed, by the web process: a child killed on
    # its time limit cannot clean up after itself.
    with (tempfile.TemporaryDirectory() if folder is None else _kept(folder)) as where:
        path = os.path.join(where, "edited.xlsx")
        with open(path, "wb") as handle:
            handle.write(edited)
        computed = evaluate(path)
    differences = []
    for title, address, was, formula in stored:
        now = computed.get((title.upper(), address.upper()))
        if now is not None and _same_reading(was, now):
            continue
        differences.append({
            "sheet": title, "cell": address, "formula": clip_shown(formula, 200)[0],
            "before": clip_shown(_shown(was), 60)[0],
            "after": clip_shown(_shown(now), 60)[0] if now is not None else "the formula's text, not a result",
        })
    return {"checked": True, "compared": len(stored), "total": len(differences),
            "differences": differences[:MAX_DIFFERENCES_LISTED]}
