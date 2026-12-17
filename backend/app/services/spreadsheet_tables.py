"""A spreadsheet's text as tables, and arithmetic over every row of them.

Feedback (#1291, #1290; a Tableau export of about 400 rows): asked to total a
column, count the rows in each of four categories, or rank the categories,
chat read the grid by eye and drifted. A sum the model builds by copying cells
into ``calculate`` is only as complete as the cells it copied.

This module reads the grid the reader stored (``extract_text_from_xlsx`` writes
each sheet as a pipe table under ``## Sheet``; a CSV is kept as it was) and
answers from every row of it: ``describe``, ``aggregate`` and ``sort_rows``.
Arithmetic is ``Decimal`` over the values as stored, so nothing drifts in the
adding up; what the reader rounded before storing (an .xlsx decimal past four
places) is said, not hidden.

Reading a sheet means guessing: which row is the header, which rows are
totals, whether "NA" is a region or a gap. Every result therefore says how the
sheet was read (the header row used, rows skipped above it, rows left out as
totals and why, hidden rows), and a sheet that cannot be read safely is an
error rather than a number.

Pure functions: no database, no model. ``chat_table_tool`` gives them to the
chat agent; ``chat_table_claims`` uses them to check a reply.
"""

from __future__ import annotations

import csv
import datetime
import io
import json
import math
import re
import statistics
from dataclasses import dataclass, field, replace
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext
from functools import lru_cache
from typing import Any, Iterable

SPREADSHEET_EXTENSIONS = frozenset({"xlsx", "xlsm", "xls", "csv", "tsv"})
#: What ``routers/chat.py`` appends to a chat attachment cut at 50,000 characters.
TRUNCATION_MARKER = "[Content truncated...]"

HEADER_SCAN_ROWS = 200
MAX_GROUPS = 50
MAX_ROWS_RETURNED = 50
DEFAULT_ROWS_RETURNED = 10
MAX_COLUMNS_DESCRIBED = 60
MAX_COLUMNS_PER_ROW = 12
MAX_CELL_CHARS = 80
MAX_NAME_CHARS = 60
#: A tool result larger than this is shortened, then refused: it would crowd
#: the model's context without making the answer better.
MAX_OUTPUT_CHARS = 20_000
_EXAMPLES = 3
_MAX_DIGITS = 40

FUNCTIONS = ("sum", "count", "count_distinct", "mean", "min", "max")

_SEPARATOR = re.compile(r"^:?-{3,}:?$")
_SHEET_HEADING = re.compile(r"^##\s+(.+?)\s*$")
_HIDDEN_NOTE = re.compile(r"^_\(sheet is (\w+)\)_$")
_HIDDEN_ROWS = re.compile(r"^_Hidden rows: (.+)_$")
_HIDDEN_COLUMNS = re.compile(r"^_Hidden columns: (.+)_$")
_COMMENTS = re.compile(r"^_Cell comments:_$")
# Written for "no value". In a column of numbers or dates they are gaps; in a
# column of labels they are labels ("NA" is a region, "None" a cost-share type).
_NA_WORDS = frozenset({"-", "–", "—", "none", "null", "n/a", "na", "#n/a"})
_NUMBER = re.compile(
    r"^(?P<open>\()?\s*(?P<sign>[-−+])?\s*(?P<currency>[$€£])?\s*(?P<sign2>[-−])?"
    r"(?P<whole>\d{1,3}(?:,\d{3})+|\d+)?(?P<fraction>\.\d+)?(?:[eE](?P<exponent>[-+]?\d{1,3}))?"
    r"\s*(?P<percent>%)?\s*(?P<close>\))?$"
)
_CODE = re.compile(r"^\d+[eE]\d+$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?$")
_UNNAMED = re.compile(r"^unnamed: \d+$", re.I)
# A row that totals other rows. "Total", "Grand Total", "Subtotal", "Bio Total"
# are labels nothing else carries; "Total Wine" and "Total Compensation" start
# the same way and may be a vendor or a category, so they need the arithmetic
# to agree before the row is left out.
_PURE_TOTAL = re.compile(
    r"^(?:(?:grand|overall|report|sub)[\s-]?)?totals?$|^sum$|^.{1,40}\s(?:sub[\s-]?)?totals?$", re.I,
)
_WORDY_TOTAL = re.compile(r"^(?:(?:grand|overall|report|sub)[\s-]?)?totals?\b.+", re.I)
_GRAND_TOTAL = re.compile(r"^(?:grand\s+|overall\s+|report\s+)?totals?$|^sum$", re.I)
_SUMMARY = re.compile(r"^(?:average|avg|mean|median|count|max|maximum|min|minimum)$", re.I)
_MAY_BE_TOTAL = re.compile(r"total|sum|average|avg|mean|median|count|max|min", re.I)


class TableError(ValueError):
    """A request the table can't answer; ``hint`` says what would work."""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.hint = hint


@dataclass(frozen=True)
class Value:
    kind: str  # "blank" | "number" | "date" | "text"
    text: str
    number: Decimal | None = None
    unit: str = ""  # "$", "€", "£", "%" or ""
    na: bool = False  # "NA", "n/a", "-": a gap among numbers, a label among labels
    code: bool = False  # "1E2", "0012": an identifier that looks like a number
    approx: bool = False  # "1.234568e+11": rounded where it was stored
    iso: str = ""  # a date as YYYY-MM-DD[ HH:MM[:SS]], whatever way the cell writes it
    alt: str = ""  # "3/4/2024" read day first, when both readings are dates
    day_first: bool = False  # "25/12/2024": only a date when read day first


_BLANK = Value("blank", "")


def _parse_cell(raw: str) -> Value:
    text = re.sub(r"\s+", " ", raw.replace("\u00a0", " ")).strip()
    folded = text.casefold()
    if not text or folded == "nan" or _UNNAMED.match(text):
        # "NaN" and "Unnamed: 3" are what the .xls reader writes for an empty cell.
        return _BLANK
    if folded in _NA_WORDS:
        return Value("text", text, na=True)
    match = _NUMBER.match(text) if len(text) <= _MAX_DIGITS + 20 else None
    if match and (match["whole"] or match["fraction"]) and bool(match["open"]) == bool(match["close"]):
        whole = match["whole"] or "0"
        leading_zero = len(whole) > 1 and whole[0] == "0" and "," not in whole and not match["fraction"]
        digits = whole.replace(",", "") + (match["fraction"] or "")
        if leading_zero:
            return Value("text", text, code=True)
        if not (match["sign"] and match["sign2"]) and len(digits) <= _MAX_DIGITS:
            try:
                number = Decimal(digits + (f"E{match['exponent']}" if match["exponent"] else ""))
            except InvalidOperation:
                number = None
            if number is not None and number.is_finite() and abs(number.adjusted()) <= _MAX_DIGITS:
                if match["open"] or (match["sign"] or match["sign2"] or "") in ("-", "−"):
                    number = -number
                return Value(
                    "number", text, number, match["currency"] or ("%" if match["percent"] else ""),
                    code=bool(_CODE.match(text)),
                    approx=bool(match["exponent"] and match["fraction"]),
                )
    if _DATE.match(text):
        return Value("date", text, iso=text.replace("T", " "))
    if len(text) <= 32 and any(ch.isdigit() for ch in text):
        dated = _written_date(text)
        if dated is not None:
            return dated
    return Value("text", text)


_MONTHS = {name: number for number, names in enumerate(
    ("jan january", "feb february", "mar march", "apr april", "may", "jun june", "jul july", "aug august",
     "sep sept september", "oct october", "nov november", "dec december"), start=1) for name in names.split()}
_CLOCK = r"(?:[ T](?P<hour>\d{1,2}):(?P<minute>\d{2})(?::(?P<second>\d{2}))?(?:\s?(?P<half>[AaPp])\.?[Mm]\.?)?)?"
_SLASH_DATE = re.compile(r"^(?P<a>\d{1,2})(?P<sep>[/.-])(?P<b>\d{1,2})(?P=sep)(?P<year>\d{4}|\d{2})" + _CLOCK + "$")
_YEAR_FIRST = re.compile(r"^(?P<year>\d{4})/(?P<a>\d{1,2})/(?P<b>\d{1,2})" + _CLOCK + "$")
_DAY_MONTH = re.compile(r"^(?P<day>\d{1,2})[- ](?P<month>[A-Za-z]{3,9})\.?[-, ]+(?P<year>\d{4}|\d{2})$")
_MONTH_DAY = re.compile(r"^(?P<month>[A-Za-z]{3,9})\.? (?P<day>\d{1,2})(?:st|nd|rd|th)?,? (?P<year>\d{4})$")


def _iso(year: int, month: int, day: int, match: "re.Match[str] | None" = None) -> str:
    try:
        text = datetime.date(year, month, day).isoformat()
    except ValueError:
        return ""
    groups = match.groupdict() if match else {}
    if groups.get("hour"):
        hour = int(groups["hour"])
        half = (groups.get("half") or "").lower()
        if half == "p" and hour < 12:
            hour += 12
        elif half == "a" and hour == 12:
            hour = 0
        if hour > 23 or int(groups["minute"]) > 59:
            return ""
        text += f" {hour:02d}:{groups['minute']}" + (f":{groups['second']}" if groups.get("second") else "")
    return text


def _written_date(text: str) -> "Value | None":
    """A date not in ISO form: 9/1/2023, 5-Jan-2024, Jan 5, 2024, 2024/01/05."""
    match = _SLASH_DATE.match(text)
    if match:
        if match["sep"] == "." and not match["hour"] and len(match["year"]) == 2:
            return None  # "1.2.24" is as likely a section number.
        year = int(match["year"])
        if year < 100:
            year += 2000 if year < 69 else 1900
        month_first = _iso(year, int(match["a"]), int(match["b"]), match)
        day_first = _iso(year, int(match["b"]), int(match["a"]), match)
        if match["sep"] == ".":
            month_first, day_first = day_first, ""  # 25.12.2024 is written day first.
        if month_first:
            return Value("date", text, iso=month_first, alt=day_first if day_first != month_first else "")
        if day_first:
            return Value("date", text, iso=day_first, day_first=True)
        return None
    match = _YEAR_FIRST.match(text)
    if match:
        found = _iso(int(match["year"]), int(match["a"]), int(match["b"]), match)
        return Value("date", text, iso=found) if found else None
    match = _DAY_MONTH.match(text) or _MONTH_DAY.match(text)
    if match and match["month"].lower() in _MONTHS:
        year = int(match["year"])
        if year < 100:
            year += 2000 if year < 69 else 1900
        found = _iso(year, _MONTHS[match["month"].lower()], int(match["day"]))
        return Value("date", text, iso=found) if found else None
    return None


_cached_cell = lru_cache(maxsize=50_000)(_parse_cell)


def parse_cell(raw: str) -> Value:
    """One cell as the reader wrote it: a number, an ISO date, text or blank.

    "$1,234.50", "(1,234)", "12.5%" and "1250000" are numbers. A code with a
    leading zero ("00123") stays text: it is an identifier, not a quantity.
    Only short cells are remembered: a sheet of long notes must not fill the
    process-wide cache.
    """
    return _cached_cell(raw) if len(raw) <= 32 else _parse_cell(raw)


def _yearlike(value: Value) -> bool:
    return (
        value.kind == "number" and value.number is not None and not value.unit
        and value.number == value.number.to_integral_value() and 1900 <= value.number <= 2100
    )


def norm(text: str) -> str:
    """A column name, sheet name or cell for matching: case and spacing folded."""
    return re.sub(r"\s+", " ", re.sub(r"[*`_]", "", text)).strip().casefold()


def _clip(text: str, size: int = MAX_CELL_CHARS) -> str:
    return text if len(text) <= size else text[: size - 1] + "…"


