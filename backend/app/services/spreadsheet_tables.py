"""A spreadsheet's text as tables, and exact operations over them.

Feedback (#1291, #1290; a Tableau export of about 400 rows): asked to total a
column, count the rows in each of four categories, or rank the categories,
chat read the grid by eye and drifted. A sum the model builds by copying cells
into ``calculate`` is only as complete as the cells it copied.

This module reads the grid the reader stored (``extract_text_from_xlsx`` writes
each sheet as a pipe table under ``## Sheet``; a CSV is kept as it was) and
answers from every row of it: ``describe``, ``aggregate`` and ``sort_rows``.
Arithmetic is ``Decimal``, so money does not drift, and every result says what
it covered: how many rows, which cells were blank or not numbers, and which
"Total" rows were left out so they are not counted twice.

Pure functions: no database, no model. ``chat_table_tool`` gives them to the
chat agent; ``chat_table_claims`` uses them to check a reply.
"""

from __future__ import annotations

import csv
import io
import math
import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext
from functools import lru_cache
from typing import Any, Iterable

SPREADSHEET_EXTENSIONS = frozenset({"xlsx", "xlsm", "xls", "csv", "tsv"})
#: What ``routers/chat.py`` appends to a chat attachment cut at 50,000 characters.
TRUNCATION_MARKER = "[Content truncated...]"

HEADER_SCAN_ROWS = 30
MAX_GROUPS = 50
MAX_ROWS_RETURNED = 50
DEFAULT_ROWS_RETURNED = 10
MAX_COLUMNS_DESCRIBED = 60
MAX_COLUMNS_PER_ROW = 12
MAX_CELL_CHARS = 80
_EXAMPLES = 3

FUNCTIONS = ("sum", "count", "count_distinct", "mean", "min", "max")

_SEPARATOR = re.compile(r"^:?-{3,}:?$")
_SHEET_HEADING = re.compile(r"^##\s+(.+?)\s*$")
_HIDDEN_NOTE = re.compile(r"^_\(sheet is (\w+)\)_$")
_BLANKS = frozenset({"", "-", "–", "—", "nan", "none", "null", "n/a", "na", "#n/a"})
_NUMBER = re.compile(
    r"^(?P<open>\()?\s*(?P<sign>[-−+])?\s*(?P<currency>[$€£])?\s*(?P<sign2>[-−])?"
    r"(?P<whole>\d{1,3}(?:,\d{3})+|\d+)?(?P<fraction>\.\d+)?(?:[eE](?P<exponent>[-+]?\d{1,3}))?"
    r"\s*(?P<percent>%)?\s*(?P<close>\))?$"
)
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?$")
_UNNAMED = re.compile(r"^unnamed: \d+$", re.I)
# The label of a row that totals other rows: "Total", "Grand Total",
# "Subtotal", "Category A Total", "Totals:".
_TOTAL_LABEL = re.compile(
    r"^(?:grand\s+|overall\s+|report\s+|sub[\s-]?)?totals?\b|\btotals?$|^sum$", re.I,
)
_GRAND_TOTAL = re.compile(r"^(?:grand\s+|overall\s+|report\s+)?totals?$|^sum$", re.I)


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


_BLANK = Value("blank", "")


@lru_cache(maxsize=200_000)
def parse_cell(raw: str) -> Value:
    """One cell as the reader wrote it: a number, an ISO date, text or blank.

    "$1,234.50", "(1,234)", "12.5%" and "1250000" are numbers. A code with a
    leading zero ("00123") stays text: it is an identifier, not a quantity.
    """
    text = re.sub(r"\s+", " ", raw.replace("\u00a0", " ")).strip()
    if text.casefold() in _BLANKS or _UNNAMED.match(text):
        return _BLANK  # "Unnamed: 3" is what the .xls reader writes for an empty header cell.
    match = _NUMBER.match(text)
    if match and (match["whole"] or match["fraction"]) and bool(match["open"]) == bool(match["close"]):
        whole = match["whole"] or "0"
        leading_zero = len(whole) > 1 and whole[0] == "0" and "," not in whole and not match["fraction"]
        if not leading_zero and not (match["sign"] and match["sign2"]):
            digits = whole.replace(",", "") + (match["fraction"] or "")
            try:
                number = Decimal(digits + (f"E{match['exponent']}" if match["exponent"] else ""))
            except InvalidOperation:
                number = None
            if number is not None and number.is_finite():
                if match["open"] or (match["sign"] or match["sign2"] or "") in ("-", "−"):
                    number = -number
                return Value("number", text, number, match["currency"] or ("%" if match["percent"] else ""))
    if _DATE.match(text):
        return Value("date", text)
    return Value("text", text)


