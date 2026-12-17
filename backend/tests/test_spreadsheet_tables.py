"""Totals, counts and rankings computed from a spreadsheet's rows (#1291).

A tester's Tableau export (about 400 rows, 4 categories): "total this column"
was wrong, the count of each category was wrong, and the ranking of the
categories was wrong more often than right. These tests hold the table
operations behind the ``query_table`` chat tool to figures computed
independently from the rows the workbook was built from.
"""

import random
import time
from decimal import Decimal

import openpyxl
import pytest

from app.services import spreadsheet_tables as st
from app.services.chat_table_tool import run_query
from app.services.document_readers import extract_text_from_xlsx

CATEGORIES = ["Research", "Teaching", "Service", "Outreach"]
BLANK_AMOUNTS = (5, 50, 99)


def export_rows(count: int = 412) -> list[tuple[str, str, Decimal | None, int]]:
    """The rows of the test export: unit, category, amount (three blank), hours."""
    rng = random.Random(1291)
    rows = []
    for index in range(count):
        amount = None if index in BLANK_AMOUNTS else Decimal(rng.randint(10_000, 900_000)) / 100
        rows.append((f"Unit {index + 1}", rng.choice(CATEGORIES), amount, rng.randint(1, 40)))
    return rows


def export_text(tmp_path, *, title_rows: bool = True, grand_total: bool = True, rows=None) -> str:
    """The export as the reader stores it: title rows above the header, as
    Tableau writes them, and a Grand Total row under the data."""
    rows = export_rows() if rows is None else rows
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Productivity"
    if title_rows:
        ws.append(["Productivity Dashboard"])
        ws.merge_cells("A1:D1")
        ws.append(["Filters: FY24, all colleges"])
        ws.append([])
    ws.append(["Unit", "Category", "Amount", "Hours"])
    for unit, category, amount, hours in rows:
        ws.append([unit, category, None if amount is None else float(amount), hours])
    if grand_total:
        ws.append(["Grand Total", None, float(sum((r[2] for r in rows if r[2] is not None), Decimal(0))),
                   sum(r[3] for r in rows)])
    path = tmp_path / f"export-{int(title_rows)}{int(grand_total)}.xlsx"
    wb.save(path)
    return extract_text_from_xlsx(str(path))


def export_tables(tmp_path, **kwargs) -> list[st.Table]:
    return st.parse_tables(export_text(tmp_path, **kwargs), document="export.xlsx", extension="xlsx")


def expected(rows):
    total = sum((r[2] for r in rows if r[2] is not None), Decimal(0))
    counts = {c: sum(1 for r in rows if r[1] == c) for c in CATEGORIES}
    sums = {c: sum((r[2] for r in rows if r[1] == c and r[2] is not None), Decimal(0)) for c in CATEGORIES}
    return total, counts, sums


def _table(text: str, extension: str = "xlsx") -> st.Table:
    tables = st.parse_tables(text, document="t", extension=extension)
    assert len(tables) == 1
    return tables[0]


def _pipe(*rows) -> str:
    return "## Sheet1\n\n" + "\n".join("| " + " | ".join(str(c) for c in row) + " |" for row in rows)


VARIANTS = [
    pytest.param({"title_rows": True, "grand_total": True}, id="title-rows-and-grand-total"),
    pytest.param({"title_rows": True, "grand_total": False}, id="title-rows-no-total"),
    pytest.param({"title_rows": False, "grand_total": True}, id="grand-total-only"),
    pytest.param({"title_rows": False, "grand_total": False}, id="plain"),
]


# ---------------------------------------------------------------------------
# Acceptance: about 400 rows and 4 categories
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("variant", VARIANTS)
def test_total_of_amount_is_exact_and_says_what_it_covers(tmp_path, variant):
    rows = export_rows()
    total, _counts, _sums = expected(rows)
    result = run_query(export_tables(tmp_path, **variant), "aggregate", function="sum", column="Amount")
    assert Decimal(result["value"]) == total
    assert result["rows"] == 412 and result["blank_cells"] == 3
    assert "sum of Amount over 412 rows (409 numbers); 3 blank cells skipped" in result["description"]
    if variant["grand_total"]:
        # The sheet's own total is reported, and not added to the rows it totals.
        assert result["sheet_total_row"]["matches_computed_sum"] is True
        assert "1 row left out on the reading that it is a total or summary row, so nothing is counted twice" in result["description"]
        assert "“Grand Total”" in result["description"]
    else:
        assert "sheet_total_row" not in result and "total row" not in result["description"]


@pytest.mark.parametrize("variant", VARIANTS)
def test_how_many_of_each_category_is_exact(tmp_path, variant):
    _total, counts, _sums = expected(export_rows())
    result = run_query(export_tables(tmp_path, **variant), "aggregate", function="count", group_by="Category")
    assert {g["group"]: int(g["value"]) for g in result["groups"]} == counts
    assert result["group_count"] == 4 and result["overall"]["value"] == "412"
    assert sum(counts.values()) == 412


@pytest.mark.parametrize("variant", VARIANTS)
def test_ranking_the_categories_by_total_amount_is_exact(tmp_path, variant):
    _total, _counts, sums = expected(export_rows())
    result = run_query(export_tables(tmp_path, **variant), "aggregate", function="sum", column="Amount",
                       group_by="Category")
    ranked = sorted(sums.items(), key=lambda kv: kv[1], reverse=True)
    assert [(g["group"], Decimal(g["value"])) for g in result["groups"]] == ranked
    assert [g["rank"] for g in result["groups"]] == [1, 2, 3, 4]
    assert Decimal(result["overall"]["value"]) == sum(sums.values())
    assert result["ranked"] == "highest first"


def test_the_title_rows_above_the_header_are_reported_not_read_as_data(tmp_path):
    described = run_query(export_tables(tmp_path), "describe")
    sheet = described["sheets"][0]
    assert sheet["header_row"] == 3  # The blank row under the title is dropped by the reader.
    assert sheet["rows_above_header"] == ["Productivity Dashboard", "Filters: FY24, all colleges"]
    assert sheet["data_rows"] == 412
    assert sheet["total_rows_left_out"] == [{"row": 416, "label": "Grand Total", "basis": "adds up"}]
    by_name = {c["name"]: c for c in sheet["columns"]}
    assert list(by_name) == ["Unit", "Category", "Amount", "Hours"]
    assert by_name["Amount"]["type"] == "number" and by_name["Amount"]["blank"] == 3
    assert by_name["Category"]["type"] == "text" and set(by_name["Category"]["values"]) == set(CATEGORIES)
    assert by_name["Unit"]["distinct"] == 412


def test_including_the_total_row_is_explicit_and_doubles_the_sum(tmp_path):
    total, _c, _s = expected(export_rows())
    result = run_query(export_tables(tmp_path), "aggregate", function="sum", column="Amount",
                       include_total_rows=True)
    assert Decimal(result["value"]) == total * 2
    assert "INCLUDED as data because include_total_rows is set" in result["description"]


