"""A spreadsheet too large for one model call, cut into parts of whole rows.

Feedback (#1280): a dense sheet (20,000 rows by 30 columns is about 1.6M
tokens of pipe table) cannot be read by a model in one request. Extraction
either sent it whole and failed at the gateway, or a workflow refused the run
and pointed at a Knowledge Base, which loses the headers and breaks anything
that spans rows.

This module plans the reading: every row of every sheet lands in exactly one
part, a row is never split, and each part that starts inside a sheet repeats
that sheet's header so the columns still have names. ``spreadsheet_tables``
does the parsing (sheets, header row); this adds only the packing.

Pure functions: no database, no model. ``ExtractionEngine`` runs the parts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from app.services import spreadsheet_tables as st
from app.services.context_budget import CUT_NOTE_PREFIX

#: The code a run records for a document that was read this way.
READ_IN_PARTS_CODE = "spreadsheet_read_in_parts"

_SHEET_STATE = re.compile(r"_\(sheet is \w+\)_")
_OTHER_TEXT_HEADING = "Notes outside the tables (hidden rows and columns, merged cells, cell comments, defined names):"


class SpreadsheetPlanError(ValueError):
    """The spreadsheet cannot be cut into parts that fit; the message says why."""


@dataclass
class Segment:
    """Consecutive rows of one sheet inside one part."""

    sheet: str
    first_row: int  # position in the sheet as read, from 1
    last_row: int
    rows: int
    lines: list[str] = field(default_factory=list, repr=False)


@dataclass
class Part:
    segments: list[Segment] = field(default_factory=list)
    other_lines: list[str] = field(default_factory=list, repr=False)
    tokens: int = 0
    text: str = ""

    def covers(self) -> str:
        """What this part holds, for a note or an error: sheet “A” rows 2–1,501."""
        listed = [
            f"sheet “{s.sheet}” row {s.first_row:,}" if s.first_row == s.last_row
            else f"sheet “{s.sheet}” rows {s.first_row:,}–{s.last_row:,}"
            for s in self.segments
        ]
        if self.other_lines:
            listed.append("the notes outside the tables")
        return ", ".join(listed)


@dataclass
class SheetPlan:
    sheet: str
    rows: int  # every row read, header and title rows included
    header_row: int | None
    parts: int = 0


@dataclass
class Plan:
    document: str
    parts: list[Part]
    sheets: list[SheetPlan]
    #: The stored text was already cut before it got here (a chat attachment).
    truncated: bool = False

    @property
    def rows(self) -> int:
        return sum(sheet.rows for sheet in self.sheets)


def is_spreadsheet(extension: object) -> bool:
    return isinstance(extension, str) and extension.lower().lstrip(".") in st.SPREADSHEET_EXTENSIONS


def _line(cells: list[str]) -> str:
    """One row as the reader writes it (``extract_text_from_xlsx``), so a
    passage quoted from a part is found again in the stored text."""
    return "| " + " | ".join(
        cell.replace("\\", "\\\\").replace("|", r"\|").replace("\n", " ").strip() for cell in cells
    ) + " |"


def _separator(width: int) -> str:
    return "| " + " | ".join("---" for _ in range(width)) + " |"


def _csv_lines(text: str, table: st.Table) -> list[str] | None:
    """A delimited file's own lines, one per row, when they line up with the
    rows as parsed: the model then reads the file as it is stored, and a
    passage it quotes is found there. None when they do not line up (a cell
    holding a line break, a row of empty cells, numbers rewritten on reading);
    the rows are then written as a pipe table."""
    lines = [line for line in text.replace(st.TRUNCATION_MARKER, "").lstrip("\ufeff").splitlines() if line.strip()]
    if len(lines) != len(table.source):
        return None
    for line, row in zip(lines, table.source):
        if any(cell and cell not in line for cell in row):
            return None
    return lines


def _other_lines(text: str) -> list[str]:
    """What the stored text holds besides table rows: the notes the reader
    writes under a sheet and the workbook's defined names. A heading is kept
    only when something follows it."""
    kept: list[str] = []
    heading: str | None = None
    for raw in text.replace(st.TRUNCATION_MARKER, "").splitlines():
        line = raw.strip()
        if not line or (line.startswith("|") and line.endswith("|") and len(line) > 1):
            continue
        if line.startswith("## "):
            heading = line
            continue
        if _SHEET_STATE.fullmatch(line):
            continue  # said in the sheet's own part
        if heading is not None:
            kept.append(heading)
            heading = None
        kept.append(line)
    return kept


def plan_parts(
    text: str,
    *,
    extension: str,
    document: str,
    budget_tokens: int,
    count: Callable[[str], int],
) -> Plan | None:
    """Cut a spreadsheet's stored text into parts of at most *budget_tokens*.

    ``count`` gives the tokens of a piece of text for the model that will read
    it. Rows are counted one at a time, plus one for each line break, and
    summed; a tokenizer does not count the joined text higher than that, so a
    part is not larger than planned.

    Returns None when the text holds no table (nothing to cut by rows). Raises
    ``SpreadsheetPlanError`` when a single row with its header is larger than
    the budget.
    """
    extension = (extension or "").lower().lstrip(".")
    tables = st.parse_tables(text, document=document, extension=extension)
    if not tables:
        return None

    parts: list[Part] = []
    current = Part()
    sheets: list[SheetPlan] = []

    def close() -> None:
        nonlocal current
        if current.segments or current.other_lines:
            parts.append(current)
        current = Part()

    for table in tables:
        rows = table.source
        width = len(rows[0]) if rows else 0
        raw = _csv_lines(text, table) if extension in ("csv", "tsv") and len(tables) == 1 else None
        written = raw if raw is not None else [_line(row) for row in rows]
        heading = [f"## {table.sheet}"]
        if table.hidden:
            heading.append("_(sheet is hidden)_")
        # The header as spreadsheet_tables found it: one row, or two when a
        # group name sits over the column names. Rows above it (a title, a
        # filter line) are ordinary rows and are read once, in the first part.
        header_start = (table.header_row or 1) - 1
        header = [] if table.header_row is None else written[header_start:header_start + table.header_rows]
        # A pipe table has a rule under its first row; a delimited file has none.
        separator = _separator(width) if raw is None else ""
        separator_tokens = count(separator) + 1 if separator else 0
        leads: dict[int, tuple[list[str], int]] = {}

        def lead_for(index: int) -> tuple[list[str], int]:
            """What a part starting at row *index* opens with: the sheet's
            name, and the header rows that sit above that row."""
            above = min(max(index - header_start, 0), len(header))
            if above not in leads:
                lines = [*heading, *header[:above], *([separator] if above and separator else [])]
                leads[above] = (lines, sum(count(line) + 1 for line in lines))
            return leads[above]

        plan = SheetPlan(sheet=table.sheet, rows=len(rows), header_row=table.header_row)
        sheets.append(plan)
        segment: Segment | None = None
        for index, line in enumerate(written):
            cost = count(line) + 1
            # The separator sits under the sheet's first row, as in the stored text.
            under = separator_tokens if index == 0 and len(rows) > 1 else 0
            if segment is None or current.tokens + cost > budget_tokens:
                lead, lead_cost = lead_for(index)
                if segment is not None or current.tokens + lead_cost + cost + under > budget_tokens:
                    close()
                if lead_cost + cost + under > budget_tokens:
                    raise SpreadsheetPlanError(
                        f"Row {index + 1:,} of sheet “{table.sheet}” in {document or 'this spreadsheet'} is too "
                        "large to read with the selected model, even on its own under the column names. "
                        "Nothing was extracted. Use a model with a larger context window, or shorten that row."
                    )
                segment = Segment(sheet=table.sheet, first_row=index + 1, last_row=index + 1, rows=0, lines=list(lead))
                current.segments.append(segment)
                current.tokens += lead_cost
                plan.parts += 1
            segment.lines.append(line)
            segment.last_row = index + 1
            segment.rows += 1
            current.tokens += cost
            if under:
                segment.lines.append(separator)
                current.tokens += under

    other = _other_lines(text) if extension not in ("csv", "tsv") else []
    if other:
        lead_cost = count(_OTHER_TEXT_HEADING) + 2
        for line in other:
            cost = count(line) + 1
            if not current.other_lines:
                if current.tokens + lead_cost + cost > budget_tokens:
                    close()
                current.tokens += lead_cost
            elif current.tokens + cost > budget_tokens:
                close()
                current.tokens += lead_cost
            if lead_cost + cost > budget_tokens:
                raise SpreadsheetPlanError(
                    f"A note in {document or 'this spreadsheet'} is too large to read with the selected model. "
                    "Nothing was extracted. Use a model with a larger context window."
                )
            current.other_lines.append(line)
            current.tokens += cost
    close()

    for part in parts:
        blocks = ["\n".join(segment.lines) for segment in part.segments]
        if part.other_lines:
            blocks.append("\n".join([_OTHER_TEXT_HEADING, *part.other_lines]))
        part.text = "\n\n".join(blocks)
    return Plan(document=document, parts=parts, sheets=sheets, truncated=any(t.truncated for t in tables))


def part_note(plan: Plan, index: int) -> str:
    """What the model is told at the top of part *index* (from 0): that it is
    looking at a slice, which rows, and not to work out anything that needs
    the rows it cannot see."""
    part = plan.parts[index]
    name = f"the spreadsheet “{plan.document}”" if plan.document else "a spreadsheet"
    headers = {sheet.sheet: sheet.header_row for sheet in plan.sheets}
    repeats = any(0 < (headers.get(segment.sheet) or 0) < segment.first_row for segment in part.segments)
    return (
        f"{CUT_NOTE_PREFIX}this is part {index + 1} of {len(plan.parts)} of {name}, which is too large to read in "
        f"one piece. This part holds {part.covers()}. The other rows are read separately. "
        + ("The column names are repeated at the top of each sheet so you can read the columns; they are not a "
           "new row. " if repeats else "")
        + "Report only values written in the rows below. Do not total, count, average or compare rows across the "
        "sheet: the rest of it is not shown here. If a field is not in these rows, it is not found.]"
    )


def _range(first: int, last: int) -> str:
    return f"row {first:,}" if first == last else f"rows {first:,}–{last:,}"


def read_notice(plan: Plan, model_name: str) -> str:
    """What the user is told about a spreadsheet read in parts."""
    listed = []
    for sheet in plan.sheets[:6]:
        listed.append(
            f"sheet “{sheet.sheet}” ({_range(1, sheet.rows)}, in {sheet.parts} "
            f"part{'s' if sheet.parts != 1 else ''})"
        )
    if len(plan.sheets) > 6:
        listed.append(f"{len(plan.sheets) - 6} more sheets")
    model = f" for {model_name}" if model_name else ""
    text = (
        f"this spreadsheet is too large{model} to read in one piece, so it was read in {len(plan.parts)} parts: "
        f"{', '.join(listed)}. Every row was read, but each part on its own: a value that depends on rows in "
        "more than one part (a total, a count, a comparison across the sheet) was not calculated and may be "
        "missing or come from one part only, and values found in different parts are listed as separate results"
    )
    if plan.truncated:
        text += "; the stored text of this file had already been cut short, so rows past the cut were not read"
    return text
