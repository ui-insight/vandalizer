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
_COMMENTS = "_Cell comments:_"
_OTHER_TEXT_HEADING = "Notes outside the tables (hidden rows and columns, merged cells, cell comments, defined names):"
#: How many sheet ranges a note or a message lists before "and N more".
_LISTED = 3
_NAME_CHARS = 60


class SpreadsheetPlanError(ValueError):
    """The spreadsheet cannot be cut into parts that fit; the message says why."""


def _clip(text: str, size: int = _NAME_CHARS) -> str:
    return text if len(text) <= size else text[: size - 1] + "…"


def _range(first: int, last: int) -> str:
    return f"row {first:,}" if first == last else f"rows {first:,}–{last:,}"


@dataclass
class Segment:
    """Consecutive rows of one table of one sheet inside one part."""

    sheet: str
    first_row: int  # position in the sheet as read, from 1
    last_row: int
    rows: int
    #: Whether the block opens with header rows repeated from above it.
    repeats_header: bool = False
    lines: list[str] = field(default_factory=list, repr=False)


@dataclass
class Part:
    segments: list[Segment] = field(default_factory=list)
    other_lines: list[str] = field(default_factory=list, repr=False)
    tokens: int = 0
    text: str = ""

    @property
    def rows(self) -> int:
        return sum(segment.rows for segment in self.segments)

    def covers(self) -> str:
        """What this part holds, for a note or a message: sheet “A” rows
        2–1,501. Rows of one sheet that follow on are one range; a long list
        is cut short, so the text stays a bounded size."""
        ranges: list[list] = []
        for s in self.segments:
            if ranges and ranges[-1][0] == s.sheet and ranges[-1][2] + 1 == s.first_row:
                ranges[-1][2] = s.last_row
            else:
                ranges.append([s.sheet, s.first_row, s.last_row])
        listed = [f"sheet “{_clip(sheet)}” {_range(first, last)}" for sheet, first, last in ranges[:_LISTED]]
        if len(ranges) > _LISTED:
            listed.append(f"{len(ranges) - _LISTED:,} more")
        if self.other_lines:
            listed.append("the notes outside the tables")
        return ", ".join(listed)


@dataclass
class SheetPlan:
    sheet: str
    rows: int  # every row read, header and title rows included
    header_row: int | None
    parts: int = 0
    #: Tables stacked in the sheet, each read under its own header.
    tables: int = 1


@dataclass
class Plan:
    document: str
    parts: list[Part]
    sheets: list[SheetPlan]
    #: The stored text was already cut before it got here (a chat attachment).
    truncated: bool = False
    #: Rows the stored text holds that have no value in any cell ("nan",
    #: "Unnamed: 3", empty): they are in no part.
    blank_rows: int = 0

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


def _is_row(line: str) -> bool:
    return line.startswith("|") and line.endswith("|") and len(line) > 1


def _other_lines(text: str) -> list[str]:
    """What the stored text holds besides table rows: the notes the reader
    writes under a sheet and the workbook's defined names. A heading is kept
    only when something follows it.

    A cell comment is free text. The reader writes a sheet's comments in one
    block that ends at a blank line, and ``spreadsheet_tables`` reads nothing
    in that block as a row, so every line of it is kept here, one that looks
    like a table row included.
    """
    kept: list[str] = []
    heading: str | None = None
    in_comments = False
    for raw in text.replace(st.TRUNCATION_MARKER, "").splitlines():
        line = raw.strip()
        if in_comments:
            if line:
                kept.append(line)
            else:
                in_comments = False
            continue
        if not line or _is_row(line):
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
        in_comments = line == _COMMENTS
    return kept


def _stored_rows(text: str, extension: str, truncated: bool) -> int:
    """How many rows the stored text holds, blank ones included."""
    text = text.replace(st.TRUNCATION_MARKER, "")
    if extension in ("csv", "tsv"):
        rows = len(st._csv_rows(text.strip("\n"), extension)[0])
        return max(0, rows - 1) if truncated else rows
    return sum(len(section.rows) for section in st._pipe_sections(text))


@dataclass
class _Region:
    """One table of a sheet: where its rows start and where its header is."""

    start: int
    header: int | None
    header_rows: int