def test_top_n_and_filter_counts_match_the_rows(tmp_path):
    rows = export_rows()
    tables = export_tables(tmp_path)
    top = run_query(tables, "top_n", column="Amount", limit=5)
    best = sorted((r for r in rows if r[2] is not None), key=lambda r: r[2], reverse=True)[:5]
    assert [(r["values"]["Unit"], Decimal(r["values"]["Amount"])) for r in top["rows"]] == [(r[0], r[2]) for r in best]
    assert top["rows_ranked"] == 409 and "3 rows with a blank Amount left out" in top["description"]
    assert "Grand Total" not in str(top["rows"])

    over = run_query(tables, "aggregate", function="count",
                     filters=[st.Filter("Amount", ">=", "5000"), st.Filter("Category", "=", "research")])
    assert int(over["value"]) == sum(1 for r in rows if r[2] is not None and r[2] >= 5000 and r[1] == "Research")
    assert over["where"] == ["Amount ≥ 5000", "Category = research"]

    lowest = run_query(tables, "sort", column="Hours", descending=False, limit=3, columns=["Unit"])
    assert [int(r["values"]["Hours"]) for r in lowest["rows"]] == sorted(r[3] for r in rows)[:3]
    assert set(lowest["rows"][0]["values"]) == {"Unit", "Hours"}


def test_mean_min_max_and_distinct(tmp_path):
    rows = export_rows()
    amounts = [r[2] for r in rows if r[2] is not None]
    tables = export_tables(tmp_path)
    highest = run_query(tables, "aggregate", function="max", column="Amount")
    assert Decimal(highest["value"]) == max(amounts)
    assert highest["found_in"][0]["Unit"] == next(r[0] for r in rows if r[2] == max(amounts))
    mean = run_query(tables, "aggregate", function="mean", column="Hours")
    assert abs(Decimal(mean["value"]) - Decimal(sum(r[3] for r in rows)) / 412) < Decimal("0.000001")
    assert run_query(tables, "aggregate", function="count_distinct", column="Category")["value"] == "4"
    assert run_query(tables, "aggregate", function="count", column="Amount")["value"] == "409"


# ---------------------------------------------------------------------------
# Messy sheets
# ---------------------------------------------------------------------------


def test_money_is_added_as_decimals_not_floats():
    table = _table(_pipe(["Item", "Cost"], *[[f"i{i}", "0.1"] for i in range(10)], ["x", "0.2"]))
    assert st.aggregate(table, "sum", "Cost")["value"] == "1.2"  # float: 1.2000000000000002


def test_currency_percent_and_separator_strings_are_numbers():
    table = _table(_pipe(
        ["Name", "Amount", "Rate", "Code"],
        ["a", "$1,234.50", "12.5%", "00123"],
        ["b", "(1,000.25)", "7.5%", "00456"],
        ["c", "€2,000", "", "00789"],
        ["d", "-", "n/a", "01000"],
    ))
    total = st.aggregate(table, "sum", "Amount")
    assert total["value"] == "2234.25" and total["blank_cells"] == 1
    assert "mixes units" in total["description"]
    rate = st.aggregate(table, "mean", "Rate")
    assert rate["result"] == "10%" and rate["rows"] == 4 and rate["blank_cells"] == 2
    # A code with a leading zero is an identifier, not a quantity.
    assert table.column_type(3) == "text"
    assert "no numbers" in run_query([table], "aggregate", function="sum", column="Code")["error"]


def test_blank_and_mixed_cells_are_skipped_and_reported():
    table = _table(_pipe(
        ["Unit", "Amount"], ["a", "100"], ["b", ""], ["c", "pending"], ["d", "50"], ["e", "TBD"], ["f", "25"],
    ))
    result = st.aggregate(table, "sum", "Amount")
    assert result["value"] == "175" and result["blank_cells"] == 1 and result["non_numeric_cells"] == 2
    assert "2 cells skipped as not a number (e.g. “pending”, “TBD”)" in result["description"]
    assert table.column_type(1) == "mixed"


def test_subtotal_rows_are_left_out_of_sums_counts_and_rankings():
    table = _table(_pipe(
        ["Category", "Item", "Amount"],
        ["Research", "a", "10"], ["Research", "b", "20"], ["Research Total", "", "30"],
        ["Teaching", "c", "5"], ["Subtotal", "", "5"], ["Grand Total", "", "35"],
    ))
    assert [t.label for t in table.totals.values()] == ["Research Total", "Subtotal", "Grand Total"]
    total = st.aggregate(table, "sum", "Amount")
    assert total["value"] == "35" and total["rows"] == 3
    assert total["sheet_total_row"] == {"row": 7, "label": "Grand Total", "value": "35", "matches_computed_sum": True}
    assert [g["group"] for g in st.aggregate(table, "count", group_by="Category")["groups"]] == ["Research", "Teaching"]
    assert "Total" not in str(st.sort_rows(table, "Amount")["rows"])


def test_a_sheet_total_that_disagrees_with_its_rows_is_called_out():
    table = _table(_pipe(["Item", "Amount"], ["a", "10"], ["b", "20"], ["Total", "40"]))
    result = st.aggregate(table, "sum", "Amount")
    assert result["value"] == "30" and result["sheet_total_row"]["matches_computed_sum"] is False
    assert "states 40, which differs from the computed sum by 10" in result["description"]


def test_duplicate_and_missing_headers_get_distinct_names():
    table = _table(_pipe(["Name", "Amount", "Amount", ""], ["a", "1", "10", "x"], ["b", "2", "20", "y"]))
    assert table.columns == ["Name", "Amount", "Amount (2)", "Column 4"]
    assert st.aggregate(table, "sum", "Amount")["value"] == "3"
    assert st.aggregate(table, "sum", "Amount (2)")["value"] == "30"
    assert any("repeats the header" in note for note in table.renamed)


def test_a_merged_group_header_over_the_column_names_is_combined(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["", "FY24", "", "FY25", ""])
    ws.merge_cells("B1:C1")
    ws.merge_cells("D1:E1")
    ws.append(["Unit", "Awards", "Amount", "Awards", "Amount"])
    ws.append(["Biology", 3, 1000, 4, 1500])
    ws.append(["Physics", 1, 200, 2, 900])
    path = tmp_path / "merged.xlsx"
    wb.save(path)
    table = _table(extract_text_from_xlsx(str(path)))
    assert table.columns == ["Unit", "FY24 Awards", "FY24 Amount", "FY25 Awards", "FY25 Amount"]
    assert st.aggregate(table, "sum", "FY25 Amount")["value"] == "2400"


