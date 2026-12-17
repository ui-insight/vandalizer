"""Cutting a spreadsheet into parts of whole rows (#1280).

The planner is pure: a stored text in, parts out. These tests hold it to the
three things a reader of the result relies on — every row is in exactly one
part, no row is split, and a part that starts inside a sheet still has the
column names.
"""

import pytest

from app.services import spreadsheet_tables as st
from app.services.spreadsheet_parts import (
    SpreadsheetPlanError,
    is_spreadsheet,
    part_note,
    plan_parts,
    read_notice,
)


def words(text: str) -> int:
    """A stand-in tokenizer: one token per whitespace-separated word."""
    return len(text.split())


def sheet(name: str, header: list[str], rows: list[list[str]]) -> str:
    """One sheet as ``extract_text_from_xlsx`` stores it."""
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return f"## {name}\n" + "\n".join(lines)


def ledger(count: int) -> str:
    return sheet("Ledger", ["ID", "Vendor", "Amount"], [[str(i), f"V{i}", f"{i}.50"] for i in range(1, count + 1)])


def data_lines(part_text: str) -> list[str]:
    return [line for line in part_text.splitlines() if line.startswith("| ") and "---" not in line]


class TestEveryRowOnce:
    def test_each_row_is_in_exactly_one_part_in_order(self):
        text = ledger(200)
        plan = plan_parts(text, extension="xlsx", document="l.xlsx", budget_tokens=120, count=words)

        assert len(plan.parts) > 5
        seen = [
            line for part in plan.parts for line in data_lines(part.text)
            if line != "| ID | Vendor | Amount |"
        ]
        assert seen == [f"| {i} | V{i} | {i}.50 |" for i in range(1, 201)]

    def test_no_row_is_split_and_every_line_is_a_line_of_the_file(self):
        text = ledger(200)
        original = set(text.splitlines())
        plan = plan_parts(text, extension="xlsx", document="l.xlsx", budget_tokens=120, count=words)

        for part in plan.parts:
            for line in part.text.splitlines():
                assert line in original, line

    def test_rows_on_either_side_of_a_boundary_are_neighbours(self):
        plan = plan_parts(ledger(200), extension="xlsx", document="l.xlsx", budget_tokens=120, count=words)

        segments = [part.segments[0] for part in plan.parts]
        assert segments[0].first_row == 1
        assert segments[-1].last_row == 201  # the header is row 1
        for before, after in zip(segments, segments[1:]):
            assert after.first_row == before.last_row + 1
        assert sum(s.rows for s in segments) == 201 == plan.rows

    def test_a_sheet_one_row_over_the_budget_puts_that_row_in_a_second_part(self):
        # Each line costs 8 (7 and its line break): heading, header, separator and 10 rows are 104.
        text = ledger(10)
        assert len(plan_parts(text, extension="xlsx", document="", budget_tokens=104, count=lambda t: 7).parts) == 1

        plan = plan_parts(text, extension="xlsx", document="", budget_tokens=103, count=lambda t: 7)

        assert [(s.first_row, s.last_row) for p in plan.parts for s in p.segments] == [(1, 10), (11, 11)]
        assert data_lines(plan.parts[1].text) == ["| ID | Vendor | Amount |", "| 10 | V10 | 10.50 |"]

    def test_no_part_is_larger_than_the_budget(self):
        plan = plan_parts(ledger(200), extension="xlsx", document="l.xlsx", budget_tokens=120, count=words)

        for part in plan.parts:
            assert words(part.text) <= 120
            assert part.tokens <= 120