def _yearlike(value: Value) -> bool:
    return (
        value.kind == "number" and value.number is not None and not value.unit
        and value.number == value.number.to_integral_value() and 1900 <= value.number <= 2100
    )


def norm(text: str) -> str:
    """A column name, sheet name or cell for matching: case and spacing folded."""
    return re.sub(r"\s+", " ", re.sub(r"[*`_]", "", text)).strip().casefold()


@dataclass
class TotalRow:
    row: int
    label: str
    grand: bool


@dataclass
class Table:
    document: str
    sheet: str
    columns: list[str]
    grid: list[list[str]]  # data rows, one string per column
    row_numbers: list[int]  # each data row's position in the sheet as read
    header_row: int | None = None
    title_rows: list[str] = field(default_factory=list)
    totals: dict[int, TotalRow] = field(default_factory=dict)  # by index into grid
    renamed: list[str] = field(default_factory=list)
    hidden: bool = False
    truncated: bool = False
    _values: dict[int, list[Value]] = field(default_factory=dict, repr=False)

    def values(self, column: int) -> list[Value]:
        if column not in self._values:
            self._values[column] = [parse_cell(row[column]) for row in self.grid]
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

    def column_index(self, name: str) -> int:
        wanted = norm(name)
        exact = [i for i, column in enumerate(self.columns) if norm(column) == wanted]
        if len(exact) == 1:
            return exact[0]
        position = re.fullmatch(r"column (\d+)", wanted)
        if not exact and position and 1 <= int(position.group(1)) <= len(self.columns):
            return int(position.group(1)) - 1
        partial = [i for i, column in enumerate(self.columns) if wanted and wanted in norm(column)]
        if not exact and len(partial) == 1:
            return partial[0]
        raise TableError(
            f"No column named “{name}” in sheet “{self.sheet}”." if not (exact or partial)
            else f"“{name}” matches more than one column in sheet “{self.sheet}”.",
            hint="Columns: " + ", ".join(self.columns[:MAX_COLUMNS_DESCRIBED]),
        )


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


def _unescape(cell: str) -> str:
    return re.sub(r"\\([\\|])", r"\1", cell).strip()


def _pipe_sections(text: str) -> list[tuple[str, bool, list[list[str]]]]:
    """(sheet name, hidden, rows) for each pipe table, named by its ``##`` heading."""
    sections: list[tuple[str, bool, list[list[str]]]] = []
    name, hidden = "", False
    rows: list[list[str]] = []
    seen = 0

    def close() -> None:
        nonlocal rows, seen
        if rows:
            seen += 1
            sections.append((name or f"Table {seen}", hidden, rows))
        rows = []

    for raw_line in [*text.splitlines(), ""]:
        line = raw_line.strip()
        if line.startswith("|") and line.endswith("|") and len(line) > 1:
            cells = [_unescape(c) for c in re.split(r"(?<!\\)\|", line[1:-1])]
            if not all(_SEPARATOR.fullmatch(c) for c in cells):
                rows.append(cells)
            continue
        close()
        heading = _SHEET_HEADING.match(line)
        if heading:
            name, hidden = heading.group(1), False
        elif _HIDDEN_NOTE.match(line):
            hidden = True
    return sections


def _csv_rows(text: str) -> list[list[str]]:
    try:
        dialect: Any = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    try:
        return [[cell.strip() for cell in row] for row in csv.reader(io.StringIO(text), dialect)]
    except csv.Error:
        return []