def _plural(count: int, noun: str) -> str:
    return f"{count:,} {noun}{'' if count == 1 else 's'}"


@dataclass
class TotalRow:
    row: int
    label: str
    #: "total" (a sum of rows above) or "summary" (an Average, Count, Max… row).
    kind: str = "total"
    #: True when the row's numbers equal what the rows above it give.
    confirmed: bool = False
    grand: bool = False
    column: int = 0  # where the label sits
    #: "Total Wine", "Total Compensation": a label that may be a name.
    wordy: bool = False


@dataclass
class Table:
    document: str
    sheet: str
    columns: list[str]
    grid: list[list[str]]  # data rows, one string per column
    row_numbers: list[int]  # each data row's position in the sheet as read
    header_row: int | None = None
    header_rows: int = 1
    title_rows: list[str] = field(default_factory=list)
    totals: dict[int, TotalRow] = field(default_factory=dict)  # left out; by index into grid
    #: Rows whose label reads like a total but which are counted as data.
    possible_totals: dict[int, TotalRow] = field(default_factory=dict)
    renamed: list[str] = field(default_factory=list)
    #: How the file was read where that was a judgement: said in every result.
    assumptions: list[str] = field(default_factory=list)
    hidden: bool = False
    hidden_rows: str = ""
    hidden_columns: str = ""
    truncated: bool = False
    extension: str = ""
    #: Rows whose cells do not line up with the header (a "|" inside a cell).
    misaligned: list[int] = field(default_factory=list)
    #: Said when a column's dates had to be read one way or the other.
    date_notes: dict[int, str] = field(default_factory=dict)
    #: Why the header row is not certain, and how to say which row it is.
    header_doubt: str = ""
    #: (row number, names) of a second table found further down the sheet.
    next_table: tuple[int, str] | None = None
    #: Every row read, and how to build the table again with another header row.
    source: list[list[str]] = field(default_factory=list, repr=False)
    source_args: dict[str, Any] = field(default_factory=dict, repr=False)
    _values: dict[int, list[Value]] = field(default_factory=dict, repr=False)
    _codes: dict[int, bool] = field(default_factory=dict, repr=False)

    def values(self, column: int) -> list[Value]:
        """The column's cells. "NA", "-" and the like are gaps when the rest
        of the column is numbers or dates, and labels otherwise."""
        if column not in self._values:
            cells = [parse_cell(row[column]) for row in self.grid]
            real = [c for c in cells if c.kind != "blank" and not c.na]
            measured = sum(1 for c in real if c.kind in ("number", "date"))
            if real and measured * 10 >= len(real) * 9:
                cells = [Value("blank", c.text) if c.na else c for c in cells]
            written = [c for c in cells if c.kind == "date" and (c.alt or c.day_first)]
            if written:
                # One column writes its dates one way: a "25/12/2024" in it
                # says the rest are day first too.
                day_first = any(c.day_first for c in written)
                sample = next((c for c in written if c.alt), written[0])
                if day_first:
                    cells = [replace(c, iso=c.alt, alt="") if c.kind == "date" and c.alt else c for c in cells]
                    self.date_notes[column] = (
                        f"dates in {_clip(self.columns[column], 40)} are written day first (e.g. "
                        f"{next(c.text for c in written if c.day_first)}) and were read as day/month/year"
                    )
                else:
                    self.date_notes[column] = (
                        f"dates in {_clip(self.columns[column], 40)} such as {sample.text} were read as "
                        "month/day/year; if the file writes the day first, the order and any date filter are wrong: "
                        "check with the user"
                    )
            self._values[column] = cells
        return self._values[column]

    def data_indexes(self, include_total_rows: bool = False) -> list[int]:
        if include_total_rows or not self.totals:
            return list(range(len(self.grid)))
        return [i for i in range(len(self.grid)) if i not in self.totals]

    def column_type(self, column: int) -> str:
        """"number", "date" or "text" when nine cells in ten agree; else "mixed"."""
        counts = {"number": 0, "date": 0, "text": 0}
        values = self.values(column)
        for index in self.data_indexes():
            kind = values[index].kind
            if kind != "blank":
                counts[kind] += 1
        filled = sum(counts.values())
        if not filled:
            return "empty"
        for kind, count in counts.items():
            if count * 10 >= filled * 9:
                return kind
        return "mixed"

    def is_code(self, column: int) -> bool:
        """A column of identifiers ("0012", "1E2"): compared as written, so
        "0012" is not 12 and "1E2" is not 100."""
        if column not in self._codes:
            cells = [c for c in self.values(column) if c.kind != "blank"]
            self._codes[column] = any(c.code for c in cells) and not any(
                c.kind == "number" and (c.unit or c.approx or "." in c.text or "," in c.text or (c.number or 0) < 0)
                for c in cells
            )
        return self._codes[column]

    def as_text(self, column: int) -> bool:
        """Whether equality in this column is on the text as written."""
        return self.is_code(column) or self.column_type(column) not in ("number", "mixed")

    def column_index(self, name: str) -> int:
        wanted = norm(name)
        exact = [i for i, column in enumerate(self.columns) if norm(column) == wanted]
        if len(exact) == 1:
            return exact[0]
        position = re.fullmatch(r"column (\d+)", wanted)
        if not exact and position and 1 <= int(position.group(1)) <= len(self.columns):
            return int(position.group(1)) - 1
        if not exact and wanted.endswith("…") and len(wanted) > 8:
            # A long header as a result showed it, cut short.
            clipped = [i for i, column in enumerate(self.columns) if norm(column).startswith(wanted[:-1])]
            if len(clipped) == 1:
                return clipped[0]
        partial = [i for i, column in enumerate(self.columns) if wanted and wanted in norm(column)]
        if not exact and len(partial) == 1:
            return partial[0]
        hint = "Columns: " + _names(self.columns, 40)
        if self.next_table:
            hint += (f". A second table starts at row {self.next_table[0]} ({self.next_table[1]}): to use its "
                     f"columns call again with header_row={self.next_table[0]}")
        elif self.header_doubt:
            hint += f". How the sheet was read: {_reading(self)}"
        raise TableError(
            f"No column named “{_clip(name)}” in sheet “{self.sheet}”." if not (exact or partial)
            else f"“{_clip(name)}” matches more than one column in sheet “{self.sheet}”.",
            hint=hint,
        )


def _names(columns: list[str], most: int = 8, size: int = 30) -> str:
    listed = ", ".join(_clip(c, size) for c in columns[:most])
    return listed + (f" (+{len(columns) - most} more)" if len(columns) > most else "")


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


def _unescape(cell: str) -> str:
    return re.sub(r"\\([\\|])", r"\1", cell).strip() if "\\" in cell else cell.strip()


@dataclass
class _Section:
    name: str
    hidden: bool = False
    rows: list[list[str]] = field(default_factory=list)
    hidden_rows: str = ""
    hidden_columns: str = ""
    separated: bool = False


def _pipe_sections(text: str) -> list[_Section]:
    """Each pipe table with the ``##`` heading that names it and the notes the
    reader wrote around it (hidden sheet, hidden rows and columns).

    A cell comment is free text and may hold lines that look like a heading or
    a table row; the reader writes comments in one block that ends at a blank
    line, and nothing in that block is read as a sheet.
    """
    sections: list[_Section] = []
    current = _Section("")
    in_comments = False
    ended = False  # a line that is not a row has followed the current table
    for raw_line in [*text.splitlines(), ""]:
        line = raw_line.strip()
        if in_comments:
            if line:
                continue
            in_comments = False
            continue
        if line.startswith("|") and line.endswith("|") and len(line) > 1:
            if ended:
                # A second table under the same heading is its own table.
                sections.append(current)
                current = _Section(current.name, current.hidden)
                ended = False
            cells = [_unescape(c) for c in re.split(r"(?<!\\)\|", line[1:-1])]
            # The separator is the line under the first row; a later row of
            # "---" cells is data.
            if len(current.rows) == 1 and not current.separated and all(_SEPARATOR.fullmatch(c) for c in cells):
                current.separated = True
            else:
                current.rows.append(cells)
            continue
        ended = bool(current.rows)
        heading = _SHEET_HEADING.match(line)
        if heading:
            if current.rows:
                sections.append(current)
            current = _Section(heading.group(1))
            ended = False
        elif _HIDDEN_NOTE.match(line):
            current.hidden = True
        elif _COMMENTS.match(line):
            in_comments = True
        elif (found := _HIDDEN_ROWS.match(line)):
            current.hidden_rows = found.group(1)
        elif (found := _HIDDEN_COLUMNS.match(line)):
            current.hidden_columns = found.group(1)
    if current.rows:
        sections.append(current)
    seen: dict[str, int] = {}
    for position, section in enumerate(sections, start=1):
        section.name = section.name or f"Table {position}"
        key = norm(section.name)
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:
            section.name = f"{section.name} (table {seen[key]})"
    return sections


_EU_DECIMAL = re.compile(r"^[-−+]?(?:\d{1,3}(?:\.\d{3})+|\d+),\d+$")
_EU_CLEAR = re.compile(r"^[-−+]?(?:\d{1,3}(?:\.\d{3})+,\d+|\d+,(?:\d{1,2}|\d{4,}))$")
_DOT_DECIMAL = re.compile(r"^[-−+]?[\d,]*\.\d{1,2}$|^[-−+]?\d*\.\d{4,}$")


def _delimiter(text: str, extension: str) -> str:
    """The delimiter that splits the most lines into the same number of cells."""
    sample = text[:16384]
    best, best_score = ("\t" if extension == "tsv" else ","), (0.0, 0)
    for candidate in ("\t", ",", ";", "|") if extension == "tsv" else (",", ";", "\t", "|"):
        if candidate not in sample:
            continue
        try:
            rows = [row for row in csv.reader(io.StringIO(sample), delimiter=candidate) if row][:60]
        except csv.Error:
            continue
        if len(sample) < len(text) and len(rows) > 1:
            rows = rows[:-1]
        widths = [len(row) for row in rows]
        if not widths:
            continue
        common = max(set(widths), key=widths.count)
        if common < 2:
            continue
        score = (widths.count(common) / len(widths), common)
        if score > best_score:
            best, best_score = candidate, score
    return best


def _csv_rows(text: str, extension: str = "csv") -> tuple[list[list[str]], list[str]]:
    """The rows of a delimited file, and what had to be assumed to read them."""
    text = text.lstrip("\ufeff")
    delimiter = _delimiter(text, extension)
    try:
        rows = [[cell.strip() for cell in row] for row in csv.reader(io.StringIO(text), delimiter=delimiter)]
    except csv.Error:
        return [], []
    notes: list[str] = []
    if delimiter == ";":
        # A semicolon file usually comes from a locale that writes 1.234,56.
        cells = [cell for row in rows for cell in row if "," in cell and _EU_DECIMAL.match(cell)]
        dotted = any(_DOT_DECIMAL.match(cell) for row in rows for cell in row)
        if cells and not dotted and any(_EU_CLEAR.match(cell) for cell in cells):
            rows = [
                [cell.replace(".", "").replace(",", ".") if _EU_DECIMAL.match(cell) else cell for cell in row]
                for row in rows
            ]
            notes.append(
                f"this file separates cells with semicolons and writes decimals with a comma: “{cells[0]}” "
                f"was read as {cells[0].replace('.', '').replace(',', '.')}"
            )
        elif cells and not dotted:
            notes.append(
                f"this file separates cells with semicolons; a number like “{cells[0]}” was read with the comma "
                f"as a thousands separator ({cells[0].replace(',', '')}). If the file writes decimals with a "
                "comma the figures are wrong: check with the user"
            )
    return rows, notes


def _wide(cells: list[Value], need: int) -> bool:
    return sum(1 for c in cells if c.kind != "blank") >= need