class TestHeader:
    def test_every_part_after_the_first_repeats_the_header(self):
        plan = plan_parts(ledger(200), extension="xlsx", document="l.xlsx", budget_tokens=120, count=words)

        for part in plan.parts:
            lines = part.text.splitlines()
            assert lines[:3] == ["## Ledger", "| ID | Vendor | Amount |", "| --- | --- | --- |"]
            assert part.text.count("| ID | Vendor | Amount |") == 1

    def test_title_rows_above_the_header_are_read_once_and_the_real_header_is_repeated(self):
        lines = ["| Awards report |  |  |", "| --- | --- | --- |", "| Filter: FY24 |  |  |", "| ID | Vendor | Amount |"]
        lines += [f"| {i} | V{i} | {i}.50 |" for i in range(1, 61)]
        text = "## Awards\n" + "\n".join(lines)
        assert st.parse_tables(text, extension="xlsx")[0].header_row == 3

        plan = plan_parts(text, extension="xlsx", document="a.xlsx", budget_tokens=100, count=words)

        assert len(plan.parts) > 2
        assert sum(part.text.count("Awards report") for part in plan.parts) == 1
        assert sum(part.text.count("Filter: FY24") for part in plan.parts) == 1
        for part in plan.parts[1:]:
            assert part.text.splitlines()[:3] == ["## Awards", "| ID | Vendor | Amount |", "| --- | --- | --- |"]

    def test_a_sheet_with_no_header_row_is_cut_without_one(self):
        text = "## Grid\n" + "\n".join(f"| {i} | {i * 2} | {i * 3} |" for i in range(1, 80))
        assert st.parse_tables(text, extension="xlsx")[0].header_row is None

        plan = plan_parts(text, extension="xlsx", document="g.xlsx", budget_tokens=80, count=words)

        rows = [line for part in plan.parts for line in data_lines(part.text)]
        assert rows == [f"| {i} | {i * 2} | {i * 3} |" for i in range(1, 80)]

    def test_a_cell_with_a_pipe_is_written_as_the_reader_wrote_it(self):
        text = sheet("S", ["Name", "Note"], [[f"n{i}", r"a \| b"] for i in range(40)])

        plan = plan_parts(text, extension="xlsx", document="s.xlsx", budget_tokens=60, count=words)

        assert len(plan.parts) > 1
        assert all(line in text for part in plan.parts for line in data_lines(part.text))


class TestWorkbook:
    WORKBOOK = "\n\n".join([
        sheet("Summary", ["Item", "Value"], [["Sponsor", "NSF"], ["Award", "2412345"]]),
        ledger(120) + "\n\n_Hidden rows: [4, 5]_\n_Cell comments:_\n- C7: revised in March",
        "## Rates\n_(sheet is hidden)_\n" + sheet("Rates", ["Year", "Rate"], [["2024", "0.5"], ["2025", "0.52"]]).split("\n", 1)[1],
        "## Defined names\n- Total: Ledger!C122",
    ])

    def plan(self):
        return plan_parts(self.WORKBOOK, extension="xlsx", document="award.xlsx", budget_tokens=150, count=words)

    def test_each_sheet_keeps_its_own_header_and_rows(self):
        plan = self.plan()

        assert [(s.sheet, s.rows) for s in plan.sheets] == [("Summary", 3), ("Ledger", 121), ("Rates", 3)]
        assert sum(s.parts for s in plan.sheets if s.sheet == "Ledger") > 3
        for part in plan.parts:
            for segment in part.segments:
                block = "\n".join(segment.lines)
                assert block.startswith(f"## {segment.sheet}\n")
                if segment.sheet == "Ledger":
                    assert "| ID | Vendor | Amount |" in block
                    assert "| Year | Rate |" not in block
        ledger_rows = [
            line for part in plan.parts for s in part.segments if s.sheet == "Ledger"
            for line in s.lines if line.startswith("| ") and line[2].isdigit()
        ]
        assert ledger_rows == [f"| {i} | V{i} | {i}.50 |" for i in range(1, 121)]

    def test_small_sheets_share_a_part(self):
        plan = self.plan()

        assert [s.sheet for s in plan.parts[0].segments] == ["Summary", "Ledger"]
        rates = next(part for part in plan.parts if any(s.sheet == "Rates" for s in part.segments))
        assert [s.sheet for s in rates.segments] == ["Ledger", "Rates"]

    def test_a_hidden_sheet_is_still_marked_hidden(self):
        rates = next(part for part in self.plan().parts if any(s.sheet == "Rates" for s in part.segments))

        assert "## Rates\n_(sheet is hidden)_\n| Year | Rate |" in rates.text

    def test_notes_outside_the_tables_are_read_once(self):
        joined = "\n".join(part.text for part in self.plan().parts)

        assert joined.count("_Hidden rows: [4, 5]_") == 1
        assert joined.count("- C7: revised in March") == 1
        assert joined.count("- Total: Ledger!C122") == 1

    def test_the_notice_names_every_sheet_and_how_it_was_read(self):
        plan = self.plan()
        notice = read_notice(plan, "qwen")

        assert f"read in {len(plan.parts)} parts" in notice
        assert "sheet “Ledger” (rows 1–121, in" in notice
        assert "sheet “Summary” (rows 1–3, in 1 part)" in notice
        assert "Every row was read" in notice
        assert "a total, a count" in notice

    def test_the_note_on_a_part_says_which_rows_it_holds(self):
        plan = self.plan()
        note = part_note(plan, 1)

        segment = plan.parts[1].segments[0]
        assert note.startswith("[Vandalizer note, not part of the file: this is part 2 of ")
        assert f"sheet “Ledger” rows {segment.first_row:,}–{segment.last_row:,}" in note
        assert "The column names are repeated" in note
        assert "Do not total, count, average or compare rows across the sheet" in note
        assert "The column names are repeated" not in part_note(plan, 0)