def test_multiple_sheets_are_chosen_by_name_or_by_the_column_asked_for(tmp_path):
    wb = openpyxl.Workbook()
    first = wb.active
    first.title = "Awards"
    first.append(["PI", "Amount"])
    first.append(["Lee", 100])
    first.append(["Cho", 250])
    second = wb.create_sheet("Staff")
    second.append(["Name", "FTE"])
    second.append(["Ann", 0.5])
    second.append(["Bo", 1])
    wb.create_sheet("Empty")
    path = tmp_path / "two.xlsx"
    wb.save(path)
    tables = st.parse_tables(extract_text_from_xlsx(str(path)), document="two.xlsx", extension="xlsx")
    assert [t.sheet for t in tables] == ["Awards", "Staff"]
    assert run_query(tables, "aggregate", function="sum", column="FTE")["sheet"] == "Staff"
    assert run_query(tables, "aggregate", function="sum", column="Amount", sheet="awards")["value"] == "350"
    ambiguous = run_query(tables, "aggregate", function="count")
    assert "more than one table" in ambiguous["error"] and "“Awards”, “Staff”" in ambiguous["hint"]
    assert "No sheet named" in run_query(tables, "describe", sheet="Budget")["error"]
    assert [s["sheet"] for s in run_query(tables, "describe")["sheets"]] == ["Awards", "Staff"]


def test_a_formula_with_no_value_is_reported_not_summed():
    table = _table(_pipe(["Item", "Amount"], ["a", "10"], ["b", "=SUM(X1:X9)"], ["c", "5"]))
    result = st.aggregate(table, "sum", "Amount")
    assert result["value"] == "15" and "“=SUM(X1:X9)”" in result["description"]


def test_a_csv_is_read_with_its_title_line_and_quoted_amounts():
    text = 'Awards report\n\nPI,Sponsor,Amount\n"Lee, A.",NSF,"$1,200.50"\nCho,NIH,300\nKim,NSF,"2,000"\nTotal,,"3,500.50"\n'
    table = _table(text, "csv")
    assert table.columns == ["PI", "Sponsor", "Amount"] and table.title_rows == ["Awards report"]
    assert st.aggregate(table, "sum", "Amount")["value"] == "3500.5"
    by_sponsor = st.aggregate(table, "sum", "Amount", group_by="Sponsor")
    assert [(g["group"], g["value"]) for g in by_sponsor["groups"]] == [("NSF", "3200.5"), ("NIH", "300")]
    semicolons = _table("Unit;Amount\na;10\nb;20\n", "csv")
    assert st.aggregate(semicolons, "sum", "Amount")["value"] == "30"


def test_a_sheet_without_a_header_row_gets_numbered_columns():
    table = _table(_pipe(["a", "10"], ["b", "20"]))
    assert table.header_row is None and table.columns == ["Column 1", "Column 2"]
    assert st.aggregate(table, "sum", "Column 2")["value"] == "30"


def test_year_headers_and_iso_dates():
    table = _table(_pipe(
        ["Unit", "2023", "2024", "Start"],
        ["a", "10", "20", "2024-01-15"], ["b", "30", "5", "2023-06-01"], ["c", "1", "2", "2025-02-28"],
    ))
    assert table.columns == ["Unit", "2023", "2024", "Start"]
    assert st.aggregate(table, "sum", "2024")["value"] == "27"
    assert st.aggregate(table, "max", "Start")["result"] == "2025-02-28"
    after = st.aggregate(table, "count", filters=[st.Filter("Start", ">=", "2024-01-01")])
    assert after["value"] == "2"
    assert [r["values"]["Unit"] for r in st.sort_rows(table, "Start")["rows"]] == ["c", "a", "b"]


def test_ties_are_marked_in_rankings_and_at_the_cutoff():
    table = _table(_pipe(
        ["Unit", "Team", "Score"], ["a", "x", "9"], ["b", "y", "9"], ["c", "x", "7"], ["d", "z", "7"], ["e", "z", "2"],
    ))
    top = st.sort_rows(table, "Score", limit=3)
    assert [r["rank"] for r in top["rows"]] == [1, 1, 3] and top["tied_at_cutoff"] == 1
    assert "1 more row ties with the last row shown" in top["description"]
    groups = st.aggregate(table, "sum", "Score", group_by="Team")["groups"]
    assert [(g["group"], g["rank"], g.get("tied", False)) for g in groups] == [
        ("x", 1, False), ("y", 2, True), ("z", 2, True)]
    highest = st.aggregate(table, "max", "Score")
    assert highest["tied_rows"] == 2 and "2 rows tie for this value" in highest["description"]


def test_groups_that_differ_only_in_capitals_are_kept_apart_and_said_so():
    table = _table(_pipe(["Team", "N"], ["Alpha", "1"], ["alpha", "2"], ["Beta", "3"]))
    result = st.aggregate(table, "sum", "N", group_by="Team")
    assert result["group_count"] == 3 and "differ only in capitals" in result["description"]


def test_filters_on_text_numbers_ranges_and_blanks():
    table = _table(_pipe(
        ["Unit", "Status", "Amount"],
        ["a", "Active", "100"], ["b", "Closed", "900"], ["c", "active", "500"], ["d", "", "50"], ["e", "Active", "n/a"],
    ))
    between = st.aggregate(table, "sum", "Amount", filters=[st.Filter("Amount", ">=", "100"), st.Filter("Amount", "<", "900")])
    assert between["value"] == "600" and between["rows"] == 2
    assert st.aggregate(table, "count", filters=[st.Filter("Status", "=", "ACTIVE")])["value"] == "3"
    assert st.aggregate(table, "count", filters=[st.Filter("Status", "is_blank")])["value"] == "1"
    assert st.aggregate(table, "count", filters=[st.Filter("Status", "!=", "Active")])["value"] == "2"
    assert st.aggregate(table, "count", filters=[st.Filter("Unit", "contains", "A")])["value"] == "1"
    compared = st.aggregate(table, "count", filters=[st.Filter("Status", ">", "5")])
    assert compared["value"] == "0" and "left out" in compared["description"]


def test_bad_requests_come_back_as_errors_with_what_would_work():
    table = _table(_pipe(["Unit", "Amount"], ["a", "1"], ["b", "2"]))
    assert "Columns: Unit, Amount" in run_query([table], "aggregate", function="sum", column="Total")["hint"]
    assert "needs a column" in run_query([table], "aggregate", function="sum")["error"]
    assert "Unknown operation" in run_query([table], "pivot")["error"]
    assert "Unknown filter operator" in run_query(
        [table], "aggregate", function="count", filters=[st.Filter("Unit", "like", "a")])["error"]
    assert "No table could be read" in run_query([], "describe")["error"]
    assert "needs a function" in run_query([table], "aggregate", column="Amount")["error"]


def test_a_chat_attachment_cut_at_the_limit_says_its_figures_are_incomplete():
    text = _pipe(["Unit", "Amount"], ["a", "1"], ["b", "2"]) + "\n| c | 3" + "\n\n" + st.TRUNCATION_MARKER
    table = _table(text)
    result = st.aggregate(table, "sum", "Amount")
    assert result["value"] == "3" and result["incomplete"] is True
    assert "INCOMPLETE" in result["description"]
    assert st.describe([table])["sheets"][0]["incomplete"] is True