def _regions(table: st.Table, document: str, extension: str) -> list[_Region]:
    """The tables stacked in one sheet, top to bottom.

    The reader drops blank rows, so a second table under the first looks like
    more rows of it. ``spreadsheet_tables`` finds where it starts
    (``Table.next_table``); each one is read under its own header here, not
    under the first table's. A lower table whose header cannot be placed is an
    error: rows under the wrong column names read as a complete, wrong answer.
    """
    rows = table.source
    regions: list[_Region] = []
    start = base = 0
    current = table
    while True:
        header = None if current.header_row is None else base + current.header_row - 1
        regions.append(_Region(start, header, current.header_rows if header is not None else 0))
        if not current.next_table:
            return regions
        at = base + current.next_table[0] - 1
        floor = regions[-1].start if header is None else header + regions[-1].header_rows
        lower = st.build_table(document, table.sheet, rows[at:], extension=extension) if floor < at < len(rows) else None
        if lower is None or lower.header_row != 1 or len(regions) >= 200:
            raise SpreadsheetPlanError(
                f"Sheet “{_clip(table.sheet)}” in {document or 'this spreadsheet'} holds more than one table, one "
                f"under another, and the table that starts near row {at + 1:,} could not be read safely in parts: "
                "its column names could not be placed. Nothing was extracted. Put each table on its own sheet, "
                "or use a model with a context window large enough to read the sheet in one piece."
            )
        # A line holding one label, straight above the lower table, is its title.
        begin = at
        while begin - 1 >= floor and len([c for c in rows[begin - 1] if c.strip()]) == 1:
            begin -= 1
        start, base, current = begin, at, lower


def plan_parts(
    text: str,
    *,
    extension: str,
    document: str,
    budget_tokens: int,
    count: Callable[[str], int],
    reserve_note: bool = False,
) -> Plan | None:
    """Cut a spreadsheet's stored text into parts of at most *budget_tokens*.
    With ``reserve_note`` the budget also covers the note a caller puts at the
    top of each part (``part_note``): room for its longest form is set aside.

    ``count`` gives the tokens of a piece of text for the model that will read
    it. Rows are counted one at a time, plus one for each line break, and
    summed; a tokenizer does not count the joined text higher than that, so a
    part is not larger than planned.

    Returns None when the text holds no table (nothing to cut by rows). Raises
    ``SpreadsheetPlanError`` when a single row with its header is larger than
    the budget, or a sheet's stacked tables cannot be told apart.
    """
    extension = (extension or "").lower().lstrip(".")
    tables = st.parse_tables(text, document=document, extension=extension)
    if not tables:
        return None

    # Room for the note: its longest form for this workbook's sheet names.
    if reserve_note:
        budget_tokens -= note_tokens(document, [table.sheet for table in tables], count)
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
        # A pipe table has a rule under its first row; a delimited file has none.
        separator = _separator(width) if raw is None else ""
        separator_tokens = count(separator) + 1 if separator else 0
        regions = _regions(table, document, extension)
        starts = {region.start: number for number, region in enumerate(regions)}
        leads: dict[tuple[int, int], tuple[list[str], int]] = {}

        def lead_for(number: int, index: int) -> tuple[list[str], int, bool]:
            """What a block starting at row *index* of table *number* opens
            with: the sheet's name, and the header rows of that table that sit
            above the row. Rows above a header (a title, a filter line) are
            ordinary rows, read once where they stand."""
            region = regions[number]
            above = 0 if region.header is None else min(max(index - region.header, 0), region.header_rows)
            if (number, above) not in leads:
                top = region.header or 0
                header = written[top:top + above] if above else []
                lines = [*heading, *header, *([separator] if above == region.header_rows and above and separator else [])]
                leads[number, above] = (lines, sum(count(line) + 1 for line in lines))
            return (*leads[number, above], above > 0)

        plan = SheetPlan(sheet=table.sheet, rows=len(rows), header_row=table.header_row, tables=len(regions))
        sheets.append(plan)
        segment: Segment | None = None
        counted: Part | None = None
        number = 0
        for index, line in enumerate(written):
            cost = count(line) + 1
            if index in starts and index:
                # The next table of the sheet: its own block, under its own header.
                number = starts[index]
                segment = None
            region = regions[number]
            # The rule sits under the sheet's first row, as in the stored text,
            # and under a lower table's header, which the stored text runs into
            # the rows above it.
            under = separator_tokens if (
                (index == 0 and len(rows) > 1)
                or (number and region.header is not None and index == region.header + region.header_rows - 1)
            ) else 0
            if segment is None or current.tokens + cost + under > budget_tokens:
                lead, lead_cost, repeats = lead_for(number, index)
                if segment is not None or current.tokens + lead_cost + cost + under > budget_tokens:
                    close()
                if lead_cost + cost + under > budget_tokens:
                    raise SpreadsheetPlanError(
                        f"Row {index + 1:,} of sheet “{_clip(table.sheet)}” in {document or 'this spreadsheet'} is "
                        "too large to read with the selected model, even on its own under the column names. "
                        "Nothing was extracted. Use a model with a larger context window, or shorten that row."
                    )
                segment = Segment(
                    sheet=table.sheet, first_row=index + 1, last_row=index + 1, rows=0,
                    repeats_header=repeats, lines=list(lead),
                )
                current.segments.append(segment)
                current.tokens += lead_cost
                if counted is not current:
                    counted = current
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
    truncated = any(t.truncated for t in tables)
    read = sum(len(t.source) for t in tables)
    return Plan(
        document=document, parts=parts, sheets=sheets, truncated=truncated,
        blank_rows=max(0, _stored_rows(text, extension, truncated) - read),
    )