def _same_shape(first: list[Value], second: list[Value], need: int) -> bool:
    """Two rows that hold the same kind of thing in each column: two data rows."""
    both = [(a, b) for a, b in zip(first, second) if a.kind != "blank" and b.kind != "blank"]
    if len(both) < need:
        return False
    return all(a.kind == b.kind or a.na or b.na for a, b in both)


def _numbered_header(cells: list[Value], below: list[list[Value]]) -> bool:
    """A header whose names are numbers or dates: consecutive years, months or
    quarters 1–4 and up, aging buckets 30/60/90, a run of dates. Anything less
    regular ("Alice | 2020 | 50000", "Widget | 1 | 2 | 3") is as likely a row
    of data, and is not taken as a header."""
    odd = [(i, c) for i, c in enumerate(cells) if c.kind in ("number", "date")]
    if not any(c.kind == "text" for c in cells) or len({c.kind for _i, c in odd}) != 1:
        return False
    if any(c.unit or c.approx for _i, c in odd):
        return False
    if len(odd) >= 2:
        if odd[0][1].kind == "date":
            keys = [c.iso for _i, c in odd]
            return all(a < b for a, b in zip(keys, keys[1:])) or all(a > b for a, b in zip(keys, keys[1:]))
        numbers = [c.number for _i, c in odd if c.number is not None]
        if any(n != n.to_integral_value() for n in numbers):
            return False
        steps = {b - a for a, b in zip(numbers, numbers[1:])}
        if len(steps) != 1:
            return False
        step = abs(next(iter(steps)))
        if all(_yearlike(c) for _i, c in odd):
            return step == 1
        first = min(numbers)
        if step == 1:
            return first in (0, 1) and len(numbers) >= 4
        return len(numbers) >= 3 and step >= 5 and first in (0, step)
    index, cell = odd[0]
    if not _yearlike(cell):
        return False
    under = [row[index] for row in below[:20] if index < len(row) and row[index].kind != "blank"]
    numbers_under = [c for c in under if c.kind == "number"]
    return bool(numbers_under) and sum(1 for c in under if _yearlike(c)) * 2 < len(under)


def _find_header(grid: list[list[str]]) -> tuple[int | None, int, str]:
    """(header row, first data row, doubt). The header is None when no row
    reads as column names; the data then starts at the first full row.
    ``doubt`` says, when the choice was not clear-cut, what else the sheet
    could mean and how to say so (``header_row``).

    A Tableau or report export puts a title and filter lines above the header.
    Those rows fill one or two cells, or repeat one merged title across the
    row, so the header is the first row of names that fills most of the width
    and names the columns the rows under it fill.
    """
    parsed = [[parse_cell(c) for c in row] for row in grid[: HEADER_SCAN_ROWS + 60]]
    counts = [sum(1 for c in row if c.kind != "blank") for row in parsed]
    width = max(counts, default=0)
    if width == 0:
        return None, 0, ""
    need = 1 if width == 1 else max(2, math.ceil(width * 0.6))
    first_wide: int | None = None
    for index, cells in enumerate(parsed[:HEADER_SCAN_ROWS]):
        filled = [c for c in cells if c.kind != "blank"]
        if len(filled) < need:
            continue
        if len({c.text.casefold() for c in filled}) < max(1 if width == 1 else 2, math.ceil(len(filled) / 2)):
            continue  # One merged title, repeated across the row.
        if first_wide is None:
            first_wide = index
        if index + 1 >= len(grid):
            break
        below = parsed[index + 1:]
        if any(c.kind != "text" for c in filled):
            if _numbered_header(cells, below):
                return index, index + 1, (
                    f"row {index + 1} holds numbers or dates and was read as column names; if it is a row of "
                    "data, call again with header_row=0"
                )
            if _same_shape(cells, below[0], need):
                # A sheet with no header: this row and the next are both data.
                return None, index, (
                    f"row {index + 1} has the same kinds of value as the rows under it, so it is counted as "
                    f"data; if it is the header, call again with header_row={index + 1}"
                )
            continue
        below_filled = [i for i, c in enumerate(below[0]) if c.kind != "blank"]
        unnamed = [i for i in below_filled if i >= len(cells) or cells[i].kind == "blank"]
        if below_filled and len(unnamed) * 3 > len(below_filled):
            continue  # "Prepared by | Finance" above the real header.
        last = max(i for i, c in enumerate(cells) if c.kind != "blank")
        reach = max((i for row in below[:60] for i, c in enumerate(row) if c.kind != "blank"), default=0)
        if last > reach and any(
            _wide(row, 2) and all(c.kind in ("text", "blank") for c in row)
            and max(i for i, c in enumerate(row) if c.kind != "blank") <= reach
            for row in below[:5]
        ):
            continue  # A title line with commas in it, wider than the table under it.
        if any(c.text.rstrip().endswith(":") or ": " in c.text for c in filled) and any(
            _wide(row, max(need, len(filled))) and all(c.kind in ("text", "blank") and ":" not in c.text for c in row)
            for row in below[:5]
        ):
            continue  # "Report Title: Awards, FY24": a title line that a comma split in two.
        header = index
        for _step in range(3):
            if not _header_is_next(parsed, header, need):
                break
            header += 1
        doubt = ""
        if header != index:
            doubt = (
                f"{_plural(header - index, 'row')} of text above it taken as titles; if row {index + 1} is the "
                f"header, call again with header_row={index + 1}"
            )
        elif header + 2 < len(parsed):
            under = [c for c in parsed[header + 1] if c.kind != "blank"]
            if len(under) >= need and all(c.kind == "text" and not c.na for c in under) and any(
                c.kind in ("number", "date") for c in parsed[header + 2]
            ):
                doubt = (
                    f"row {header + 2} is also all text and was counted as data; if it is the header, call "
                    f"again with header_row={header + 2}"
                )
        return header, header + 1, doubt
    start = first_wide or 0
    return None, start, (
        "no row reads as column names; if one is the header, call again with header_row set to its row number"
    )


def _header_is_next(parsed: list[list[Value]], index: int, need: int) -> bool:
    """Whether the row under *index* is the real header and *index* a line
    above it: both are rows of text, and the lower one names a column of
    numbers while none of its cells comes back as a value further down."""
    if index + 2 >= len(parsed):
        return False
    upper, lower = parsed[index], parsed[index + 1]
    filled = [c for c in lower if c.kind != "blank"]
    if len(filled) < need or any(c.kind != "text" or c.na for c in filled):
        return False
    if len({c.text.casefold() for c in filled}) < len(filled):
        return False
    if len(filled) <= sum(1 for c in upper if c.kind != "blank"):
        # Both rows could name the columns. The first is the header, and a
        # first row of data that happens to be all text ("AW-001 | Ann Lee |
        # Pending") stays data, unless the upper row reads like a title
        # ("Report | FY24") and the lower like names. The result says which
        # was taken, and header_row changes it.
        titled = any(any(ch.isdigit() for ch in c.text) or ":" in c.text for c in upper if c.kind != "blank")
        valued = any(any(ch.isdigit() for ch in c.text) or _STATUS.match(c.text) for c in filled)
        if not titled or valued:
            return False
    if any(c.kind == "blank" for c in upper[: len(lower)]) or len(
        {c.text.casefold() for c in upper if c.kind != "blank"}
    ) < sum(1 for c in upper if c.kind != "blank"):
        return False  # A group header over the column names: both rows are the header.
    rest = parsed[index + 2: index + 42]
    names_numbers = False
    for column, cell in enumerate(lower):
        if cell.kind == "blank":
            continue
        under = [row[column] for row in rest if column < len(row) and row[column].kind != "blank"]
        if any(c.kind == "text" and c.text.casefold() == cell.text.casefold() for c in under):
            return False
        measured = [c for c in under if c.kind in ("number", "date")]
        if under and len(measured) * 5 >= len(under) * 4:
            names_numbers = True
    return names_numbers


def _column_names(header: list[str], second: list[str] | None, width: int) -> tuple[list[str], list[str]]:
    names: list[str] = []
    notes: list[str] = []
    seen: dict[str, int] = {}
    for index in range(width):
        top = (header[index].strip() if index < len(header) else "")
        top = "" if parse_cell(top).kind == "blank" else re.sub(r"\s+", " ", top)
        if second is not None:
            bottom = second[index].strip() if index < len(second) else ""
            bottom = "" if parse_cell(bottom).kind == "blank" else re.sub(r"\s+", " ", bottom)
            top = f"{top} {bottom}".strip() if bottom and norm(bottom) != norm(top) else (top or bottom)
        name = top or f"Column {index + 1}"
        if not top:
            notes.append(f"column {index + 1} has no header; called “{name}”")
        key = norm(name)
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:
            renamed = f"{name} ({seen[key]})"
            notes.append(f"column {index + 1} repeats the header “{_clip(name, 40)}”; called “{_clip(renamed, 44)}”")
            name = renamed
        names.append(name)
    return names, notes


def _close(first: Decimal, second: Decimal, addends: int) -> bool:
    """Equal, allowing for cells rounded to cents before they were added."""
    return abs(first - second) <= Decimal("0.005") * addends + Decimal("0.01")


def _find_totals(table: Table) -> None:
    """Mark the rows that total or summarise other rows.

    A total row is left out of every figure so nothing is counted twice, so a
    wrong guess here changes the answer either way. The label is read from any
    cell of the row ("Biology | Total | 150" is a subtotal), and wherever the
    row has numbers they are checked against the rows above: a row that adds
    up is a total; "Total Wine" or "Total Compensation" that does not is data.
    """
    candidates: dict[int, tuple[int, str, str]] = {}
    label_counts: dict[tuple[int, str], int] = {}
    for index, row in enumerate(table.grid):
        if not _MAY_BE_TOTAL.search(" ".join(row)):
            continue
        for column, raw in enumerate(row):
            if len(raw) > 60:
                continue
            value = parse_cell(raw)
            if value.kind != "text":
                continue
            label = re.sub(r"[*`_:]", "", value.text).strip()
            form = ("pure" if _PURE_TOTAL.search(label) else "wordy" if _WORDY_TOTAL.search(label)
                    else "summary" if _SUMMARY.search(label) else "")
            if form:
                candidates[index] = (column, label, form)
                key = (column, label.casefold())
                label_counts[key] = label_counts.get(key, 0) + 1
                break
    if not candidates:
        return
    numeric = [c for c in range(len(table.columns)) if any(v.kind == "number" for v in table.values(c))]

    def numbers_of(index: int) -> dict[int, Decimal]:
        found: dict[int, Decimal] = {}
        for column in numeric:
            cell = table.values(column)[index]
            if cell.kind == "number" and cell.number is not None:
                found[column] = cell.number
        return found

    def compare(index: int, rows: list[int], how: str) -> str:
        """"strong", "weak" (one row above), "none" or "na" (nothing to compare)."""
        mine = numbers_of(index)
        if not rows or not mine:
            return "na"
        compared = agreed = 0
        for column, stated in mine.items():
            above = [v.number for r in rows if (v := table.values(column)[r]).kind == "number" and v.number is not None]
            if not above:
                continue
            with localcontext() as ctx:
                ctx.prec = 60
                if how in ("sum", "total"):
                    expected: Decimal = sum(above, Decimal(0))
                elif how in ("average", "avg", "mean"):
                    expected = sum(above, Decimal(0)) / len(above)
                elif how == "median":
                    expected = Decimal(statistics.median(above))
                elif how == "count":
                    expected = Decimal(len(rows))
                elif how in ("max", "maximum"):
                    expected = max(above)
                else:
                    expected = min(above)
            if stated == 0 and expected == 0:
                continue
            compared += 1
            if _close(expected, stated, len(above) if how in ("sum", "total") else 1):
                agreed += 1
        if not compared:
            return "na"
        if agreed and agreed * 2 >= compared:
            return "strong" if len(rows) >= 2 else "weak"
        return "none"

    group: list[int] = []  # ordinary rows since the last total row
    ordinary: list[int] = []
    subtotals: list[int] = []
    any_strong = False
    for index in range(len(table.grid)):
        if index not in candidates:
            group.append(index)
            ordinary.append(index)
            continue
        column, label, form = candidates[index]
        row_number = table.row_numbers[index]
        if form == "summary":
            verdict = compare(index, ordinary, label.casefold())
            if verdict in ("strong", "weak") or (verdict == "na" and not numbers_of(index) and column == 0):
                table.totals[index] = TotalRow(row_number, label, "summary", verdict in ("strong", "weak"), column=column)
            else:
                table.possible_totals[index] = TotalRow(row_number, label, "summary", column=column)
                group.append(index)
                ordinary.append(index)
            continue
        by_group = compare(index, group, "sum")
        running = compare(index, ordinary, "sum") if len(ordinary) > len(group) else "na"
        of_subtotals = compare(index, subtotals, "sum") if len(subtotals) >= 2 else "na"
        verdicts = (by_group, running, of_subtotals)
        strong = "strong" in verdicts
        weak = "weak" in verdicts
        repeats = label_counts[(column, label.casefold())]
        if form == "pure":
            leave_out = strong or weak or repeats <= 2
        else:
            leave_out = strong or (weak and any_strong)
        if not leave_out:
            table.possible_totals[index] = TotalRow(row_number, label, column=column)
            group.append(index)
            ordinary.append(index)
            continue
        any_strong = any_strong or strong
        over_all = "strong" in (running, of_subtotals)
        table.totals[index] = TotalRow(row_number, label, "total", strong or weak, grand=over_all, column=column,
                                       wordy=form == "wordy")
        if over_all:
            subtotals = []
        else:
            subtotals.append(index)
        group = []
    sums = [i for i, t in table.totals.items() if t.kind == "total"]
    if sums:
        # The grand total is the last total row, when it closes the sheet.
        last = sums[-1]
        closing = all(i in table.totals for i in range(last, len(table.grid)))
        total = table.totals[last]
        total.grand = closing and (
            total.grand or len(sums) == 1 or (not total.confirmed and bool(_GRAND_TOTAL.search(total.label)))
        )
        for index in sums[:-1]:
            table.totals[index].grand = False