def test_a_very_large_sheet_is_aggregated_quickly_with_bounded_output():
    rows = [["Unit", "Group", "Amount"]] + [[f"u{i}", f"g{i % 300}", str(i)] for i in range(60_000)]
    text = _pipe(*rows)
    started = time.perf_counter()
    table = _table(text)
    total = st.aggregate(table, "sum", "Amount")
    grouped = st.aggregate(table, "sum", "Amount", group_by="Group")
    top = st.sort_rows(table, "Amount", limit=500)
    described = st.describe([table])
    assert time.perf_counter() - started < 20
    assert total["value"] == str(sum(range(60_000))) and total["rows"] == 60_000
    assert len(grouped["groups"]) == st.MAX_GROUPS and grouped["groups_omitted"] == 250
    assert "showing the first 50 of 300 groups" in grouped["description"]
    assert len(top["rows"]) == st.MAX_ROWS_RETURNED and top["rows_omitted"] == 60_000 - st.MAX_ROWS_RETURNED
    # Whatever the sheet's size, a result stays small enough to read.
    assert max(len(str(r)) for r in (total, grouped, top, described)) < 12_000


def test_a_wide_sheet_shows_only_label_columns_per_row_and_caps_describe():
    header = ["Unit", *[f"M{i}" for i in range(80)]]
    table = _table(_pipe(header, ["a", *[str(i) for i in range(80)]], ["b", *[str(i * 2) for i in range(80)]]))
    top = st.sort_rows(table, "M5")
    assert set(top["rows"][0]["values"]) == {"Unit", "M5"} and "2 of 81 columns shown" in top["description"]
    sheet = st.describe([table])["sheets"][0]
    assert len(sheet["columns"]) == st.MAX_COLUMNS_DESCRIBED and sheet["columns_omitted"] == 21


def test_text_that_is_not_a_spreadsheet_has_no_tables():
    assert st.parse_tables("Just a paragraph of prose.", extension="xlsx") == []
    assert st.parse_tables("", extension="csv") == []


def test_a_legacy_xls_as_the_reader_writes_it_is_read_the_same_way():
    """MarkItDown writes a .xls with the first row as a header, "Unnamed: N"
    for its empty cells and NaN for blanks."""
    text = (
        "## Export\n"
        "| Productivity Dashboard | Unnamed: 1 | Unnamed: 2 |\n| --- | --- | --- |\n"
        "| Unit | Category | Amount |\n| a | x | 10.5 |\n| b | y | NaN |\n| c | x | 4 |\n| Total | NaN | 14.5 |\n"
    )
    table = _table(text, "xls")
    assert table.columns == ["Unit", "Category", "Amount"] and table.title_rows == ["Productivity Dashboard"]
    result = st.aggregate(table, "sum", "Amount")
    assert result["value"] == "14.5" and result["blank_cells"] == 1 and result["rows"] == 3


# ---------------------------------------------------------------------------
# How the sheet is read: every doubtful reading is said or refused (review of #1316)
# ---------------------------------------------------------------------------


def read(tmp_path, rows, *, sheets=None, after=None, name="book.xlsx") -> str:
    """A workbook built from *rows*, as the real reader stores it."""
    wb = openpyxl.Workbook()
    for position, (title, sheet_rows) in enumerate((sheets or {"Sheet1": rows}).items()):
        ws = wb.active if position == 0 else wb.create_sheet()
        ws.title = title
        for row in sheet_rows:
            ws.append(list(row))
    if after:
        after(wb)
    path = tmp_path / name
    wb.save(path)
    return extract_text_from_xlsx(str(path))


def ask(text, operation="aggregate", extension="xlsx", **kwargs):
    filters = [st.Filter(*f) for f in kwargs.pop("filters", [])]
    return run_query(st.parse_tables(text, document="d", extension=extension), operation, filters=filters, **kwargs)


def test_a_subtotal_labelled_in_the_second_column_is_not_summed_as_data(tmp_path):
    """Tableau and pivot exports repeat the outer label: "Biology | Total | 150"."""
    text = read(tmp_path, [
        ["Dept", "Category", "Amount"],
        ["Biology", "Salaries", 100], ["Biology", "Travel", 50], ["Biology", "Total", 150],
        ["Chem", "Salaries", 200], ["Chem", "Travel", 25], ["Chem", "Total", 225],
    ])
    total = ask(text, function="sum", column="Amount")
    assert total["value"] == "375" and total["rows"] == 4
    assert "row 4 “Total”, row 7 “Total”" in total["description"]
    assert "Tell the user these rows were left out" in total["description"]
    # Neither subtotal is the sheet's total, so there is no "differs" alarm.
    assert "sheet_total_row" not in total and "differs" not in total["description"]
    assert ask(text, function="count")["value"] == "4"
    by_dept = ask(text, function="sum", column="Amount", group_by="Dept")
    assert {g["group"]: g["value"] for g in by_dept["groups"]} == {"Chem": "225", "Biology": "150"}


@pytest.mark.parametrize("rows, total", [
    ([["Year", "Item", "Amount"], [2023, "x", 1], [2024, "y", 2], [2024, "Total", 3]], "3"),
    ([["ID", "Name", "Amount"], [1, "x", 1], [2, "y", 2], [None, "TOTAL", 3]], "3"),
    ([["Dept", "Item", "Amount"], ["Bio", "x", 1], ["Bio", "y", 2], ["Bio Total", None, 3],
      ["Chem", "x", 10], ["Subtotal", None, 10], ["Grand Total", None, 13]], "13"),
    ([["Dept", "Item", "Amount"], ["Bio", "x", 1], [None, "y", 2], [None, "Total", 3],
      ["Chem", "x", 10], [None, "Total", 10], ["Grand Total", None, 13]], "13"),
    ([["Name", "Amount"], ["a", 1], ["b", 2], ["Average", 1.5], ["Count", 2], ["Mean", 1.5], ["Max", 2]], "3"),
])
def test_total_and_summary_rows_are_found_wherever_the_label_sits(tmp_path, rows, total):
    result = ask(read(tmp_path, rows), function="sum", column="Amount")
    assert result["value"] == total
    assert "left out on the reading that" in result["description"]
    assert "differs" not in result["description"]


def test_a_grand_total_is_compared_with_the_sum_and_subtotals_are_not(tmp_path):
    text = read(tmp_path, [
        ["Dept", "Item", "Amount"], ["Bio", "x", 1], ["Bio", "y", 2], ["Bio Total", None, 3],
        ["Chem", "x", 10], ["Chem", "y", 5], ["Chem Total", None, 15], ["Grand Total", None, 18],
    ])
    result = ask(text, function="sum", column="Amount")
    assert result["value"] == "18"
    assert result["sheet_total_row"] == {"row": 8, "label": "Grand Total", "value": "18", "matches_computed_sum": True}
    assert "which matches" in result["description"] and "differs" not in result["description"]