def _header_index(grid: list[list[str]]) -> int | None:
    """The first row that reads as column names.

    A Tableau or report export puts a title and filter lines above the header.
    Those rows fill one or two cells, or repeat one merged title across the
    row, so the header is the first row of text that fills most of the width
    and names the columns the row under it fills.
    """
    filled_counts = [sum(1 for c in row if parse_cell(c).kind != "blank") for row in grid[:200]]
    width = max(filled_counts, default=0)
    if width == 0:
        return None
    need = 1 if width == 1 else max(2, math.ceil(width * 0.6))
    for index, row in enumerate(grid[:HEADER_SCAN_ROWS]):
        if index + 1 >= len(grid):
            break
        cells = [parse_cell(c) for c in row]
        filled = [c for c in cells if c.kind != "blank"]
        if len(filled) < need:
            continue
        if any(c.kind != "text" and not _yearlike(c) for c in filled):
            continue
        if len({c.text.casefold() for c in filled}) < max(1 if width == 1 else 2, math.ceil(len(filled) / 2)):
            continue  # One merged title, repeated across the row.
        below = [parse_cell(c) for c in grid[index + 1]]
        below_filled = [i for i, c in enumerate(below) if c.kind != "blank"]
        unnamed = [i for i in below_filled if i >= len(cells) or cells[i].kind == "blank"]
        if below_filled and len(unnamed) * 3 > len(below_filled):
            continue  # "Prepared by | Finance" above the real header.
        return index
    return None


def _column_names(header: list[str], second: list[str] | None, width: int) -> tuple[list[str], list[str]]:
    names: list[str] = []
    notes: list[str] = []
    seen: dict[str, int] = {}
    for index in range(width):
        top = parse_cell(header[index]).text if index < len(header) else ""
        if second is not None:
            bottom = parse_cell(second[index]).text if index < len(second) else ""
            top = f"{top} {bottom}".strip() if bottom and norm(bottom) != norm(top) else (top or bottom)
        name = top or f"Column {index + 1}"
        if not top:
            notes.append(f"column {index + 1} has no header; called “{name}”")
        key = norm(name)
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:
            renamed = f"{name} ({seen[key]})"
            notes.append(f"column {index + 1} repeats the header “{name}”; called “{renamed}”")
            name = renamed
        names.append(name)
    return names, notes


def _total_label(row: list[str]) -> str | None:
    """The label of a row that totals others, read from its first text cell."""
    for cell in row:
        value = parse_cell(cell)
        if value.kind == "blank":
            continue
        if value.kind != "text":
            return None
        label = re.sub(r"[*`_:]", "", value.text).strip()
        return label if _TOTAL_LABEL.search(label) else None
    return None


def build_table(document: str, sheet: str, rows: list[list[str]], *, hidden: bool = False,
                truncated: bool = False) -> Table | None:
    rows = [row for row in rows if any(parse_cell(c).kind != "blank" for c in row)]
    if not rows:
        return None
    width = max(len(row) for row in rows)
    rows = [row + [""] * (width - len(row)) for row in rows]
    header_index = _header_index(rows)
    title_rows: list[str] = []
    second: list[str] | None = None
    if header_index is None:
        columns, notes = _column_names([], None, width)
        notes = ["no header row found; columns are numbered"]
        data_start = 0
    else:
        title_rows = [
            " | ".join(dict.fromkeys(c for c in row if parse_cell(c).kind != "blank"))[:200]
            for row in rows[:header_index]
        ]
        header = rows[header_index]
        data_start = header_index + 1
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
    table = Table(
        document=document, sheet=sheet, columns=columns, grid=grid,
        row_numbers=list(range(data_start + 1, data_start + 1 + len(grid))),
        header_row=None if header_index is None else header_index + 1,
        title_rows=title_rows, renamed=notes, hidden=hidden, truncated=truncated,
    )
    for index, row in enumerate(grid):
        joined = " ".join(row[:6]).casefold()
        if "total" not in joined and "sum" not in joined:
            continue
        label = _total_label(row)
        if label:
            table.totals[index] = TotalRow(table.row_numbers[index], label, bool(_GRAND_TOTAL.search(label)))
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
    sections = _pipe_sections(text)
    if sections and extension not in ("csv", "tsv"):
        for name, hidden, rows in sections:
            table = build_table(document, name, rows, hidden=hidden, truncated=truncated)
            if table:
                tables.append(table)
        return tables
    if extension in ("csv", "tsv"):
        rows = _csv_rows(text.strip("\n"))
        if truncated and rows:
            rows = rows[:-1]  # The cut can fall mid-row.
        table = build_table(document, "Sheet1", rows, truncated=truncated)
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