class TestCsv:
    def test_a_csv_is_cut_by_rows_under_its_header(self):
        text = "ID,Vendor,Amount\n" + "\n".join(f'{i},"Smith, {i}",{i}.50' for i in range(1, 101))

        plan = plan_parts(text, extension="csv", document="v.csv", budget_tokens=90, count=words)

        assert len(plan.parts) > 3
        rows = [line for part in plan.parts for line in part.text.splitlines() if line[0].isdigit()]
        assert rows == [f'{i},"Smith, {i}",{i}.50' for i in range(1, 101)]
        for part in plan.parts:
            assert part.text.splitlines()[:2] == ["## Sheet1", "ID,Vendor,Amount"]

    def test_a_csv_whose_lines_are_not_its_rows_is_written_as_a_table(self):
        """A cell holding a line break: the file's lines are not rows."""
        text = "ID,Note,Amount\n" + "\n".join(f'{i},"first\nsecond {i}",{i}.50' for i in range(1, 61))

        plan = plan_parts(text, extension="csv", document="v.csv", budget_tokens=90, count=words)

        rows = [line for part in plan.parts for line in data_lines(part.text) if line[2].isdigit()]
        assert rows == [f"| {i} | first second {i} | {i}.50 |" for i in range(1, 61)]
        assert all("| ID | Note | Amount |" in part.text for part in plan.parts)


class TestLimits:
    def test_a_row_larger_than_the_budget_is_an_error_that_names_it(self):
        rows = [["1", "short"], ["2", " ".join(["word"] * 500)], ["3", "short"]]
        text = sheet("Notes", ["ID", "Text"], rows)

        with pytest.raises(SpreadsheetPlanError) as raised:
            plan_parts(text, extension="xlsx", document="notes.xlsx", budget_tokens=100, count=words)

        message = str(raised.value)
        assert "Row 3 of sheet “Notes” in notes.xlsx is too large" in message
        assert "Nothing was extracted" in message

    def test_text_with_no_table_has_no_plan(self):
        assert plan_parts("Just a paragraph.\nAnd another.", extension="xlsx", document="", budget_tokens=5, count=words) is None

    def test_a_text_already_cut_short_says_so(self):
        text = ledger(60) + "\n\n" + st.TRUNCATION_MARKER
        plan = plan_parts(text, extension="xlsx", document="l.xlsx", budget_tokens=120, count=words)

        assert plan.truncated
        assert "had already been cut short" in read_notice(plan, "m")

    @pytest.mark.parametrize("extension, expected", [
        ("xlsx", True), (".XLSX", True), ("csv", True), ("xls", True), ("pdf", False), ("", False), (None, False),
    ])
    def test_is_spreadsheet(self, extension, expected):
        assert is_spreadsheet(extension) is expected