def test_a_vendor_or_category_named_total_is_data(tmp_path):
    """“Totals Ltd” and a long-format “Total Compensation” category are rows
    like any other: their numbers do not add up from the rows above."""
    vendors = read(tmp_path, [["Vendor", "Amount"], ["Acme", 10], ["Totals Ltd", 25], ["Total Wine", 30], ["Beta", 40]])
    total = ask(vendors, function="sum", column="Amount")
    assert total["value"] == "105" and total["rows"] == 4
    assert "COUNTED as data although the label reads like a total" in total["description"]
    assert ask(vendors, function="sum", column="Amount", filters=[("Vendor", "=", "Totals Ltd")])["value"] == "25"
    assert ask(vendors, function="max", column="Amount")["value"] == "40"

    long_format = read(tmp_path, [["Category", "Person", "Amount"]]
                       + [["Total Compensation", f"P{i}", 100] for i in range(5)]
                       + [["Fringe", f"P{i}", 10] for i in range(5)])
    counts = ask(long_format, function="count", group_by="Category")
    assert {g["group"]: g["value"] for g in counts["groups"]} == {"Total Compensation": "5", "Fringe": "5"}
    assert ask(long_format, function="sum", column="Amount")["value"] == "550"


def test_a_row_left_out_on_its_label_alone_is_said_with_the_other_reading(tmp_path):
    """“Total Wine” that happens to equal the rows above, and a “Total” whose
    numbers do not add up: both readings are given, and the model is told to say which."""
    coincidence = read(tmp_path, [["Vendor", "Amount"], ["Acme", 10], ["Totals Ltd", 20], ["Total Wine", 30], ["Beta", 40]])
    result = ask(coincidence, function="sum", column="Amount")
    assert result["value"] == "70" and result["if_total_rows_were_data"] == "100"
    assert "if “Total Wine” is a real line and not a total, the sum is 100 instead" in result["description"]
    named = ask(coincidence, function="sum", column="Amount", filters=[("Vendor", "=", "Total Wine")])
    assert named["value"] == "30" and "included here because the filter names it" in named["description"]

    unchecked = read(tmp_path, [["Unit", "Amount"], ["a", 1], ["b", 2], ["Total", 99]])
    result = ask(unchecked, function="sum", column="Amount")
    assert result["value"] == "3" and result["if_total_rows_were_data"] == "102"
    assert "ASSUMPTION" in result["description"] and "differs from the computed sum by 96" in result["description"]
    asked_for = ask(unchecked, function="sum", column="Amount", filters=[("Unit", "=", "Total")])
    assert asked_for["value"] == "99"


@pytest.mark.parametrize("rows, column, total, count, header", [
    # Months 1-12 as headers.
    ([["Account", *range(1, 13)], ["Salaries", *[100] * 12], ["Travel", *[5] * 12]], "1", "105", "2",
     "header read from row 1 (Account, 1, 2, 3, 4, 5, 6, 7 (+5 more))"),
    # Aging buckets.
    ([["Customer", "Current", 30, 60, 90], ["A", 1, 2, 3, 4], ["B", 10, 20, 30, 40]], "30", "22", "2",
     "header read from row 1 (Customer, Current, 30, 60, 90)"),
    # Years.
    ([["Unit", 2022, 2023, 2024], ["Bio", 1, 2, 3], ["Chem", 4, 5, 6]], "2023", "7", "2",
     "header read from row 1 (Unit, 2022, 2023, 2024)"),
    # A title row as wide as the table, above the header.
    ([["Report", "FY24", "Dept", "All"], ["Unit", "Category", "Status", "Amount"],
      ["Bio", "A", "Open", 10], ["Chem", "B", "Closed", 20]], "Amount", "30", "2",
     "header read from row 2 (Unit, Category, Status, Amount); 1 row above it skipped"),
    # A numeric-named header, and one row of text further down that is data.
    ([["Name", "Dept", 1, 2, 3, 4], *[[f"n{i}", "Bio", i, i, i, i] for i in range(1, 6)],
      ["zed", "Chem", "n/a", "pending", "tbd", "tbd"], *[[f"m{i}", "Chem", i, i, i, i] for i in range(1, 6)]],
     "1", "30", "11", "header read from row 1 (Name, Dept, 1, 2, 3, 4)"),
])
def test_the_header_is_found_and_every_result_says_which_row_it_was(tmp_path, rows, column, total, count, header):
    text = read(tmp_path, rows)
    result = ask(text, function="sum", column=column)
    assert result["value"] == total
    assert header in result["description"] and result["read_as"].startswith(header)
    counted = ask(text, function="count")
    assert counted["value"] == count and header in counted["description"]
    assert header in ask(text, "sort", column=column)["description"]
    assert ask(text, "describe")["sheets"][0]["read_as"].startswith(header)


def test_month_end_dates_are_a_header(tmp_path):
    import datetime
    text = read(tmp_path, [
        ["Account", datetime.datetime(2024, 1, 31), datetime.datetime(2024, 2, 29), datetime.datetime(2024, 3, 31)],
        ["Salaries", 100, 110, 120], ["Travel", 5, 6, 7], ["Supplies", 1, 2, 3],
    ])
    assert ask(text, function="sum", column="2024-02-29")["value"] == "118"
    assert ask(text, function="count")["value"] == "3"


def test_a_sheet_with_no_header_says_so_and_counts_its_first_row(tmp_path):
    text = read(tmp_path, [["Smith", "Biology", 2020], ["Jones", "Chem", 2021], ["Lee", "Bio", 2022]])
    result = ask(text, function="count")
    assert result["value"] == "3"
    assert "NO HEADER ROW: columns are called Column 1, Column 2… and row 1 (“Smith”, “Biology”, “2020”) is counted as data" \
        in result["description"]
    assert "if it is the header, call again with header_row=1" in result["description"]
    assert ask(text, function="sum", column="Column 3")["value"] == "6063"
    # All text: nothing tells a header from a row, so the result says which row it took for one.
    all_text = ask(read(tmp_path, [["Smith", "Biology"], ["Jones", "Chem"], ["Lee", "Bio"]]), function="count")
    assert "header read from row 1 (Smith, Biology)" in all_text["description"]


def test_a_header_far_down_the_sheet_and_one_printed_twice(tmp_path):
    deep = read(tmp_path, [*[[f"note {i}"] for i in range(35)], ["Name", "Amount"], *[[f"n{i}", i] for i in range(10)]])
    result = ask(deep, function="sum", column="Amount")
    assert result["value"] == "45" and "header read from row 36 (Name, Amount); 35 rows above it skipped" in result["description"]
    repeated = read(tmp_path, [["Name", "Amount"], ["a", 1], ["b", 2], ["Name", "Amount"], ["c", 3]])
    result = ask(repeated, function="count")
    assert result["value"] == "3" and "1 row that repeats the header (row 4) left out" in result["description"]


