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
    note_tokens,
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
        assert "Every row that holds a value was read" in notice
        assert "skipped" not in notice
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


class TestStackedTables:
    """A second table under the first, with the blank row between them gone:
    its rows are read under its own header, never the first table's."""

    VENDORS = ["| ID | Vendor | Amount |", "| --- | --- | --- |"] + [f"| {i} | Vendor {i} | {i}.50 |" for i in range(1, 400)]
    STAFF = ["| Employee | Department | Salary |"] + [f"| Person {i} | Dept {i % 4} | {i * 1000} |" for i in range(1, 600)]
    TEXT = "## Mixed\n" + "\n".join(VENDORS + STAFF)

    def plan(self, budget=400):
        return plan_parts(self.TEXT, extension="xlsx", document="mixed.xlsx", budget_tokens=budget, count=words)

    def test_spreadsheet_tables_sees_the_second_table(self):
        assert st.parse_tables(self.TEXT, extension="xlsx")[0].next_table[0] == 401

    def test_every_row_is_under_the_header_of_its_own_table(self):
        plan = self.plan()

        assert plan.sheets[0].tables == 2
        vendors = staff = 0
        for part in plan.parts:
            for segment in part.segments:
                header = None
                for line in segment.lines:
                    if line in ("| ID | Vendor | Amount |", "| Employee | Department | Salary |"):
                        header = line
                    elif line.startswith("| Person "):
                        assert header == "| Employee | Department | Salary |", segment.first_row
                        staff += 1
                    elif line.startswith("| ") and line[2].isdigit():
                        assert header == "| ID | Vendor | Amount |", segment.first_row
                        vendors += 1
        assert (vendors, staff) == (399, 599)

    def test_a_part_across_the_boundary_starts_the_second_table_under_its_header(self):
        plan = self.plan()

        [across] = [p for p in plan.parts if "| 399 | Vendor 399 | 399.50 |" in p.text]
        assert [(s.first_row, s.last_row) for s in across.segments][1][0] == 401
        second = "\n".join(across.segments[1].lines)
        assert second.startswith("## Mixed\n| Employee | Department | Salary |\n| --- | --- | --- |\n| Person 1 |")
        assert "| ID | Vendor | Amount |" not in second

    def test_no_row_is_lost_or_repeated_across_the_tables(self):
        plan = self.plan()

        rows = [
            line for part in plan.parts for segment in part.segments
            for line in segment.lines[1:] if "---" not in line
        ]
        data = [line for line in rows if line.startswith("| Person ") or line[2].isdigit()]
        assert data == self.VENDORS[2:] + self.STAFF[1:]
        assert sum(s.rows for p in plan.parts for s in p.segments) == plan.rows == 1000
        assert all(words(p.text) <= 400 for p in plan.parts)

    def test_a_title_line_over_the_second_table_goes_with_it(self):
        text = "## Mixed\n" + "\n".join(self.VENDORS + ["| Staff list |  |  |"] + self.STAFF)

        plan = plan_parts(text, extension="xlsx", document="m.xlsx", budget_tokens=400, count=words)

        [block] = [s for p in plan.parts for s in p.segments if "| Staff list |  |  |" in s.lines]
        assert block.lines[:4] == [
            "## Mixed", "| Staff list |  |  |", "| Employee | Department | Salary |", "| --- | --- | --- |",
        ]

    def test_three_tables(self):
        cities = ["| Code | City | Pop |"] + [f"| C{i} | Town{i} | {i * 77} |" for i in range(1, 200)]
        text = self.TEXT + "\n" + "\n".join(cities)

        plan = plan_parts(text, extension="xlsx", document="m.xlsx", budget_tokens=400, count=words)

        assert plan.sheets[0].tables == 3
        for part in plan.parts:
            for segment in part.segments:
                if any(line.startswith("| C1") or line.startswith("| C9") for line in segment.lines):
                    assert "| Code | City | Pop |" in segment.lines
                    assert "| Employee | Department | Salary |" not in segment.lines
        assert "3 tables one under another" in read_notice(plan, "m")

    def test_a_second_table_whose_header_cannot_be_placed_is_refused(self, monkeypatch):
        real = st.build_table

        def unsure(document, sheet, rows, **kwargs):
            table = real(document, sheet, rows, **kwargs)
            if table is not None and rows and rows[0][0] == "Employee":
                table.header_row = 2
            return table

        monkeypatch.setattr(st, "build_table", unsure)

        with pytest.raises(SpreadsheetPlanError) as raised:
            self.plan()

        message = str(raised.value)
        assert "holds more than one table" in message
        assert "starts near row 401" in message
        assert "Nothing was extracted" in message