def _reading(table: Table) -> str:
    """How the sheet was read: the sentence every result carries."""
    doubt = f"; {table.header_doubt}" if table.header_doubt else ""
    if table.header_row is None:
        first = table.row_numbers[0] if table.row_numbers else 1
        sample = ", ".join(f"“{_clip(c, 20)}”" for c in (table.grid[0] if table.grid else [])[:5] if c.strip())
        skipped = f"; {_plural(first - 1, 'row')} above it skipped" if first > 1 else ""
        return (
            f"NO HEADER ROW: columns are called Column 1, Column 2… and row {first} ({sample}) is counted as "
            f"data{skipped}{doubt}"
        )
    last = table.header_row + table.header_rows - 1
    rows = f"row {table.header_row}" if table.header_rows == 1 else f"rows {table.header_row}–{last}"
    skipped = f"; {_plural(table.header_row - 1, 'row')} above it skipped" if table.header_row > 1 else ""
    return f"header read from {rows} ({_names(table.columns)}){skipped}{doubt}"


# What a sheet writes in a number column when there is no number yet.
_STATUS = re.compile(
    r"^(?:tbd|tba|tbc|pending|unknown|varies|variable|waived|hold|on hold|open|closed|yes|no|x|none|"
    r"n/?a|see notes?|in progress|not available|not applicable)$",
    re.I,
)


def _shape(text: str) -> str:
    """"AW-001" → "A-9": what kind of thing a cell is, for telling a row of
    data from a row of names."""
    return re.sub(r"[A-Za-z]+", "A", re.sub(r"\d+", "9", text.strip()))


def _second_table(grid: list[list[str]]) -> int | None:
    """The index of a row that starts another table further down: a row of
    names (all text) across columns that hold numbers above it and under it.

    The reader drops blank rows, so a second table stacked under the first
    looks like more rows of it, and its figures were added to the first's.
    """
    if len(grid) < 3:
        return None
    first = [parse_cell(c) for c in grid[0]]
    numeric = [i for i, c in enumerate(first) if c.kind == "number"]
    if not numeric:
        return None
    probe = numeric[0]
    for index in range(1, len(grid) - 1):
        row = grid[index]
        if parse_cell(row[probe]).kind != "text":
            continue
        cells = [parse_cell(c) for c in row]
        filled = [c for c in cells if c.kind != "blank"]
        if len(filled) < 2 or any(c.kind != "text" or c.na for c in filled):
            continue
        if len({c.text.casefold() for c in filled}) < len(filled) or _MAY_BE_TOTAL.search(" ".join(row)):
            continue
        if any(cells[i].kind == "blank" for i in numeric):
            continue
        if any(_STATUS.match(cells[i].text) or not cells[i].text[:1].isupper() for i in numeric):
            continue  # "c | pending": a row whose number is not known yet.
        under = [parse_cell(c) for c in grid[index + 1]]
        if not any(under[i].kind in ("number", "date") for i, c in enumerate(cells) if c.kind == "text"):
            continue
        above = grid[index - 1]
        if any(
            c.kind == "text" and any(ch.isdigit() for ch in c.text) and _shape(c.text) == _shape(above[i])
            for i, c in enumerate(cells)
        ):
            continue  # "AW-005 | Di Fox | Pending": one more row like the one above it.
        if any(row[i].strip().casefold() == other[i].strip().casefold() for other in grid[max(0, index - 40): index]
               for i, c in enumerate(cells) if c.kind == "text"):
            continue  # A value the column already holds is a value, not a name.
        return index
    return None


def _fill_down(table: Table) -> None:
    """Read the blank label cells of a grouped export as the label above.

    "Bio | Salary | 100" then " | Travel | 50": the sheet writes each label
    once, on the first row of its group. Only the leftmost columns, only when
    every label in the column appears once (a column that repeats its labels
    writes them on every row, so its blanks are blanks), and only when each
    blank row holds other data.
    """
    data = table.data_indexes()
    if len(data) < 2:
        return
    for column in range(min(2, len(table.columns))):
        cells = table.values(column)
        blanks = [i for i in data if cells[i].kind == "blank" and not cells[i].text]
        labelled = [i for i in data if cells[i].kind != "blank"]
        if not blanks or not labelled or labelled[0] != data[0] or any(cells[i].kind != "text" for i in labelled):
            return
        labels = [cells[i].text.casefold() for i in labelled]
        if len(set(labels)) < len(labels):
            return
        if column + 1 >= len(table.columns) or any(not table.grid[i][column + 1].strip() for i in blanks):
            return  # The rows under a label carry on in the next column; a ragged or side-by-side sheet does not.
        current = ""
        for index in data:
            if cells[index].kind != "blank":
                current = table.grid[index][column]
            elif index in set(blanks):
                table.grid[index] = [*table.grid[index]]
                table.grid[index][column] = current
        table._values.pop(column, None)
        table._codes.pop(column, None)
        name = _clip(table.columns[column], 40)
        table.assumptions.append(
            f"{_plural(len(blanks), 'blank cell')} in {name} read as the label above "
            f"{'it' if len(blanks) == 1 else 'them'}: the sheet writes each {name} once, on the first row of its "
            f"group (e.g. row {table.row_numbers[blanks[0]]} read as “{_clip(table.grid[blanks[0]][column], 30)}”). "
            "Tell the user this was assumed"
        )


def build_table(document: str, sheet: str, rows: list[list[str]], *, hidden: bool = False,
                truncated: bool = False, extension: str = "", assumptions: Iterable[str] = (),
                hidden_rows: str = "", hidden_columns: str = "", aligned: bool = False) -> Table | None:
    """One sheet's rows as a table. ``aligned`` says every row of the source
    has one cell per column (a pipe table), so a row of another length is a
    cell that broke the layout, not a short row."""
    expected = len(rows[0]) if rows else 0
    numbered = [(position, row) for position, row in enumerate(rows, start=1)
                if any(parse_cell(c).kind != "blank" for c in row)]
    if truncated and aligned and numbered and len(numbered[-1][1]) < expected:
        numbered.pop()  # The cut fell inside the last row.
    if not numbered:
        return None
    misaligned = [position for position, row in numbered if aligned and len(row) != expected]
    rows = [row for _position, row in numbered]
    width = max(len(row) for row in rows)
    rows = [row + [""] * (width - len(row)) for row in rows]
    args: dict[str, Any] = dict(
        document=document, sheet=sheet, hidden=hidden, truncated=truncated, extension=extension,
        assumptions=list(assumptions), hidden_rows=hidden_rows, hidden_columns=hidden_columns, misaligned=misaligned,
    )
    return _assemble(rows, None, args)


def with_header_row(table: Table, header_row: int | None) -> Table:
    """The same sheet read with the header on *header_row* (as numbered in
    results; 0 for a sheet with no header row). None changes nothing."""
    if header_row is None or not table.source:
        return table
    if header_row < 0 or header_row >= len(table.source):
        raise TableError(
            f"header_row {header_row} is outside sheet “{table.sheet}”, which has {len(table.source):,} rows.",
            hint="Give the number of the row that holds the column names, or 0 if the sheet has none.",
        )
    return _assemble(table.source, header_row, table.source_args)