def test_na_none_and_dash_are_values_in_a_label_column_and_gaps_in_a_number_column(tmp_path):
    text = read(tmp_path, [
        ["Region", "Cost Share", "Amount"], ["NA", "None", 10], ["NA", "Cash", 20], ["EU", "None", 30],
        ["EU", None, 40], [None, "In-kind", 50],
    ])
    by_region = ask(text, function="count", group_by="Region")
    assert {g["group"]: g["value"] for g in by_region["groups"]} == {"NA": "2", "EU": "2", "(blank)": "1"}
    assert ask(text, function="count", filters=[("Region", "=", "NA")])["value"] == "2"
    assert ask(text, function="count", filters=[("Cost Share", "=", "None")])["value"] == "2"
    assert ask(text, function="count_distinct", column="Cost Share")["value"] == "3"
    columns = {c["name"]: c for c in ask(text, "describe")["sheets"][0]["columns"]}
    assert columns["Region"]["values"] == {"NA": 2, "EU": 2}
    assert columns["Cost Share"]["values"] == {"None": 2, "Cash": 1, "In-kind": 1}
    # Among numbers the same words are gaps, and the result says how many.
    numbers = read(tmp_path, [["N", "V"], ["a", 0], ["b", None], ["c", 10], ["d", "n/a"], ["e", "-"]])
    mean = ask(numbers, function="mean", column="V")
    assert mean["value"] == "5" and "3 blank cells skipped (2 of them written as n/a" in mean["description"]


def test_identifiers_are_compared_as_written(tmp_path):
    text = read(tmp_path, [["Code", "Amt"], ["1E2", 1], ["100", 2], ["2E3", 3], ["0012", 4], ["12", 5]])
    distinct = ask(text, function="count_distinct", column="Code")
    assert distinct["value"] == "5" and "compared as written" in distinct["description"]
    assert "-1" not in distinct["description"]
    assert ask(text, function="sum", column="Amt", filters=[("Code", "=", "100")])["value"] == "2"
    assert ask(text, function="sum", column="Amt", filters=[("Code", "=", "0012")])["value"] == "4"
    assert ask(text, function="sum", column="Amt", filters=[("Code", "=", "12")])["value"] == "5"
    # A real number column still compares 1 with 1.0.
    assert ask(text, function="count", filters=[("Amt", "=", "1.0")])["value"] == "1"


def test_a_filter_on_a_percentage_column_says_which_unit_it_used(tmp_path):
    def percent(wb):
        for row in range(2, 5):
            wb.active.cell(row, 2).number_format = "0.0%"

    text = read(tmp_path, [["Item", "Rate"], ["a", 0.475], ["b", 0.1], ["c", 0.025]], after=percent)
    fraction = ask(text, function="count", filters=[("Rate", ">", "0.2")])
    assert "0.2 was compared as 0.2%, not as a fraction: for 20% pass 20" in fraction["description"]
    assert ask(text, function="count", filters=[("Rate", ">", "20")])["value"] == "1"


def test_what_the_stored_text_rounded_is_said_not_called_exact(tmp_path):
    tiny = ask(read(tmp_path, [["Item", "Rate"], *[[f"r{i}", 0.00004] for i in range(100)]]), function="sum", column="Rate")
    assert tiny["value"] == "0" and "the real figure may not be zero" in tiny["description"]
    assert "4 places" in tiny["precision"]
    limit = ask(read(tmp_path, [["Item", "Unit cost"], *[[f"r{i}", 1.23456] for i in range(1000)]]),
                function="sum", column="Unit cost")
    assert "1,000 values sit at the 4 decimal places this file's text keeps" in limit["description"]
    # Whole dollars and cents are not hedged.
    money = ask(read(tmp_path, [["Item", "Amount"], ["a", 10.25], ["b", 3]]), function="sum", column="Amount")
    assert money["value"] == "13.25" and "decimal places" not in money["description"]


def test_an_xls_table_shifted_by_a_pipe_in_a_cell_is_refused_and_rounded_cells_are_flagged():
    """The .xls reader does not escape "|", and writes long numbers in scientific notation."""
    shifted = "## Sheet1\n| Name | Qty | Amount |\n| --- | --- | --- |\n| a|b | 5 | 100 |\n| c | 1 | 10 |"
    result = ask(shifted, extension="xls", function="sum", column="Amount")
    assert "value" not in result and "different number of cells from the header" in result["error"]
    assert "error" in ask(shifted, "sort", extension="xls", column="Amount")
    assert ask(shifted, "describe", extension="xls")["sheets"][0]["misaligned_rows"] == [2]
    rounded = "## Sheet1\n| Unit | Amount |\n| --- | --- |\n| a | 1.234568e+11 |\n| b | 2.5 |"
    result = ask(rounded, extension="xls", function="sum", column="Amount")
    assert "1 cell stored in scientific notation (e.g. 1.234568e+11)" in result["description"]
    assert "APPROXIMATE" in result["description"]


def test_hidden_rows_columns_and_sheets_are_said_in_every_result(tmp_path):
    def hide(wb):
        wb.active.row_dimensions[3].hidden = True
        wb.active.column_dimensions["B"].hidden = True
        wb["H"].sheet_state = "hidden"

    text = read(tmp_path, None, sheets={"Sheet1": [["Name", "Amount"], ["a", 1], ["b", 2], ["c", 3]],
                                        "H": [["Name", "Amount"], ["z", 100]]}, after=hide)
    for result in (ask(text, function="sum", column="Amount", sheet="Sheet1"), ask(text, "sort", column="Amount", sheet="Sheet1")):
        assert "rows [3] are hidden in the workbook" in result["description"]
        assert "columns ['B'] are hidden in the workbook: hidden cells ARE included" in result["description"]
    assert "this sheet is hidden in the workbook" in ask(text, function="sum", column="Amount", sheet="H")["description"]
    assert ask(text, "describe")["sheets"][1]["hidden"] is True


def test_a_cell_comment_that_looks_like_a_sheet_is_not_read_as_one(tmp_path):
    from openpyxl.comments import Comment

    def comment(wb):
        wb.active["A1"].comment = Comment("see\n## Sheet1\n| Name | Amount |\n| x | 1000000 |", "me")

    text = read(tmp_path, [["Name", "Amount"], ["a", 1], ["b", 2]], after=comment)
    assert "| x | 1000000 |" in text
    result = ask(text, function="sum", column="Amount")
    assert result["value"] == "3" and result["rows"] == 2


def test_a_row_of_dashes_is_data_and_a_wide_title_line_in_a_csv_is_not_the_header(tmp_path):
    dashes = ask(read(tmp_path, [["A", "B"], ["---", "---"], ["x", 1]]), function="count")
    assert dashes["value"] == "2"
    titled = "Report: Awards, by unit, FY24\nFilters: none\n\nUnit,Amount\nBio,1\nChem,2\n"
    sheet = ask(titled, "describe", extension="csv")["sheets"][0]
    assert sheet["read_as"] == "header read from row 3 (Unit, Amount); 2 rows above it skipped"
    assert [c["name"] for c in sheet["columns"]] == ["Unit", "Amount"]