def _clip(text: str) -> str:
    return text if len(text) <= MAX_CELL_CHARS else text[: MAX_CELL_CHARS - 1] + "…"


def _plural(count: int, noun: str) -> str:
    return f"{count:,} {noun}{'' if count == 1 else 's'}"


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


def _compare(cell: Value, op: str, wanted: Value) -> bool | None:
    """Whether *cell* passes; None when the two can't be compared (text against a number)."""
    if op == "blank":
        return cell.kind == "blank"
    if op == "not_blank":
        return cell.kind != "blank"
    if op == "contains":
        return wanted.text.casefold() in cell.text.casefold()
    if op in ("eq", "ne"):
        if cell.kind == "number" and wanted.kind == "number":
            same = cell.number == wanted.number
        else:
            same = norm(cell.text) == norm(wanted.text)
        return same if op == "eq" else not same
    if cell.kind == "blank":
        return False
    left: Any
    right: Any
    if cell.kind == "number" and wanted.kind == "number":
        left, right = cell.number, wanted.number
    elif cell.kind == "date" and wanted.kind == "date":
        # ISO dates order as text; compare on the length both have.
        size = min(len(cell.text), len(wanted.text))
        left, right = cell.text[:size], wanted.text[:size]
    else:
        return None
    return bool({"gt": left > right, "gte": left >= right, "lt": left < right, "lte": left <= right}[op])


def _apply_filters(table: Table, filters: Iterable[Filter], indexes: list[int]) -> tuple[list[int], list[str], list[str]]:
    described: list[str] = []
    notes: list[str] = []
    for item in filters:
        op = _OPS.get(item.op.strip().lower())
        if op is None:
            raise TableError(f"Unknown filter operator “{item.op}”.",
                             hint="Use =, !=, >, >=, <, <=, contains, is_blank or not_blank.")
        column = table.column_index(item.column)
        wanted = parse_cell(item.value)
        values = table.values(column)
        kept: list[int] = []
        incomparable = 0
        for index in indexes:
            verdict = _compare(values[index], op, wanted)
            if verdict is None:
                incomparable += 1
            elif verdict:
                kept.append(index)
        indexes = kept
        name = table.columns[column]
        described.append(
            f"{name} is blank" if op == "blank" else f"{name} is not blank" if op == "not_blank"
            else f"{name} {_OP_WORDS[op]} {item.value}"
        )
        if incomparable:
            notes.append(
                f"{_plural(incomparable, 'row')} left out of “{described[-1]}”: the cell is not a "
                f"{'date' if wanted.kind == 'date' else 'number'}"
            )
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


def _total_rows_note(table: Table, include: bool) -> tuple[list[dict[str, Any]], str]:
    if not table.totals:
        return [], ""
    listed = [{"row": t.row, "label": t.label} for t in table.totals.values()]
    names = ", ".join(f"row {t.row} “{t.label}”" for t in list(table.totals.values())[:_EXAMPLES])
    more = f" and {len(table.totals) - _EXAMPLES} more" if len(table.totals) > _EXAMPLES else ""
    count = _plural(len(table.totals), "total row")
    if include:
        return listed, f"{count} INCLUDED as data because include_total_rows is set ({names}{more})"
    return listed, f"{count} left out so nothing is counted twice ({names}{more})"