def _assemble(rows: list[list[str]], forced: int | None, args: dict[str, Any]) -> Table:
    width = len(rows[0])
    doubt = ""
    if forced is None:
        header_index, data_start, doubt = _find_header(rows)
    elif forced == 0:
        header_index, data_start = None, 0
    else:
        header_index, data_start = forced - 1, forced
    title_rows = [
        _clip(" | ".join(dict.fromkeys(c for c in row if parse_cell(c).kind != "blank")), 200)
        for row in rows[:data_start if header_index is None else header_index]
    ]
    second: list[str] | None = None
    if header_index is None:
        columns, _notes = _column_names([], None, width)
        notes: list[str] = []
    else:
        header = rows[header_index]
        head_cells = [parse_cell(c) for c in header]
        grouped = any(c.kind == "blank" for c in head_cells) or len(
            {c.text.casefold() for c in head_cells if c.kind != "blank"}
        ) < sum(1 for c in head_cells if c.kind != "blank")
        if grouped and header_index + 2 < len(rows):
            # A header in two rows: a merged group name over the column names.
            below = [parse_cell(c) for c in rows[header_index + 1]]
            below_filled = [c for c in below if c.kind != "blank"]
            after = [parse_cell(c) for c in rows[header_index + 2]]
            if (
                len(below_filled) >= max(2, math.ceil(width * 0.6))
                and all(c.kind == "text" for c in below_filled)
                and any(c.kind in ("number", "date") for c in after)
            ):
                second = rows[header_index + 1]
                data_start = header_index + 2
        columns, notes = _column_names(header, second, width)
    grid = rows[data_start:]
    assumptions = list(args["assumptions"])
    if forced is not None:
        assumptions.append(
            "the header row was set by header_row" if forced else "read with no header row, as header_row=0 asked"
        )
    if header_index is not None and second is None:
        # A header printed again further down (a page break in an export) is not a row of data.
        names = [norm(c) for c in header]
        first = header[0].strip().casefold()
        again = [i for i, row in enumerate(grid)
                 if row[0].strip().casefold() == first and [norm(c) for c in row] == names]
        if again:
            listed = ", ".join(str(data_start + 1 + i) for i in again[:5])
            assumptions.append(
                f"{_plural(len(again), 'row')} that {'repeats' if len(again) == 1 else 'repeat'} the header "
                f"(row {listed}) left out"
            )
    else:
        again = []
    dropped = set(again)
    numbers = [n for i, n in enumerate(range(data_start + 1, data_start + 1 + len(grid))) if i not in dropped]
    grid = [row for i, row in enumerate(grid) if i not in dropped] if dropped else grid
    next_table: tuple[int, str] | None = None
    split = _second_table(grid) if forced is None else None
    if split is not None:
        names_row = [c.strip() for c in grid[split] if c.strip()]
        next_table = (numbers[split], ", ".join(_clip(c, 30) for c in names_row[:6]))
        end = split
        while end > 1 and sum(1 for c in grid[end - 1] if parse_cell(c).kind != "blank") == 1 \
                and all(parse_cell(c).kind in ("text", "blank") for c in grid[end - 1]):
            end -= 1  # A title line over the second table.
        left_out = len(grid) - end
        assumptions.append(
            f"A SECOND TABLE appears to start at row {next_table[0]} ({next_table[1]}): this figure covers only "
            f"the rows above it, and rows {numbers[end]}–{numbers[-1]} ({_plural(left_out, 'row')}) are NOT "
            f"included. To compute over the second table call again with header_row={next_table[0]}; if row "
            f"{next_table[0]} is an ordinary row of this table, call again with "
            f"header_row={0 if header_index is None else header_index + 1}. Tell the user"
        )
        grid, numbers = grid[:end], numbers[:end]
    # A column with no header and no cell is the tail of a wider title line.
    while len(columns) > 1 and re.fullmatch(r"Column \d+", columns[-1]) and not any(row[-1].strip() for row in grid):
        columns.pop()
        grid = [row[:-1] for row in grid]
        notes = [n for n in notes if not n.startswith(f"column {len(columns) + 1} ")]
    table = Table(
        document=args["document"], sheet=args["sheet"], columns=columns, grid=grid,
        row_numbers=numbers,
        header_row=None if header_index is None else header_index + 1,
        header_rows=2 if second is not None else 1,
        title_rows=title_rows, renamed=notes, hidden=args["hidden"], truncated=args["truncated"],
        extension=args["extension"], assumptions=assumptions, hidden_rows=args["hidden_rows"],
        hidden_columns=args["hidden_columns"], misaligned=args["misaligned"],
        header_doubt=doubt, next_table=next_table, source=rows, source_args=args,
    )
    _find_totals(table)
    _fill_down(table)
    return table


def parse_tables(text: str, *, document: str = "", extension: str = "") -> list[Table]:
    """Every table in a spreadsheet's stored text.

    ``extension`` picks the format where the text alone can't: a CSV has no
    pipe tables. Chart sheets and empty sheets have no table and are skipped.
    """
    text = text or ""
    truncated = TRUNCATION_MARKER in text
    if truncated:
        text = text.replace(TRUNCATION_MARKER, "")
    extension = extension.lower().lstrip(".")
    tables: list[Table] = []
    sections = _pipe_sections(text) if extension not in ("csv", "tsv") else []
    if sections:
        for section in sections:
            table = build_table(
                document, section.name, section.rows, hidden=section.hidden, truncated=truncated,
                extension=extension, hidden_rows=section.hidden_rows, hidden_columns=section.hidden_columns,
                aligned=True,
            )
            if table:
                tables.append(table)
        return tables
    if extension in ("csv", "tsv"):
        rows, notes = _csv_rows(text.strip("\n"), extension)
        if truncated and rows:
            rows = rows[:-1]  # The cut can fall mid-row.
        table = build_table(document, "Sheet1", rows, truncated=truncated, extension=extension, assumptions=notes)
        if table:
            tables.append(table)
    return tables


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------


def plain(value: Decimal) -> str:
    """Digits only, for use in a later ``calculate`` step: 1234.5."""
    if value == value.to_integral_value():
        return str(int(value))
    return f"{value.normalize():f}"


def shown(value: Decimal, unit: str = "") -> str:
    """Grouped, with the column's unit: $1,234.50, 12.5%, 1,255,000."""
    if unit in ("$", "€", "£"):
        body = f"{abs(value):,.0f}" if value == value.to_integral_value() else f"{abs(value):,.2f}"
        return f"{'-' if value < 0 else ''}{unit}{body}"
    body = f"{int(value):,}" if value == value.to_integral_value() else f"{value.normalize():,f}"
    return body + ("%" if unit == "%" else "")


def _rounded(value: Decimal, unit: str) -> Decimal:
    """A mean, to cents for money and six places otherwise."""
    if value == value.to_integral_value():
        return value
    with localcontext() as ctx:
        ctx.prec = 60
        return value.quantize(Decimal("0.01") if unit in ("$", "€", "£") else Decimal("1e-6"),
                              rounding=ROUND_HALF_UP).normalize()


# ---------------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------------

_OPS = {
    "=": "eq", "==": "eq", "eq": "eq", "equals": "eq", "is": "eq",
    "!=": "ne", "<>": "ne", "ne": "ne", "not_equals": "ne",
    ">": "gt", "gt": "gt", ">=": "gte", "gte": "gte", "ge": "gte",
    "<": "lt", "lt": "lt", "<=": "lte", "lte": "lte", "le": "lte",
    "contains": "contains", "is_blank": "blank", "blank": "blank",
    "not_blank": "not_blank", "is_not_blank": "not_blank",
}
_OP_WORDS = {"eq": "=", "ne": "≠", "gt": ">", "gte": "≥", "lt": "<", "lte": "≤", "contains": "contains"}


@dataclass(frozen=True)
class Filter:
    column: str
    op: str = "="
    value: str = ""


def _compare(cell: Value, op: str, wanted: Value, as_text: bool = False) -> bool | None:
    """Whether *cell* passes; None when the two can't be compared (text against a number)."""
    if op == "blank":
        return cell.kind == "blank"
    if op == "not_blank":
        return cell.kind != "blank"
    if op == "contains":
        return wanted.text.casefold() in cell.text.casefold()
    both_dates = cell.kind == "date" and wanted.kind == "date"
    # ISO dates order as text; compare on the length both have, so a day
    # matches every time of that day.
    size = min(len(cell.iso), len(wanted.iso))
    if op in ("eq", "ne"):
        if cell.kind == "blank":
            same = not wanted.text
        elif cell.kind == "number" and wanted.kind == "number" and not as_text:
            same = cell.number == wanted.number
        elif both_dates:
            same = cell.iso[:size] == wanted.iso[:size]
        else:
            same = norm(cell.text) == norm(wanted.text)
        return same if op == "eq" else not same
    if cell.kind == "blank":
        return False
    left: Any
    right: Any
    if cell.kind == "number" and wanted.kind == "number":
        left, right = cell.number, wanted.number
    elif both_dates:
        left, right = cell.iso[:size], wanted.iso[:size]
    else:
        return None
    return bool({"gt": left > right, "gte": left >= right, "lt": left < right, "lte": left <= right}[op])


def _select(table: Table, filters: Iterable[Filter], include_total_rows: bool) -> tuple[list[int], list[str], list[str]]:
    """The rows the filters keep, the filters in words, and notes on what was
    assumed. A total row a filter names by its label is kept: the request is
    for that row."""
    filters = list(filters)
    resolved: list[tuple[Filter, str, int, Value]] = []
    for item in filters:
        op = _OPS.get(item.op.strip().lower())
        if op is None:
            raise TableError(f"Unknown filter operator “{_clip(item.op, 20)}”.",
                             hint="Use =, !=, >, >=, <, <=, contains, is_blank or not_blank.")
        wanted = parse_cell(item.value)
        if op in ("gt", "gte", "lt", "lte") and wanted.kind not in ("number", "date"):
            raise TableError(
                f"“{_clip(item.value, 30)}” is not a number or a date, so {_clip(item.column, 40)} "
                f"{_OP_WORDS[op]} {_clip(item.value, 30)} can't be evaluated.",
                hint="Ordering filters (>, >=, <, <=) compare numbers and dates (YYYY-MM-DD). For text use = or contains.",
            )
        resolved.append((item, op, table.column_index(item.column), wanted))
    indexes = table.data_indexes(include_total_rows)
    notes: list[str] = []
    if not include_total_rows and table.totals:
        named = sorted(
            index for index, total in table.totals.items()
            if any(
                column == total.column and op in ("eq", "contains") and wanted.text
                and _compare(table.values(column)[index], op, wanted, True)
                for _item, op, column, wanted in resolved
            )
        )
        if named:
            indexes = sorted({*indexes, *named})
            listed = ", ".join(f"row {table.totals[i].row} “{table.totals[i].label}”" for i in named[:_EXAMPLES])
            notes.append(f"{listed} is normally left out as a total row and is included here because the filter names it")
    described: list[str] = []
    for item, op, column, wanted in resolved:
        values = table.values(column)
        as_text = table.as_text(column)
        kept: list[int] = []
        incomparable = 0
        for index in indexes:
            verdict = _compare(values[index], op, wanted, as_text)
            if verdict is None:
                incomparable += 1
            elif verdict:
                kept.append(index)
        name = _clip(table.columns[column], MAX_NAME_CHARS)
        described.append(
            f"{name} is blank" if op == "blank" else f"{name} is not blank" if op == "not_blank"
            else f"{name} {_OP_WORDS[op]} {_clip(item.value, 40)}"
        )
        if incomparable:
            notes.append(
                f"{_plural(incomparable, 'row')} left out of “{described[-1]}”: the cell is not a "
                f"{'date' if wanted.kind == 'date' else 'number'}"
            )
        if wanted.kind == "date" and op not in ("blank", "not_blank", "contains"):
            if column in table.date_notes:
                notes.append(table.date_notes[column])
            if len(wanted.iso) == 10 and any(values[i].kind == "date" and len(values[i].iso) > 10 for i in indexes):
                notes.append(
                    f"{name} holds times of day and {item.value} names a day, so the comparison is by day: a time "
                    f"on {item.value} is equal to it, not after it"
                )
        if wanted.kind == "number" and op not in ("blank", "not_blank", "contains"):
            unit, _mixed = _column_unit(values, indexes)
            sample = next((values[i].text for i in indexes if values[i].kind == "number"), "")
            if unit == "%" and wanted.unit != "%":
                notes.append(
                    f"{name} holds percentages (e.g. {sample}), so {item.value} was compared as {item.value}%, "
                    f"not as a fraction: for 20% pass 20"
                )
            elif wanted.unit == "%" and unit != "%" and sample:
                notes.append(
                    f"{name} holds plain numbers (e.g. {sample}), so {item.value} was compared as "
                    f"{plain(wanted.number or Decimal(0))}; if the cells are fractions pass the fraction"
                )
        indexes = kept
    return indexes, described, notes


# ---------------------------------------------------------------------------
# Operations
# ---------------------------------------------------------------------------


def _column_unit(values: list[Value], indexes: list[int]) -> tuple[str, bool]:
    """The unit most numeric cells carry, and whether the column mixes units."""
    units: dict[str, int] = {}
    for index in indexes:
        if values[index].kind == "number":
            units[values[index].unit] = units.get(values[index].unit, 0) + 1
    marked = {unit: count for unit, count in units.items() if unit}
    if not marked:
        return "", False
    unit = max(marked, key=lambda u: marked[u])
    return unit, len(marked) > 1


def _listed(rows: list[TotalRow]) -> str:
    names = ", ".join(f"row {t.row} “{_clip(t.label, 40)}”" for t in rows[:_EXAMPLES])
    return names + (f" and {len(rows) - _EXAMPLES} more" if len(rows) > _EXAMPLES else "")