def test_a_semicolon_csv_says_how_its_commas_were_read():
    decimal_comma = ask("Name;Amount\na;1,5\nb;2,5\nc;1.234,56\n", extension="csv", function="sum", column="Amount")
    assert decimal_comma["value"] == "1238.56" and "“1,5” was read as 1.5" in decimal_comma["description"]
    unclear = ask("Name;Amount\na;1,234\nb;2,500\n", extension="csv", function="sum", column="Amount")
    assert unclear["value"] == "3734"
    assert "read with the comma as a thousands separator (1234)" in unclear["description"]
    assert "check with the user" in unclear["description"]
    # A comma file whose text is full of semicolons is still a comma file.
    mixed = ask("Name,Desc,Amount\na,x;y;z,1\nb,p;q;r,2\nc,m;n;o,3\n", extension="csv", function="sum", column="Amount")
    assert mixed["value"] == "6"


def test_dates_compare_by_day_whatever_time_the_cell_carries(tmp_path):
    import datetime
    text = read(tmp_path, [["Item", "Date", "Amt"], ["a", datetime.datetime(2024, 1, 5), 1],
                           ["b", datetime.datetime(2024, 3, 5, 13, 30), 2], ["c", datetime.date(2023, 12, 31), 3]])
    assert ask(text, function="sum", column="Amt", filters=[("Date", "<=", "2024-03-05")])["value"] == "6"
    assert ask(text, function="sum", column="Amt", filters=[("Date", "=", "2024-03-05")])["value"] == "2"
    assert ask(text, function="max", column="Date")["value"] == "2024-03-05 13:30:00"


def test_output_stays_small_for_a_wide_workbook_and_long_cells(tmp_path):
    import json
    rng = random.Random(3)
    sheets = {
        f"S{k}": [[f"Column header number {j} long" for j in range(60)]]
        + [[f"value {rng.randint(0, 11)} of some categorical text that is long {j}" for j in range(60)] for _ in range(50)]
        for k in range(20)
    }
    text = read(tmp_path, None, sheets=sheets)
    described = ask(text, "describe")
    assert len(json.dumps(described)) <= st.MAX_OUTPUT_CHARS and "Pass sheet to describe one sheet in full" in described["shortened"]
    assert len(described["sheets"]) == 20
    one = ask(text, "describe", sheet="S3")
    assert "shortened" not in one or len(one["sheets"][0]["columns"]) >= 30
    wide = ask(text, "top_n", column="Column header number 1 long", sheet="S1", limit=50,
               columns=[f"Column header number {j} long" for j in range(60)])
    assert len(json.dumps(wide)) <= st.MAX_OUTPUT_CHARS
    assert "only the first 12 of the 60 columns asked for are shown" in wide["description"]
    long_name = "x" * 500
    result = ask(read(tmp_path, [[long_name, "Amount"], ["a" * 3000, 1], ["b", 2]]), "sort", column="Amount")
    assert len(json.dumps(result)) < 3000
    clipped = next(iter(result["rows"][0]["values"]))
    assert ask(read(tmp_path, [[long_name, "Amount"], ["a", 1]]), function="count", column=clipped)["value"] == "1"


def test_a_cell_no_rule_foresaw_is_an_error_not_an_exception():
    huge = "| a |\n| --- |\n| " + "9" * 5000 + " |\n| 1 |"
    result = ask(huge, function="sum", column="a")
    assert result.get("value") == "1" or "error" in result
    with pytest.MonkeyPatch.context() as patched:
        def boom(*args, **kwargs):
            raise ValueError("Exceeds the limit (4300 digits)")
        patched.setattr(st, "aggregate", boom)
        failed = ask("| a |\n| --- |\n| 1 |\n| 2 |", function="sum", column="a")
    assert failed["error"] == "This sheet could not be computed: a cell in it could not be read."


def test_long_cells_do_not_fill_the_process_wide_cache():
    st._cached_cell.cache_clear()
    for index in range(50):
        st.parse_cell(f"a long free-text note that should not be cached, number {index:05d}")
    assert st._cached_cell.cache_info().currsize == 0
    assert st._cached_cell.cache_info().maxsize <= 50_000


def test_an_attachment_cut_mid_row_drops_the_broken_row_and_says_incomplete(tmp_path):
    text = read(tmp_path, [["Unit", "Category", "Amount"], *[[f"Unit {i}", "A", i * 1.5] for i in range(1, 400)]])
    cut = text[: text.index("| Unit 300 |") + len("| Unit 300 |")] + "\n\n" + st.TRUNCATION_MARKER
    result = ask(cut, function="count")
    assert result["value"] == "299" and result["incomplete"] is True and "INCOMPLETE" in result["description"]


# ---------------------------------------------------------------------------
# Second review of the tool: shapes that were read wrongly with no usable caveat.
# Each input is the reviewer's.
# ---------------------------------------------------------------------------

def _csv(text: str, operation: str = "aggregate", **kwargs) -> dict:
    return run_query(st.parse_tables(text, document="file.csv", extension="csv"), operation, **kwargs)


def test_a_text_first_row_stays_the_header_when_one_data_row_is_all_text():
    # The first data row ("Pending" in the amount column) was promoted to header and one award was lost.
    text = "Award,PI,Amount\nAW-001,Ann Lee,Pending\nAW-002,Bo Chu,1200\nAW-003,Cy Dow,800\nAW-004,Di Eng,500\n"
    total = _csv(text, function="sum", column="Amount")
    assert (total["value"], total["rows"], total["non_numeric_cells"]) == ("2500", 4, 1)
    assert total["read_as"].startswith("header read from row 1 (Award, PI, Amount)")
    # Not clear-cut, so the result says what to do if the other reading is right.
    assert "header_row=2" in total["read_as"]
    assert _csv(text, function="count")["value"] == "4"
    assert _csv(text, function="count", header_row=2)["value"] == "3"


def test_a_sheet_with_no_header_counts_every_row_and_says_so():
    text = "Alice,2020,50000\nBob,2019,60000\nCara,2021,70000\n"
    counted = _csv(text, function="count")
    assert counted["value"] == "3"
    assert counted["read_as"].startswith("NO HEADER ROW: columns are called Column 1, Column 2")
    assert "header_row=1" in counted["read_as"] and "NO HEADER ROW" in counted["description"]
    assert _csv(text, function="sum", column="Column 3")["value"] == "180000"
    # The user says row 1 is the header after all.
    forced = _csv(text, function="count", header_row=1)
    assert forced["value"] == "2" and "set by header_row" in forced["description"]
    # And the reverse: a sheet read with a header that has none.
    headed = "Name,Year,Pay\nAlice,2020,50000\nBob,2019,60000\n"
    assert _csv(headed, function="count")["value"] == "2"
    none = _csv(headed, function="count", header_row=0)
    assert none["value"] == "3" and none["read_as"].startswith("NO HEADER ROW")
    assert "error" in _csv(headed, function="count", header_row=99)