def _statistic(function: str, table: Table, column: int | None, indexes: list[int]) -> dict[str, Any]:
    """One statistic over *indexes*: its Decimal ``number`` (None when there is
    nothing to compute), display fields, and what was skipped."""
    if column is None:
        return {"number": Decimal(len(indexes)), "unit": "", "rows": len(indexes)}
    values = table.values(column)
    cells = [values[i] for i in indexes]
    blank = sum(1 for c in cells if c.kind == "blank")
    out: dict[str, Any] = {"rows": len(indexes), "blank": blank, "unit": ""}
    if function == "count":
        out["number"] = Decimal(len(cells) - blank)
        return out
    if function == "count_distinct":
        distinct: set[Any] = set()
        spellings: set[str] = set()
        for cell in cells:
            if cell.kind == "blank":
                continue
            distinct.add(cell.number if cell.kind == "number" else cell.text)
            spellings.add(str(cell.number) if cell.kind == "number" else cell.text.casefold())
        out["number"] = Decimal(len(distinct))
        out["case_variants"] = len(distinct) - len(spellings)
        return out
    kind = "date" if function in ("min", "max") and table.column_type(column) == "date" else "number"
    used = [c for c in cells if c.kind == kind]
    skipped = [c for c in cells if c.kind not in ("blank", kind)]
    out["used"] = len(used)
    out["skipped"] = len(skipped)
    out["skipped_examples"] = list(dict.fromkeys(_clip(c.text) for c in skipped))[:_EXAMPLES]
    if not used:
        out["number"] = None
        return out
    if kind == "date":
        texts = [c.text for c in used]
        out["date"] = min(texts) if function == "min" else max(texts)
        out["number"] = None
        return out
    unit, mixed = _column_unit(values, indexes)
    out["unit"], out["mixed_units"] = unit, mixed
    numbers = [c.number for c in used if c.number is not None]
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
        parts.append(f"{_plural(stat['blank'], 'blank cell')} skipped")
    if stat.get("skipped"):
        examples = ", ".join(f"“{e}”" for e in stat.get("skipped_examples", []))
        parts.append(f"{_plural(stat['skipped'], 'cell')} skipped as not {kind_word} (e.g. {examples})")
    return parts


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
                **{table.columns[c]: _clip(table.grid[index][c]) for c in labels if table.grid[index][c].strip()},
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
    """sum / count / count_distinct / mean / min / max of a column, exactly.

    With ``group_by``, one result per value of that column, ranked by result.
    """
    function = (function or "").strip().lower().replace(" ", "_").replace("average", "mean").replace("avg", "mean")
    if function == "distinct":
        function = "count_distinct"
    if function not in FUNCTIONS:
        raise TableError(f"Unknown function “{function}”.", hint="Use one of: " + ", ".join(FUNCTIONS) + ".")
    column_index = table.column_index(column) if column else None
    if column_index is None and function != "count":
        raise TableError(f"{function} needs a column.", hint="Columns: " + ", ".join(table.columns[:MAX_COLUMNS_DESCRIBED]))
    indexes, where, notes = _apply_filters(table, filters, table.data_indexes(include_total_rows))
    total_rows, total_note = _total_rows_note(table, include_total_rows)
    column_name = table.columns[column_index] if column_index is not None else None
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
                hint=("Numeric columns: " + ", ".join(numeric[:MAX_COLUMNS_DESCRIBED]) + "." if numeric
                      else "This sheet has no numeric column; use count or count_distinct."),
            )

    tail: list[str] = []
    if group_by:
        group_index = table.column_index(group_by)
        group_values = table.values(group_index)
        buckets: dict[str, list[int]] = {}
        names: dict[str, str] = {}
        for index in indexes:
            cell = group_values[index]
            key = "" if cell.kind == "blank" else re.sub(r"\s+", " ", cell.text)
            buckets.setdefault(key, []).append(index)
            names.setdefault(key, key or "(blank)")
        overall = _statistic(function, table, column_index, indexes)
        no_numbers(overall)
        stats = {key: _statistic(function, table, column_index, rows) for key, rows in buckets.items()}

        def order(key: str) -> tuple[int, Any]:
            stat = stats[key]
            if stat.get("date"):
                return (0, stat["date"])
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
        cap = max(1, min(limit or MAX_GROUPS, MAX_GROUPS))
        result["group_by"] = table.columns[group_index]
        result["ranked"] = "lowest first" if ascending else "highest first"
        result["groups"] = groups[:cap]
        result["group_count"] = len(groups)
        if len(groups) > cap:
            result["groups_omitted"] = len(groups) - cap
            tail.append(f"showing the first {cap} of {len(groups):,} groups, {result['ranked']}")
        result["overall"] = _stat_fields(overall)
        what += f" by {table.columns[group_index]}"
        lowered: dict[str, list[str]] = {}
        for key in buckets:
            lowered.setdefault(key.casefold(), []).append(key)
        variants = [v for v in lowered.values() if len(v) > 1]
        if variants:
            tail.append("some groups differ only in capitals and are kept apart: "
                        + "; ".join(" / ".join(v) for v in variants[:_EXAMPLES]))
        description = f"{what} over {_plural(len(indexes), 'row')} in {_plural(len(groups), 'group')}"
        tail = _skips(overall, "a number") + tail
    else:
        stat = _statistic(function, table, column_index, indexes)
        no_numbers(stat)
        result.update(_stat_fields(stat))
        description = f"{what} over {_plural(len(indexes), 'row')}"
        if function in ("sum", "mean", "min", "max") and not stat.get("date"):
            description += f" ({_plural(stat.get('used', 0), 'number')})"
        tail = _skips(stat, "a date" if stat.get("date") else "a number")
        if stat.get("case_variants"):
            tail.append(f"{stat['case_variants']} of the distinct values differ from another only in capitals")
        if stat.get("mixed_units"):
            tail.append("the column mixes units ($ and %, or more than one currency); check before using this figure")
        if function in ("min", "max") and column_index is not None and stat.get("number") is not None:
            holders = _where_rows(table, column_index, indexes, stat["number"])
            result["found_in"] = holders[:5]
            if len(holders) > 1:
                result["tied_rows"] = len(holders)
                tail.append(f"{len(holders)} rows tie for this value")
        if function == "sum" and column_index is not None and not where and not include_total_rows:
            # The sheet's own total, beside the one computed from its rows.
            values = table.values(column_index)
            for index, total in table.totals.items():
                if total.grand and values[index].kind == "number" and stat.get("number") is not None:
                    stated = values[index].number or Decimal(0)
                    agrees = stated == stat["number"]
                    result["sheet_total_row"] = {
                        "row": total.row, "label": total.label, "value": plain(stated),
                        "matches_computed_sum": agrees,
                    }
                    tail.append(
                        f"the sheet's own “{total.label}” row states {shown(stated, stat.get('unit', ''))}, "
                        + ("which matches" if agrees else
                           f"which differs from the computed sum by {shown(abs(stated - stat['number']), stat.get('unit', ''))}")
                    )
                    break
    if where:
        description += " where " + " and ".join(where)
    if total_note:
        tail.append(total_note)
        result["total_rows"] = total_rows[:10]
    if table.truncated:
        tail.append(_TRUNCATED_NOTE)
        result["incomplete"] = True
    result["description"] = "; ".join([description, *notes, *tail]) + "."
    return result


