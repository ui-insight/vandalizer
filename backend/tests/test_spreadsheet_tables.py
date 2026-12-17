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
        assert "1 total row left out so nothing is counted twice" in result["description"]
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
    assert sheet["total_rows"] == [{"row": 416, "label": "Grand Total"}]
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
    assert "more than one sheet" in ambiguous["error"] and "“Awards”, “Staff”" in ambiguous["hint"]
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