def _note(index: int, total: int, document: str, covers: str, repeats: bool) -> str:
    name = f"the spreadsheet “{_clip(document, 80)}”" if document else "a spreadsheet"
    return (
        f"{CUT_NOTE_PREFIX}this is part {index + 1:,} of {total:,} of {name}, which is too large to read in "
        f"one piece. This part holds {covers}. The other rows are read separately. "
        + ("The column names are repeated at the top of a table so you can read the columns; they are not a "
           "new row. " if repeats else "")
        + "Report only values written in the rows below. Do not total, count, average or compare rows across the "
        "sheet: the rest of it is not shown here. If a field is not in these rows, it is not found.]"
    )


def part_note(plan: Plan, index: int) -> str:
    """What the model is told at the top of part *index* (from 0): that it is
    looking at a slice, which rows, and not to work out anything that needs
    the rows it cannot see."""
    part = plan.parts[index]
    return _note(index, len(plan.parts), plan.document, part.covers(), any(s.repeats_header for s in part.segments))


def note_tokens(document: str, sheets: list[str], count: Callable[[str], int]) -> int:
    """The most a part's note can cost for a workbook with these sheets. The
    note lists a bounded number of sheets with clipped names, so its longest
    form (the costliest names, the widest row numbers) can be counted before
    the parts exist."""
    names = sorted({_clip(name) for name in sheets} or {""}, key=count, reverse=True)[:_LISTED]
    names += [names[0]] * (_LISTED - len(names))
    covers = ", ".join(
        [f"sheet “{name}” rows 8,888,888–9,999,999" for name in names] + ["9,999 more", "the notes outside the tables"]
    )
    return count(_note(8_888_887, 9_999_999, document, covers, True)) + 4


def _quoted(value: object) -> str:
    return f"“{_clip(str(value), 40)}”"


def read_notice(
    plan: Plan,
    model_name: str,
    *,
    shape: str = "single",
    conflicts: list[dict] | None = None,
    silent: list[str] | None = None,
) -> str:
    """What the user is told about a spreadsheet read in parts.

    ``shape`` is how the parts' results were put together: "single" (one
    result for the document, each field from the part that held it) or "rows"
    (every part's results, listed in row order). ``conflicts`` are fields the
    parts gave different values for, ``[{"field", "found": [{"value",
    "where"}]}]``; ``silent`` names the parts that returned nothing while
    others returned results.
    """
    listed = []
    for sheet in plan.sheets[:6]:
        tables = f", {sheet.tables} tables one under another" if sheet.tables > 1 else ""
        listed.append(
            f"sheet “{_clip(sheet.sheet)}” ({_range(1, sheet.rows)}, in {sheet.parts} "
            f"part{'s' if sheet.parts != 1 else ''}{tables})"
        )
    if len(plan.sheets) > 6:
        listed.append(f"{len(plan.sheets) - 6} more sheets")
    model = f" for {model_name}" if model_name else ""
    skipped = (
        f" ({plan.blank_rows:,} row{'s' if plan.blank_rows != 1 else ''} with no value in any cell "
        f"{'were' if plan.blank_rows != 1 else 'was'} skipped)" if plan.blank_rows else ""
    )
    text = (
        f"this spreadsheet is too large{model} to read in one piece, so it was read in {len(plan.parts)} parts: "
        f"{', '.join(listed)}. Every row that holds a value was read{skipped}, but each part on its own: a value "
        "that depends on rows in more than one part (a total, a count, a comparison across the sheet) was not "
        "calculated and may be missing"
    )
    if shape == "rows":
        text += ". A part returned more than one result, so the results are read as one per row and listed one after another in row order"
        if silent:
            shown = "; ".join(silent[:4]) + (f"; and {len(silent) - 4} more parts" if len(silent) > 4 else "")
            text += (
                f". No result came back for {shown}, while other parts returned results: those rows may hold "
                "nothing to report, or may have been passed over, so check them"
            )
    else:
        text += ". Each field's value is the one found in the part that held it"
        if conflicts:
            described = []
            for conflict in conflicts[:5]:
                found = conflict.get("found") or []
                values = "; ".join(f"{_quoted(f.get('value'))} in {f.get('where')}" for f in found[:3])
                more = f"; and {len(found) - 3} more" if len(found) > 3 else ""
                described.append(f"{_quoted(conflict.get('field'))} ({values}{more})")
            extra = f", and {len(conflicts) - 5} more fields" if len(conflicts) > 5 else ""
            one = len(conflicts) == 1
            text += (
                f". The parts gave different values for {len(conflicts)} field{'' if one else 's'}, which "
                f"{'is' if one else 'are'} left empty because no one value can be chosen: {', '.join(described)}{extra}. "
                "No part returned more than one result, so the parts were read as one result for the whole file, "
                "not one per row"
            )
    if plan.truncated:
        text += ". The stored text of this file had already been cut short, so rows past the cut were not read"
    return text