_TRUNCATED_NOTE = (
    "INCOMPLETE: this attachment was cut at 50,000 characters, so rows past the cut are missing "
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
    column_index = table.column_index(column)
    indexes, where, notes = _apply_filters(table, filters, table.data_indexes(include_total_rows))
    values = table.values(column_index)
    kind = table.column_type(column_index)
    kind = kind if kind in ("number", "date") else "text" if kind == "text" else "number"
    usable = [i for i in indexes if values[i].kind == kind]
    blank = sum(1 for i in indexes if values[i].kind == "blank")
    other = [values[i] for i in indexes if values[i].kind not in ("blank", kind)]

    def key(index: int) -> Any:
        return values[index].number if kind == "number" else values[index].text.casefold()

    ordered = sorted(usable, key=key, reverse=descending)
    cap = max(1, min(limit or DEFAULT_ROWS_RETURNED, MAX_ROWS_RETURNED))
    top = ordered[:cap]
    if columns:
        show = list(dict.fromkeys([*(table.column_index(c) for c in columns), column_index]))
    else:
        show = list(range(len(table.columns)))
        if len(show) > MAX_COLUMNS_PER_ROW:
            labels = _label_columns(table, {column_index})[: MAX_COLUMNS_PER_ROW - 1]
            show = sorted({*labels, column_index})
    rows = []
    rank = 0
    previous: Any = object()
    for position, index in enumerate(top, start=1):
        if key(index) != previous:
            rank = position
        previous = key(index)
        rows.append({
            "rank": rank, "row": table.row_numbers[index],
            "values": {table.columns[c]: _clip(table.grid[index][c]) for c in show if table.grid[index][c].strip()},
        })
    tail: list[str] = []
    result: dict[str, Any] = {
        "operation": "sort", "document": table.document, "sheet": table.sheet,
        "sorted_by": table.columns[column_index], "order": "highest first" if descending else "lowest first",
        "rows": rows, "rows_ranked": len(ordered),
    }
    if where:
        result["where"] = where
    if len(ordered) > cap:
        result["rows_omitted"] = len(ordered) - cap
        tied = sum(1 for i in ordered[cap:] if key(i) == key(top[-1]))
        if tied:
            result["tied_at_cutoff"] = tied
            tail.append(f"{_plural(tied, 'more row')} tie{'s' if tied == 1 else ''} with the last row shown")
    if len(show) < len(table.columns):
        tail.append(f"{len(show)} of {len(table.columns)} columns shown; name others in columns to see them")
    if blank:
        tail.append(f"{_plural(blank, 'row')} with a blank {table.columns[column_index]} left out")
    if other:
        examples = ", ".join(f"“{_clip(v.text)}”" for v in other[:_EXAMPLES])
        tail.append(f"{_plural(len(other), 'row')} left out: {table.columns[column_index]} is not a "
                    f"{'date' if kind == 'date' else 'number' if kind == 'number' else 'text value'} (e.g. {examples})")
    total_rows, total_note = _total_rows_note(table, include_total_rows)
    if total_note:
        tail.append(total_note)
        result["total_rows"] = total_rows[:10]
    if table.truncated:
        tail.append(_TRUNCATED_NOTE)
        result["incomplete"] = True
    description = (
        f"{'top' if descending else 'bottom'} {len(rows)} of {_plural(len(ordered), 'row')} by "
        f"{table.columns[column_index]}, {result['order']}"
    )
    if where:
        description += " where " + " and ".join(where)
    result["description"] = "; ".join([description, *notes, *tail]) + "."
    return result


def describe(tables: list[Table]) -> dict[str, Any]:
    """Each sheet's header row, columns with their types, and row counts."""
    sheets = []
    for table in tables:
        indexes = table.data_indexes()
        columns = []
        for index, name in enumerate(table.columns[:MAX_COLUMNS_DESCRIBED]):
            values = table.values(index)
            cells = [values[i] for i in indexes]
            kind = table.column_type(index)
            filled = [c for c in cells if c.kind != "blank"]
            entry: dict[str, Any] = {"name": name, "type": kind, "filled": len(filled),
                                     "blank": len(cells) - len(filled)}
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
                    entry["values"] = {_clip(k): v for k, v in sorted(counts.items(), key=lambda kv: -kv[1])}
                else:
                    entry["examples"] = [_clip(k) for k in list(counts)[:_EXAMPLES]]
            if kind == "date" and filled:
                dates = [c.text for c in filled if c.kind == "date"]
                entry["min"], entry["max"] = min(dates), max(dates)
            columns.append(entry)
        sheet: dict[str, Any] = {
            "sheet": table.sheet, "header_row": table.header_row, "data_rows": len(indexes), "columns": columns,
        }
        if table.title_rows:
            sheet["rows_above_header"] = table.title_rows[:5]
        if len(table.columns) > MAX_COLUMNS_DESCRIBED:
            sheet["columns_omitted"] = len(table.columns) - MAX_COLUMNS_DESCRIBED
        if table.totals:
            sheet["total_rows"] = [{"row": t.row, "label": t.label} for t in list(table.totals.values())[:10]]
        if table.renamed:
            sheet["notes"] = table.renamed[:10]
        if table.hidden:
            sheet["hidden"] = True
        if table.truncated:
            sheet["incomplete"] = True
        sheets.append(sheet)
    out: dict[str, Any] = {
        "operation": "describe",
        "document": tables[0].document if tables else "",
        "sheets": sheets,
        "note": (
            "Row numbers count the rows as read (blank rows are dropped). data_rows leaves out the "
            "header, anything above it and total rows. Total rows are left out of every aggregate "
            "unless include_total_rows is set."
        ),
    }
    if any(t.truncated for t in tables):
        out["incomplete"] = _TRUNCATED_NOTE + "."
    return out


def pick_table(tables: list[Table], sheet: str | None, columns: Iterable[str | None] = ()) -> Table:
    """The sheet named, or the only one the request can mean."""
    if not tables:
        raise TableError("No table was found in this file.")
    listed = "Sheets: " + ", ".join(f"“{t.sheet}”" for t in tables[:30]) + "."
    if sheet:
        wanted = norm(sheet)
        found = [t for t in tables if norm(t.sheet) == wanted]
        if len(found) == 1:
            return found[0]
        raise TableError(f"No sheet named “{sheet}”." if not found else f"More than one sheet is named “{sheet}”.",
                         hint=listed)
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
    raise TableError("This workbook has more than one sheet; say which one with sheet.", hint=listed)