class TestNothingIsLeftOutUnsaid:
    def test_a_comment_line_that_looks_like_a_row_is_kept_with_the_comments(self):
        text = (
            ledger(60)
            + "\n\n_Cell comments:_\n- C7: compare with\n| old | value | 12 |\n- C9: fine\n\n"
            + sheet("Other", ["A", "B"], [["x", "1"]])
        )

        plan = plan_parts(text, extension="xlsx", document="l.xlsx", budget_tokens=120, count=words)

        joined = "\n".join(part.text for part in plan.parts)
        assert joined.count("| old | value | 12 |") == 1
        notes = joined.split("Notes outside the tables", 1)[1]
        assert "- C7: compare with\n| old | value | 12 |\n- C9: fine" in notes
        assert plan.blank_rows == 0

    def test_rows_with_no_value_are_counted_and_the_notice_says_so(self):
        rows = [[str(i), f"V{i}", f"{i}.50"] for i in range(1, 61)]
        rows[10] = ["nan", "NaN", ""]
        rows[20] = ["Unnamed: 0", "", "nan"]
        text = sheet("Ledger", ["ID", "Vendor", "Amount"], rows)

        plan = plan_parts(text, extension="xlsx", document="l.xlsx", budget_tokens=120, count=words)

        assert plan.blank_rows == 2
        assert plan.rows == 59
        notice = read_notice(plan, "m")
        assert "Every row that holds a value was read (2 rows with no value in any cell were skipped)" in notice

    def test_blank_rows_of_a_csv_are_counted(self):
        text = "ID,Vendor,Amount\n" + "\n".join(f"{i},V{i},{i}.50" for i in range(1, 61)) + "\n,,\n"

        plan = plan_parts(text, extension="csv", document="v.csv", budget_tokens=90, count=words)

        assert plan.blank_rows == 1
        assert "(1 row with no value in any cell was skipped)" in read_notice(plan, "m")


class TestTheNoteIsBounded:
    def test_a_part_of_many_small_sheets_has_a_note_within_the_reserve(self):
        workbook = "\n\n".join(
            sheet(f"Quarterly reconciliation of departmental accounts number {i} " + "x" * 40, ["A", "B"], [["v", str(i)]])
            for i in range(400)
        )
        plan = plan_parts(
            workbook, extension="xlsx", document="workbook.xlsx", budget_tokens=4000, count=words, reserve_note=True,
        )

        reserve = note_tokens("workbook.xlsx", [s.sheet for s in plan.sheets], words)
        assert max(len(part.segments) for part in plan.parts) > 50
        for index, part in enumerate(plan.parts):
            assert words(part_note(plan, index)) <= reserve
            # The whole request text, note and rows, is inside the budget.
            assert words(part_note(plan, index)) + words(part.text) <= 4000
        assert "more" in part_note(plan, 0)

    def test_a_long_file_name_is_clipped_in_the_note(self):
        plan = plan_parts(ledger(60), extension="xlsx", document="n" * 500, budget_tokens=120, count=words)

        assert len(part_note(plan, 0)) < 700


class TestNoticeOutcome:
    def plan(self):
        return plan_parts(ledger(200), extension="xlsx", document="l.xlsx", budget_tokens=120, count=words)

    def test_a_single_result_says_where_values_came_from(self):
        assert "Each field's value is the one found in the part that held it" in read_notice(self.plan(), "m")

    def test_conflicts_name_the_field_the_values_and_the_rows(self):
        notice = read_notice(self.plan(), "m", conflicts=[{"field": "Vendor", "found": [
            {"value": "Acme", "where": "sheet “Ledger” rows 1–9"},
            {"value": "Globex", "where": "sheet “Ledger” rows 10–18"},
        ]}])

        assert "The parts gave different values for 1 field, which is left empty" in notice
        assert "“Vendor” (“Acme” in sheet “Ledger” rows 1–9; “Globex” in sheet “Ledger” rows 10–18)" in notice

    def test_row_results_say_so_and_name_parts_that_returned_nothing(self):
        notice = read_notice(self.plan(), "m", shape="rows", silent=["sheet “Ledger” rows 10–18"])

        assert "listed one after another in row order" in notice
        assert "No result came back for sheet “Ledger” rows 10–18, while other parts returned results" in notice
        assert "Each field's value" not in notice