def _total_rows_note(table: Table, include: bool, used: set[int]) -> tuple[list[dict[str, Any]], list[str]]:
    """What was done with rows that read like totals, as sentences the model
    is to pass on: leaving a row out is an assumption about the sheet."""
    notes: list[str] = []
    listed = [{"row": t.row, "label": _clip(t.label, 40), "basis": "adds up" if t.confirmed else "label only"}
              for t in table.totals.values()]
    if table.totals and include:
        notes.append(
            f"{_plural(len(table.totals), 'total row')} INCLUDED as data because include_total_rows is set "
            f"({_listed(list(table.totals.values()))})"
        )
    elif table.totals:
        out = [t for i, t in table.totals.items() if i not in used]
        confirmed = [t for t in out if t.confirmed]
        assumed = [t for t in out if not t.confirmed]
        if confirmed:
            notes.append(
                f"{_plural(len(confirmed), 'row')} left out on the reading that "
                f"{'it is a total or summary row' if len(confirmed) == 1 else 'they are total or summary rows'}, "
                f"so nothing is counted twice ({_listed(confirmed)}: the numbers match what the rows above give, "
                "which an ordinary row could also do). Tell the user these rows were left out"
            )
        if assumed:
            notes.append(
                f"{_plural(len(assumed), 'row')} left out on the ASSUMPTION that the label means a total row "
                f"({_listed(assumed)}): the numbers could not be checked against the rows above. Tell the user; "
                "if it is a real category, pass include_total_rows"
            )
    possible = [t for i, t in table.possible_totals.items()]
    if possible:
        labels = {t.label.casefold() for t in possible}
        notes.append(
            f"{_plural(len(possible), 'row')} COUNTED as data although the label reads like a total "
            f"({_listed(possible)}): "
            + ("the label repeats like an ordinary category" if len(labels) < len(possible) and len(possible) >= 3
               else "the numbers do not equal the sum of the rows above")
            + ". If these are totals the figure counts them twice: say so, or filter them out"
        )
    return listed, notes


_THREE_DECIMALS = re.compile(r"^[^\d]{0,4}\d{1,3}\.\d{3}[^\d]{0,4}$")


def _statistic(function: str, table: Table, column: int | None, indexes: list[int]) -> dict[str, Any]:
    """One statistic over *indexes*: its Decimal ``number`` (None when there is
    nothing to compute), display fields, and what was skipped."""
    if column is None:
        return {"number": Decimal(len(indexes)), "unit": "", "rows": len(indexes)}
    values = table.values(column)
    cells = [values[i] for i in indexes]
    blank = sum(1 for c in cells if c.kind == "blank")
    out: dict[str, Any] = {"rows": len(indexes), "blank": blank, "unit": "",
                           "marked_blank": sum(1 for c in cells if c.kind == "blank" and c.text)}
    if function == "count":
        out["number"] = Decimal(len(cells) - blank)
        return out
    if function == "count_distinct":
        as_text = table.as_text(column)
        keys: dict[Any, set[str]] = {}
        for cell in cells:
            if cell.kind == "blank":
                continue
            key: Any = cell.number if cell.kind == "number" and not as_text else re.sub(r"\s+", " ", cell.text)
            keys.setdefault(key, set()).add(cell.text)
        out["number"] = Decimal(len(keys))
        texts = [k for k in keys if isinstance(k, str)]
        out["case_variants"] = len(texts) - len({k.casefold() for k in texts})
        respelled = [sorted(spellings) for spellings in keys.values() if len(spellings) > 1]
        out["respelled"] = len(respelled)
        out["respelled_example"] = " / ".join(respelled[0][:3]) if respelled else ""
        out["as_text"] = as_text and any(c.kind == "number" for c in cells)
        return out
    dated = sum(1 for c in cells if c.kind == "date")
    kind = "date" if function in ("min", "max") and dated > sum(1 for c in cells if c.kind == "number") else "number"
    used = [c for c in cells if c.kind == kind]
    skipped = [c for c in cells if c.kind not in ("blank", kind)]
    out["used"] = len(used)
    out["skipped"] = len(skipped)
    out["skipped_examples"] = list(dict.fromkeys(_clip(c.text, 30) for c in skipped))[:_EXAMPLES]
    if not used:
        out["number"] = None
        return out
    if kind == "date":
        found = min(used, key=lambda c: c.iso) if function == "min" else max(used, key=lambda c: c.iso)
        out["date"], out["date_key"] = found.text, found.iso
        out["number"] = None
        return out
    unit, mixed = _column_unit(values, indexes)
    out["unit"], out["mixed_units"] = unit, mixed
    numbers = [c.number for c in used if c.number is not None]
    if table.extension in ("csv", "tsv", "xls"):
        three = [c for c in used if _THREE_DECIMALS.match(c.text)]
        fractions = [c for c in used if "." in c.text]
        if three and len(three) == len(fractions):
            # Every decimal in the column has exactly three places: "1.000" may be a thousand.
            out["thousands"], out["thousands_example"] = len(three), three[0].text
    out["approx"] = sum(1 for c in used if c.approx)
    out["approx_example"] = next((c.text for c in used if c.approx), "")
    exponents = [n.as_tuple().exponent for n in numbers]
    out["at_limit"] = sum(1 for e in exponents if e == -4) if table.extension in ("xlsx", "xlsm") else 0
    out["all_zero"] = table.extension in ("xlsx", "xlsm") and len(numbers) > 1 and not any(numbers)
    with localcontext() as ctx:
        ctx.prec = 60
        if function == "sum":
            out["number"] = sum(numbers, Decimal(0))
        elif function == "mean":
            out["number"] = _rounded(sum(numbers, Decimal(0)) / Decimal(len(numbers)), unit)
        else:
            out["number"] = min(numbers) if function == "min" else max(numbers)
    return out


def _stat_fields(stat: dict[str, Any]) -> dict[str, Any]:
    fields: dict[str, Any] = {"rows": stat["rows"]}
    if stat.get("date"):
        fields["result"] = fields["value"] = stat["date"]
    elif stat.get("number") is not None:
        fields["result"] = shown(stat["number"], stat.get("unit", ""))
        fields["value"] = plain(stat["number"])
    else:
        fields["result"] = None
    if stat.get("blank"):
        fields["blank_cells"] = stat["blank"]
    if stat.get("skipped"):
        fields["non_numeric_cells"] = stat["skipped"]
    return fields


def _skips(stat: dict[str, Any], kind_word: str = "a number") -> list[str]:
    parts: list[str] = []
    if stat.get("blank"):
        marked = stat.get("marked_blank") or 0
        parts.append(
            f"{_plural(stat['blank'], 'blank cell')} skipped"
            + (f" ({marked} of them written as n/a, “-” or similar: counted as blank, not as zero)" if marked else "")
        )
    if stat.get("skipped"):
        examples = ", ".join(f"“{e}”" for e in stat.get("skipped_examples", []))
        parts.append(f"{_plural(stat['skipped'], 'cell')} skipped as not {kind_word} (e.g. {examples})")
    return parts


def _precision(stat: dict[str, Any], table: Table) -> list[str]:
    """Where the stored values are themselves rounded, so "exact" would overstate."""
    notes: list[str] = []
    if stat.get("approx"):
        notes.append(
            f"{_plural(stat['approx'], 'cell')} stored in scientific notation (e.g. {stat['approx_example']}), which "
            "keeps about seven digits: this figure is APPROXIMATE. Say so"
        )
    if stat.get("thousands"):
        example = stat["thousands_example"]
        notes.append(
            f"AMBIGUOUS NUMBERS: {_plural(stat['thousands'], 'value')} like “{example}” were read with the dot as a "
            "decimal point; if this file writes thousands with a dot they are 1,000 times larger and this figure "
            "is wrong. Ask the user which it is before using it"
        )
    if stat.get("at_limit"):
        notes.append(
            f"{_plural(stat['at_limit'], 'value')} {'sits' if stat['at_limit'] == 1 else 'sit'} at the 4 decimal "
            "places this file's text keeps and may have been rounded: the figure is right for the values as "
            "stored and may differ from the workbook from the fifth decimal place on. Say so if that matters"
        )
    if stat.get("all_zero"):
        notes.append(
            "every value in this column is stored as 0; this file's text keeps 4 decimal places, so numbers "
            "smaller than 0.00005 read as 0 and the real figure may not be zero. Say so"
        )
    return notes


def _precision_field(table: Table) -> str | None:
    if table.extension in ("xlsx", "xlsm"):
        return "computed from the values as stored; an .xlsx decimal is stored to 4 places"
    if table.extension == "xls":
        return "computed from the values as stored; the .xls reader can round long numbers to about 7 digits"
    return None


def _sheet_notes(table: Table) -> list[str]:
    """How the sheet was read, and what in it the user may not see on screen."""
    notes = [_reading(table), *table.assumptions]
    if table.renamed:
        notes.append("; ".join(table.renamed[:3]) + (f" (+{len(table.renamed) - 3} more)" if len(table.renamed) > 3 else ""))
    hidden: list[str] = []
    if table.hidden:
        hidden.append("this sheet is hidden in the workbook")
    if table.hidden_rows:
        hidden.append(f"rows {_clip(table.hidden_rows, 60)} are hidden in the workbook")
    if table.hidden_columns:
        hidden.append(f"columns {_clip(table.hidden_columns, 60)} are hidden in the workbook")
    if hidden:
        notes.append("; ".join(hidden) + ": hidden cells ARE included in this figure. Say so")
    if table.truncated:
        notes.append(_TRUNCATED_NOTE)
    return notes


def _refuse_misaligned(table: Table) -> None:
    if table.misaligned:
        rows = ", ".join(str(r) for r in table.misaligned[:8]) + ("…" if len(table.misaligned) > 8 else "")
        raise TableError(
            f"Sheet “{table.sheet}” can't be computed reliably: {_plural(len(table.misaligned), 'row')} "
            f"({rows}) {'has' if len(table.misaligned) == 1 else 'have'} a different number of cells from the "
            "header, so values sit under the wrong columns (usually a “|” inside a cell of an .xls file).",
            hint="Tell the user, and ask for the file saved as .xlsx or .csv. Do not total this sheet by reading it.",
        )


def _label_columns(table: Table, exclude: set[int]) -> list[int]:
    return [i for i in range(len(table.columns)) if i not in exclude and table.column_type(i) in ("text", "mixed")]


def _where_rows(table: Table, column: int, indexes: list[int], target: Decimal) -> list[dict[str, Any]]:
    """The rows holding *target* in *column*, with their labels: a minimum or
    maximum is only useful with the row it belongs to."""
    values = table.values(column)
    labels = _label_columns(table, {column})[:3]
    rows = []
    for index in indexes:
        if values[index].kind == "number" and values[index].number == target:
            rows.append({
                "row": table.row_numbers[index],
                **{_clip(table.columns[c], MAX_NAME_CHARS): _clip(table.grid[index][c])
                   for c in labels if table.grid[index][c].strip()},
            })
    return rows