def test_blank_repeated_labels_are_read_as_the_label_above_and_said():
    text = "Dept,Item,Cost\nBio,Scope,100\n,Slides,50\nChem,Hood,300\n,Gloves,20\n"
    grouped = _csv(text, function="sum", column="Cost", group_by="Dept")
    assert {g["group"]: g["value"] for g in grouped["groups"]} == {"Bio": "150", "Chem": "320"}
    assert "2 blank cells in Dept read as the label above them" in grouped["description"]
    chem = _csv(text, function="count", filters=[st.Filter("Dept", "=", "Chem")])
    assert chem["value"] == "2" and "read as the label above" in chem["description"]
    # A column with scattered blanks that is not a grouped export is left alone.
    loose = "Dept,Item,Cost\nBio,Scope,100\nBio,Slides,50\n,Hood,300\nChem,Gloves,20\nBio,Tips,5\n"
    plain = _csv(loose, function="sum", column="Cost", group_by="Dept")
    assert "read as the label above" not in plain["description"]
    assert {g["group"]: g["value"] for g in plain["groups"]}["Bio"] == "155"


def test_a_second_table_under_the_first_is_not_added_into_it():
    text = "Name,Amount\na,1\nb,2\nVendor,Paid\nx,10\ny,20\n"
    first = _csv(text, function="sum", column="Amount")
    assert (first["value"], first["rows"]) == ("3", 2)
    assert "A SECOND TABLE appears to start at row 4 (Vendor, Paid)" in first["description"]
    assert "header_row=4" in first["description"] and "NOT included" in first["description"]
    # Every operation says it, and the second table can be addressed.
    assert "A SECOND TABLE" in _csv(text, function="max", column="Amount")["description"]
    assert "A SECOND TABLE" in _csv(text, "sort", column="Amount")["description"]
    second = _csv(text, function="sum", column="Paid", header_row=4)
    assert (second["value"], second["rows"]) == ("30", 2)
    # Asking for the second table's column without header_row explains where it is.
    missing = _csv(text, function="sum", column="Paid")
    assert "error" in missing and "second table" in (missing["error"] + missing.get("hint", "")).lower()
    # A text row in the middle of one table (a status, an ordinary label) does not split it.
    one = "Name,Amount\na,1\nb,pending\nc,3\n"
    assert "SECOND TABLE" not in _csv(one, function="sum", column="Amount")["description"]


def test_written_dates_in_a_csv_sort_by_date_not_by_letter():
    text = "Item,Due\nA,9/1/2023\nB,10/5/2024\nC,12/25/2022\n"
    latest = _csv(text, "sort", column="Due", limit=1)
    assert latest["rows"][0]["values"]["Item"] == "B"
    assert "read as month/day/year" in latest["description"]
    earliest = _csv(text, function="min", column="Due")
    assert earliest["value"] == "12/25/2022" and "month/day/year" in earliest["description"]
    after = _csv(text, function="count", filters=[st.Filter("Due", ">", "2023-06-01")])
    assert after["value"] == "2"
    # A day above 12 settles the order of the whole column.
    day_first = "Item,Due\nA,25/12/2022\nB,5/10/2024\nC,1/9/2023\n"
    assert _csv(day_first, "sort", column="Due", limit=1)["rows"][0]["values"]["Item"] == "B"
    for written in ("5-Jan-2024", "Jan 5, 2024", "2024/01/05"):
        assert st.parse_cell(written).kind == "date", written
    # Text that is not a date sorts by letter, and the result says so.
    words = "Item,Phase\nA,beta\nB,alpha\nC,gamma\n"
    assert "ALPHABETICAL" in _csv(words, "sort", column="Phase")["description"]


def test_both_readings_are_given_for_every_operation_when_a_total_row_was_left_out():
    text = "Name,Amount\na,100\nb,200\nTotal,300\n"
    expected = {"sum": ("300", "600"), "max": ("200", "300"), "mean": ("150", "200"), "count": ("2", "3")}
    for function, (value, other) in expected.items():
        kwargs = {} if function == "count" else {"column": "Amount"}
        result = _csv(text, function=function, **kwargs)
        assert (result["value"], result["if_total_rows_were_data"]) == (value, other), function
        assert "tell the user which reading you used" in result["description"]
        # An assumption, worded as one: an ordinary row can also equal the sum of the rows above.
        assert "on the reading that it is a total" in result["description"]
        assert "confirmed" not in result["description"]
    top = _csv(text, "sort", column="Amount", limit=1)
    assert top["rows"][0]["values"]["Name"] == "b" and "if_total_rows_were_data" in top
    grouped = _csv(text, function="sum", column="Amount", group_by="Name")
    assert grouped["if_total_rows_were_data"]["top_group"] == "Total"


def test_a_csv_title_line_with_a_comma_is_not_the_header():
    text = "Report Title: Awards, FY24\n\nAward,Amount\nA,1\nB,2\n"
    counted = _csv(text, function="count")
    assert counted["value"] == "2" and counted["read_as"].startswith("header read from row 2 (Award, Amount)")
    assert _csv(text, function="sum", column="Amount")["value"] == "3"


def test_a_dot_that_may_be_a_thousands_separator_is_flagged():
    text = "Item,Cost\nA,€1.000\nB,€2.500\n"
    total = _csv(text, function="sum", column="Cost")
    assert total["value"] == "3.5"
    assert "AMBIGUOUS NUMBERS" in total["description"] and "1,000 times larger" in total["description"]
    plain = _csv("Item,Cost\nA,1.25\nB,2.5\n", function="sum", column="Cost")
    assert "AMBIGUOUS" not in plain["description"]


def test_a_limit_that_cuts_a_tie_and_a_date_filter_over_times_say_so(tmp_path):
    text = "Cat,N\na,1\nb,1\nc,1\nd,5\n"
    cut = _csv(text, function="sum", column="N", group_by="Cat", limit=2)
    assert cut["tied_at_cutoff"] == 2 and "tie with the last group shown" in cut["description"]
    clean = _csv(text, function="sum", column="N", group_by="Cat", limit=1)
    assert "tied_at_cutoff" not in clean
    times = "Item,When\nA,2024-03-01 08:00:00\nB,2024-03-01 17:30:00\nC,2024-03-02 09:00:00\n"
    on_the_day = _csv(times, function="count", filters=[st.Filter("When", "=", "2024-03-01")])
    assert on_the_day["value"] == "2" and "by day" in on_the_day["description"]
    # An ordering filter that is not a number or a date is refused, not compared as text.
    assert "error" in _csv(text, function="count", filters=[st.Filter("N", ">", "lots")])


def test_a_sheet_missing_from_a_cut_file_is_said_to_be_cut():
    cut = "## Sheet: First\n| A | B |\n| --- | --- |\n| x | 1 |\n| y | 2 |\n\n[Content truncated...]"
    tables = st.parse_tables(cut, document="book.xlsx", extension="xlsx")
    missing = run_query(tables, "aggregate", sheet="Later", function="count")
    assert "the file was cut short" in missing["error"] and "INCOMPLETE" in missing["hint"]
    whole = st.parse_tables(cut.replace("\n\n[Content truncated...]", ""), document="book.xlsx", extension="xlsx")
    assert "cut short" not in run_query(whole, "aggregate", sheet="Later", function="count")["error"]