def aggregate(
    table: Table,
    function: str,
    column: str | None = None,
    *,
    group_by: str | None = None,
    filters: Iterable[Filter] = (),
    include_total_rows: bool = False,
    limit: int | None = None,
    ascending: bool = False,
) -> dict[str, Any]:
    """sum / count / count_distinct / mean / min / max of a column over every row.

    With ``group_by``, one result per value of that column, ranked by result.
    """
    function = (function or "").strip().lower().replace(" ", "_").replace("average", "mean").replace("avg", "mean")
    if function == "distinct":
        function = "count_distinct"
    if function not in FUNCTIONS:
        raise TableError(f"Unknown function “{_clip(function, 20)}”.", hint="Use one of: " + ", ".join(FUNCTIONS) + ".")
    _refuse_misaligned(table)
    column_index = table.column_index(column) if column else None
    if column_index is None and function != "count":
        raise TableError(f"{function} needs a column.", hint="Columns: " + _names(table.columns, 40))
    filters = list(filters)
    indexes, where, notes = _select(table, filters, include_total_rows)
    total_rows, total_notes = _total_rows_note(table, include_total_rows, set(indexes))
    column_name = _clip(table.columns[column_index], MAX_NAME_CHARS) if column_index is not None else None
    what = f"{function.replace('_', ' ')} of {column_name}" if column_name else "count of rows"
    result: dict[str, Any] = {
        "operation": "aggregate", "document": table.document, "sheet": table.sheet,
        "function": function, "column": column_name,
    }
    if where:
        result["where"] = where

    def no_numbers(stat: dict[str, Any]) -> None:
        if function in ("sum", "mean", "min", "max") and stat.get("number") is None and not stat.get("date") \
                and column_index is not None and stat["rows"]:
            numeric = [c for i, c in enumerate(table.columns) if table.column_type(i) == "number"]
            raise TableError(
                f"Column “{column_name}” has no numbers in the {_plural(stat['rows'], 'row')} covered, "
                f"so there is nothing to {function}.",
                hint=("Numeric columns: " + _names(numeric, 40) + "." if numeric
                      else "This sheet has no numeric column; use count or count_distinct."),
            )

    tail: list[str] = []
    if group_by:
        group_index = table.column_index(group_by)
        group_values = table.values(group_index)
        group_name = _clip(table.columns[group_index], MAX_NAME_CHARS)
        buckets: dict[str, list[int]] = {}
        names: dict[str, str] = {}
        for index in indexes:
            cell = group_values[index]
            key = "" if cell.kind == "blank" else re.sub(r"\s+", " ", cell.text)
            buckets.setdefault(key, []).append(index)
            names.setdefault(key, key or "(blank)")
        if group_index in table.date_notes:
            tail.append(table.date_notes[group_index])
        overall = _statistic(function, table, column_index, indexes)
        no_numbers(overall)
        stats = {key: _statistic(function, table, column_index, rows) for key, rows in buckets.items()}

        def order(key: str) -> tuple[int, Any]:
            stat = stats[key]
            if stat.get("date"):
                return (0, stat["date_key"])
            return (0, stat["number"]) if stat.get("number") is not None else (1, 0)

        ranked = [k for k in stats if order(k)[0] == 0]
        ranked.sort(key=lambda k: order(k)[1], reverse=not ascending)
        ordered = ranked + [k for k in stats if order(k)[0] == 1]
        groups: list[dict[str, Any]] = []
        rank = 0
        previous: Any = object()
        for position, key in enumerate(ordered, start=1):
            current = order(key)
            if current != previous:
                rank = position
            previous = current
            groups.append({"rank": rank, "group": _clip(names[key]), **_stat_fields(stats[key])})
        tied = {g["rank"] for g in groups if sum(1 for o in groups if o["rank"] == g["rank"]) > 1}
        for group in groups:
            if group["rank"] in tied:
                group["tied"] = True
        cap = max(1, min(limit if limit and limit > 0 else MAX_GROUPS, MAX_GROUPS))
        result["group_by"] = group_name
        result["ranked"] = "lowest first" if ascending else "highest first"
        result["groups"] = groups[:cap]
        result["group_count"] = len(groups)
        if len(groups) > cap:
            result["groups_omitted"] = len(groups) - cap
            tail.append(f"showing the first {cap} of {len(groups):,} groups, {result['ranked']}")
            cut_ties = sum(1 for g in groups[cap:] if g["rank"] == groups[cap - 1]["rank"])
            if cut_ties:
                result["tied_at_cutoff"] = cut_ties
                tail.append(
                    f"{_plural(cut_ties, 'more group')} tie{'s' if cut_ties == 1 else ''} with the last group shown "
                    "and would be listed with it: say so, or raise limit"
                )
        result["overall"] = _stat_fields(overall)
        what += f" by {group_name}"
        lowered: dict[str, list[str]] = {}
        for key in buckets:
            lowered.setdefault(key.casefold(), []).append(key)
        variants = [v for v in lowered.values() if len(v) > 1]
        if variants:
            tail.append("some groups differ only in capitals and are kept apart: "
                        + "; ".join(" / ".join(_clip(x, 30) for x in v) for v in variants[:_EXAMPLES]))
        if "" in buckets and len(buckets) > 1:
            tail.append(
                f"{_plural(len(buckets['']), 'row')} with a blank {group_name} grouped as (blank); if the "
                "sheet writes a label once and leaves it blank on the rows under it, those rows belong to the "
                "label above: say so"
            )
        description = f"{what} over {_plural(len(indexes), 'row')} in {_plural(len(groups), 'group')}"
        tail = _skips(overall, "a number") + _precision(overall, table) + tail
        if not include_total_rows and any(i not in indexes for i in table.totals):
            # The other reading: the rows left out as totals counted as rows.
            with_them, _where, _notes = _select(table, filters, True)
            other_buckets: dict[str, list[int]] = {}
            for index in with_them:
                cell = group_values[index]
                other_buckets.setdefault("" if cell.kind == "blank" else re.sub(r"\s+", " ", cell.text), []).append(index)
            other_stats = {k: _statistic(function, table, column_index, rows) for k, rows in other_buckets.items()}
            comparable = {k: v["number"] for k, v in other_stats.items() if v.get("number") is not None}
            other_overall = _statistic(function, table, column_index, with_them)
            if comparable:
                best = (min if ascending else max)(comparable, key=lambda k: comparable[k])
                mine = groups[0] if groups else {}
                differs = other_overall.get("number") != overall.get("number") or (
                    mine.get("group") != _clip(best or "(blank)") or mine.get("value") != plain(comparable[best])
                )
                if differs:
                    result["if_total_rows_were_data"] = {
                        "overall": plain(other_overall["number"]) if other_overall.get("number") is not None else None,
                        "top_group": _clip(best or "(blank)"), "top_value": plain(comparable[best]),
                        "group_count": len(other_stats),
                    }
                    tail.append(
                        f"counting the rows left out as totals as ordinary rows instead, there are "
                        f"{_plural(len(other_stats), 'group')}, the {'lowest' if ascending else 'highest'} is "
                        f"{_clip(best or '(blank)', 40)} ({shown(comparable[best], other_stats[best].get('unit', ''))})"
                        + (f" and the overall figure is {shown(other_overall['number'], other_overall.get('unit', ''))}"
                           if other_overall.get("number") is not None else "")
                        + ": tell the user which reading you used"
                    )
    else:
        stat = _statistic(function, table, column_index, indexes)
        no_numbers(stat)
        if function == "sum" and not indexes:
            stat["number"] = Decimal(0)
            tail.append("no row matched, so the sum is 0")
        if column_index is not None and column_index in table.date_notes and stat.get("date"):
            tail.append(table.date_notes[column_index])
        result.update(_stat_fields(stat))
        description = f"{what} over {_plural(len(indexes), 'row')}"
        if function in ("sum", "mean", "min", "max") and not stat.get("date"):
            description += f" ({_plural(stat.get('used', 0), 'number')})"
        tail = tail + _skips(stat, "a date" if stat.get("date") else "a number") + _precision(stat, table)
        if stat.get("case_variants"):
            tail.append(f"{stat['case_variants']} of the distinct values differ from another only in capitals")
        if stat.get("respelled"):
            tail.append(f"{_plural(stat['respelled'], 'value')} written more than one way and counted once "
                        f"(e.g. {stat['respelled_example']})")
        if stat.get("as_text"):
            tail.append("the column holds identifiers, so values are compared as written (0012 is not 12)")
        if stat.get("mixed_units"):
            tail.append("the column mixes units ($ and %, or more than one currency); check before using this figure")
        if function in ("min", "max") and column_index is not None and stat.get("number") is not None:
            holders = _where_rows(table, column_index, indexes, stat["number"])
            result["found_in"] = holders[:5]
            if len(holders) > 1:
                result["tied_rows"] = len(holders)
                tail.append(f"{len(holders)} rows tie for this value")
        if function == "sum" and column_index is not None and not filters and not include_total_rows \
                and stat.get("number") is not None:
            # The sheet's own grand total, beside the one computed from its rows.
            values = table.values(column_index)
            for index, total in table.totals.items():
                if not total.grand or values[index].kind != "number":
                    continue
                stated = values[index].number or Decimal(0)
                unit = stat.get("unit", "")
                agrees = _close(stated, stat["number"], stat.get("used", 1))
                result["sheet_total_row"] = {
                    "row": total.row, "label": _clip(total.label, 40), "value": plain(stated),
                    "matches_computed_sum": agrees,
                }
                tail.append(
                    f"the sheet's own “{_clip(total.label, 40)}” row states {shown(stated, unit)}, "
                    + ("which matches" if stated == stat["number"]
                       else f"which matches to within rounding (it differs by {shown(abs(stated - stat['number']), unit)})"
                       if agrees else
                       f"which differs from the computed sum by {shown(abs(stated - stat['number']), unit)}")
                )
        left_out = [i for i in table.totals if i not in indexes]
        if not include_total_rows and left_out:
            # The other reading, for every function: leaving a row out on its
            # label is an assumption, even when its numbers match the rows above.
            with_them, _where, _notes = _select(table, filters, True)
            other = _statistic(function, table, column_index, with_them)
            mine_shown = stat.get("date") or stat.get("number")
            other_shown = other.get("date") or other.get("number")
            if other_shown is not None and other_shown != mine_shown:
                result["if_total_rows_were_data"] = other["date"] if other.get("date") else plain(other["number"])
                doubtful = ", ".join(f"“{_clip(table.totals[i].label, 40)}”" for i in left_out[:_EXAMPLES])
                one = len(left_out) == 1
                tail.append(
                    f"if {doubtful} {'is a real line' if one else 'are real lines'} and not "
                    f"{'a total' if one else 'totals'}, the {function.replace('_', ' ')} is "
                    + (other["date"] if other.get("date") else shown(other["number"], other.get("unit", "")))
                    + " instead: tell the user which reading you used"
                )
        if table.possible_totals and not filters and function in ("sum", "count") and stat.get("number") is not None:
            without = [i for i in indexes if i not in table.possible_totals]
            fewer = _statistic(function, table, column_index, without)
            if fewer.get("number") is not None and fewer["number"] != stat["number"]:
                result["if_labelled_rows_were_totals"] = plain(fewer["number"])
                tail.append(
                    f"if the rows labelled like totals are totals, the {function} is "
                    f"{shown(fewer['number'], fewer.get('unit', ''))} instead: tell the user which reading you used"
                )
    if where:
        description += " where " + " and ".join(where)
    if total_rows:
        result["total_rows"] = total_rows[:10]
    if table.truncated:
        result["incomplete"] = True
    precision = _precision_field(table)
    if precision and function in ("sum", "mean", "min", "max"):
        result["precision"] = precision
    result["read_as"] = _reading(table)
    result["description"] = "; ".join([description, *notes, *tail, *total_notes, *_sheet_notes(table)]) + "."
    return result


_TRUNCATED_NOTE = (
    "INCOMPLETE: this attachment was too long to keep whole, so rows past the cut are missing "
    "and this figure covers only the rows read. Say so, and suggest adding the file to the "
    "library (Files) to work over the whole sheet"
)


def sort_rows(
    table: Table,
    column: str,
    *,
    descending: bool = True,
    limit: int | None = None,
    filters: Iterable[Filter] = (),
    columns: Iterable[str] | None = None,
    include_total_rows: bool = False,
) -> dict[str, Any]:
    """Rows ordered by a column, top first, each with its labels."""
    _refuse_misaligned(table)
    column_index = table.column_index(column)
    indexes, where, notes = _select(table, filters, include_total_rows)
    values = table.values(column_index)
    kind = table.column_type(column_index)
    if kind not in ("number", "date", "text"):
        dated = sum(1 for i in indexes if values[i].kind == "date")
        kind = "date" if dated > sum(1 for i in indexes if values[i].kind == "number") else "number"
    usable = [i for i in indexes if values[i].kind == kind]
    blank = sum(1 for i in indexes if values[i].kind == "blank")
    other = [values[i] for i in indexes if values[i].kind not in ("blank", kind)]

    def key(index: int) -> Any:
        if kind == "date":
            return values[index].iso
        return values[index].number if kind == "number" else values[index].text.casefold()

    ordered = sorted(usable, key=key, reverse=descending)
    cap = max(1, min(limit if limit and limit > 0 else DEFAULT_ROWS_RETURNED, MAX_ROWS_RETURNED))
    tail: list[str] = []
    if kind == "date" and column_index in table.date_notes:
        tail.append(table.date_notes[column_index])
    if kind == "text":
        tail.append(
            f"{_clip(table.columns[column_index], 40)} is text, so this order is ALPHABETICAL, not by size or date"
            + (": some cells look like dates or numbers but not enough of them to order by; say so"
               if any(values[i].kind in ("date", "number") for i in indexes) else "")
        )
    wanted_columns = list(columns or [])
    if wanted_columns:
        show = list(dict.fromkeys([column_index, *(table.column_index(c) for c in wanted_columns)]))
        if len(show) > MAX_COLUMNS_PER_ROW:
            tail.append(f"only the first {MAX_COLUMNS_PER_ROW} of the {len(show)} columns asked for are shown; "
                        "ask for fewer columns at a time")
            show = show[:MAX_COLUMNS_PER_ROW]
    else:
        show = list(range(len(table.columns)))
        if len(show) > MAX_COLUMNS_PER_ROW:
            labels = _label_columns(table, {column_index})[: MAX_COLUMNS_PER_ROW - 1]
            show = sorted({*labels, column_index})
            tail.append(f"{len(show)} of {len(table.columns)} columns shown; name others in columns to see them")
    sort_name = _clip(table.columns[column_index], MAX_NAME_CHARS)

    def build(count: int, cell_size: int) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        rank = 0
        previous: Any = object()
        for position, index in enumerate(ordered[:count], start=1):
            if key(index) != previous:
                rank = position
            previous = key(index)
            rows.append({
                "rank": rank, "row": table.row_numbers[index],
                "values": {_clip(table.columns[c], MAX_NAME_CHARS): _clip(table.grid[index][c], cell_size)
                           for c in show if table.grid[index][c].strip()},
            })
        return rows

    rows = build(cap, MAX_CELL_CHARS)
    asked = cap
    while len(json.dumps(rows, ensure_ascii=False)) > MAX_OUTPUT_CHARS * 3 // 4 and cap > 1:
        cap = max(1, cap // 2)
        rows = build(cap, 40)
    if cap < min(asked, len(ordered)):
        tail.append(f"only {cap} rows shown to keep the result small; ask for fewer columns to see more rows")
    result: dict[str, Any] = {
        "operation": "sort", "document": table.document, "sheet": table.sheet,
        "sorted_by": sort_name, "order": "highest first" if descending else "lowest first",
        "rows": rows, "rows_ranked": len(ordered),
    }
    if where:
        result["where"] = where
    if len(ordered) > cap:
        result["rows_omitted"] = len(ordered) - cap
        tied = sum(1 for i in ordered[cap:] if key(i) == key(ordered[cap - 1]))
        if tied:
            result["tied_at_cutoff"] = tied
            tail.append(f"{_plural(tied, 'more row')} tie{'s' if tied == 1 else ''} with the last row shown")
    if blank:
        tail.append(f"{_plural(blank, 'row')} with a blank {sort_name} left out")
    if other:
        examples = ", ".join(f"“{_clip(v.text, 30)}”" for v in other[:_EXAMPLES])
        tail.append(f"{_plural(len(other), 'row')} left out: {sort_name} is not a "
                    f"{'date' if kind == 'date' else 'number' if kind == 'number' else 'text value'} (e.g. {examples})")
    if kind == "number":
        approx = sum(1 for i in usable if values[i].approx)
        if approx:
            tail.append(f"{_plural(approx, 'cell')} stored in scientific notation, which keeps about seven digits: "
                        "the order of close values is APPROXIMATE")
    total_rows, total_notes = _total_rows_note(table, include_total_rows, set(indexes))
    if total_rows:
        result["total_rows"] = total_rows[:10]
    if not include_total_rows and any(i not in indexes for i in table.totals) and kind != "text":
        with_them, _where, _notes = _select(table, filters, True)
        rivals = sorted((i for i in with_them if values[i].kind == kind), key=key, reverse=descending)
        if rivals and ordered and rivals[0] != ordered[0] and rivals[0] in table.totals:
            first = rivals[0]
            result["if_total_rows_were_data"] = {
                "row": table.row_numbers[first], "label": _clip(table.totals[first].label, 40),
                sort_name: _clip(table.grid[first][column_index]),
            }
            tail.append(
                f"if “{_clip(table.totals[first].label, 40)}” (row {table.row_numbers[first]}) is a real line and "
                f"not a total, it comes first with {_clip(table.grid[first][column_index], 30)}: tell the user "
                "which reading you used"
            )
    if table.truncated:
        result["incomplete"] = True
    description = (
        f"{'top' if descending else 'bottom'} {len(rows)} of {_plural(len(ordered), 'row')} by "
        f"{sort_name}, {result['order']}"
    )
    if where:
        description += " where " + " and ".join(where)
    result["read_as"] = _reading(table)
    result["description"] = "; ".join([description, *notes, *tail, *total_notes, *_sheet_notes(table)]) + "."
    return result


def _describe_sheet(table: Table, detail: int) -> dict[str, Any]:
    """One sheet. ``detail`` 2 gives each column's values, 1 its name and
    type, 0 the names only."""
    indexes = table.data_indexes()
    most = MAX_COLUMNS_DESCRIBED if detail == 2 else 30 if detail == 1 else 12
    columns: list[Any] = []
    for index, full_name in enumerate(table.columns[:most]):
        name = _clip(full_name, MAX_NAME_CHARS if detail else 30)
        if detail == 0:
            columns.append(name)
            continue
        kind = table.column_type(index)
        entry: dict[str, Any] = {"name": name, "type": kind}
        if detail == 2:
            values = table.values(index)
            cells = [values[i] for i in indexes]
            filled = [c for c in cells if c.kind != "blank"]
            entry["filled"], entry["blank"] = len(filled), len(cells) - len(filled)
            numbers = [c.number for c in cells if c.kind == "number" and c.number is not None]
            if kind in ("number", "mixed") and numbers:
                unit, _mixed = _column_unit(values, indexes)
                entry["numbers"] = len(numbers)
                entry["min"], entry["max"] = shown(min(numbers), unit), shown(max(numbers), unit)
                if unit:
                    entry["unit"] = unit
            if kind in ("text", "mixed"):
                counts: dict[str, int] = {}
                for cell in filled:
                    if cell.kind == "text":
                        counts[cell.text] = counts.get(cell.text, 0) + 1
                entry["distinct"] = len(counts)
                if 0 < len(counts) <= 12:
                    entry["values"] = {_clip(k, 40): v for k, v in sorted(counts.items(), key=lambda kv: -kv[1])}
                else:
                    entry["examples"] = [_clip(k, 40) for k in list(counts)[:_EXAMPLES]]
            if kind == "date" and filled:
                dates = [c for c in filled if c.kind == "date"]
                entry["min"] = min(dates, key=lambda c: c.iso).text
                entry["max"] = max(dates, key=lambda c: c.iso).text
        columns.append(entry)
    sheet: dict[str, Any] = {
        "sheet": table.sheet, "header_row": table.header_row, "data_rows": len(indexes), "columns": columns,
        "read_as": _reading(table),
    }
    if len(table.columns) > most:
        sheet["columns_omitted"] = len(table.columns) - most
    if table.misaligned:
        sheet["misaligned_rows"] = table.misaligned[:10]
        sheet["warning"] = ("some rows have a different number of cells from the header, so this sheet "
                            "can't be computed reliably")
    if table.totals:
        sheet["total_rows_left_out"] = [
            {"row": t.row, "label": _clip(t.label, 40), "basis": "adds up" if t.confirmed else "label only"}
            for t in list(table.totals.values())[:10]
        ]
    if table.possible_totals:
        sheet["rows_labelled_like_totals_counted_as_data"] = [
            {"row": t.row, "label": _clip(t.label, 40)} for t in list(table.possible_totals.values())[:10]
        ]
    if table.hidden:
        sheet["hidden"] = True
    if table.hidden_rows:
        sheet["hidden_rows"] = _clip(table.hidden_rows, 60)
    if table.hidden_columns:
        sheet["hidden_columns"] = _clip(table.hidden_columns, 60)
    if table.truncated:
        sheet["incomplete"] = True
    if detail:
        if table.title_rows:
            sheet["rows_above_header"] = [_clip(t, 120) for t in table.title_rows[:5]]
        notes = [*table.assumptions, *table.renamed]
        if notes:
            sheet["notes"] = notes[:10]
    return sheet


def describe(tables: list[Table]) -> dict[str, Any]:
    """Each sheet's header row, columns with their types, and row counts.

    A wide workbook is described in less detail rather than at full length:
    the result says so and how to see one sheet in full.
    """
    out: dict[str, Any] = {}
    for detail in (2, 1, 0):
        out = {
            "operation": "describe",
            "document": tables[0].document if tables else "",
            "sheets": [_describe_sheet(table, detail) for table in tables],
            "note": (
                "Row numbers count the rows as read (blank rows are dropped). data_rows leaves out the "
                "header, anything above it and rows left out as totals. Total rows are left out of every "
                "aggregate unless include_total_rows is set."
            ),
        }
        if detail < 2:
            out["shortened"] = (
                "This workbook is too large to describe in full at once: "
                + ("column values are" if detail == 1 else "column types and values are")
                + " left out. Pass sheet to describe one sheet in full."
            )
        if any(t.truncated for t in tables):
            out["incomplete"] = _TRUNCATED_NOTE + "."
        if len(json.dumps(out, ensure_ascii=False)) <= MAX_OUTPUT_CHARS:
            break
    return out


def pick_table(tables: list[Table], sheet: str | None, columns: Iterable[str | None] = ()) -> Table:
    """The sheet named, or the only one the request can mean."""
    if not tables:
        raise TableError("No table was found in this file.")
    listed = "Sheets: " + ", ".join(f"“{_clip(t.sheet, 40)}”" for t in tables[:30]) + "."
    if sheet:
        wanted = norm(sheet)
        found = [t for t in tables if norm(t.sheet) == wanted]
        if len(found) == 1:
            return found[0]
        cut = any(t.truncated for t in tables) and not found
        raise TableError(
            (f"No sheet named “{_clip(sheet, 40)}” in the part of this file that was kept: the file was cut short "
             "when it was attached, so later sheets are missing." if cut else
             f"No sheet named “{_clip(sheet, 40)}”." if not found
             else f"More than one sheet is named “{_clip(sheet, 40)}”."),
            hint=listed + (" Tell the user the file is INCOMPLETE; adding it to the library (Files) keeps all of it."
                           if cut else ""),
        )
    if len(tables) == 1:
        return tables[0]
    wanted_columns = [c for c in columns if c]
    if wanted_columns:
        candidates = []
        for table in tables:
            try:
                for name in wanted_columns:
                    table.column_index(name)
            except TableError:
                continue
            candidates.append(table)
        if len(candidates) == 1:
            return candidates[0]
    raise TableError("This workbook has more than one table; say which one with sheet.", hint=listed)
