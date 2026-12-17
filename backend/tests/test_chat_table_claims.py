"""A reply's totals, counts and "highest/lowest" are held to the spreadsheet's rows.

#1290: asked which unit had the highest total, chat named the unit with the
second-highest; its figure was that unit's real total, so nothing flagged it.
#1291: a column total and the counts of four categories were wrong, and a
count is not a figure any other check reads.

The check must not fire on a correct answer, so most of this file is correct
replies in the wordings a model uses (``CORRECT``), every one of which must
pass untouched.
"""

import json
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pydantic_ai import Agent, ModelRetry
from pydantic_ai.messages import RetryPromptPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from app.services import spreadsheet_tables as st
from app.services.chat_table_claims import (
    NOTE_HEADING,
    require_table_claims,
    table_claim_issues,
    table_claims_note,
)
from app.services.chat_table_tool import run_query
from tests.test_chat_output import chat_harness as chat_harness
from tests.test_spreadsheet_tables import CATEGORIES, _pipe, expected, export_rows, export_text

# Six units; the two top totals are close (#1290's acceptance sheet).
WIDE_TEXT = _pipe(
    ["Unit", "College", "Awards", "Total", "Hours"],
    ["Biology", "Science", 12, 1204500, 300],
    ["Chemistry", "Science", 9, 1198750, 280],
    ["Physics", "Science", 7, 640000, 150],
    ["History", "Letters", 3, 88000, 40],
    ["English", "Letters", 5, 120500, 75],
    ["Civil Engineering", "Engineering", 12, 990000, 310],
    ["Total", "", 48, 4241750, 1155],
)
# A pivot-style sheet with a subtotal under each category.
SUBTOTAL_TEXT = _pipe(
    ["Category", "Item", "Amount"],
    ["Research", "Stipends", 1200], ["Research", "Travel", 800], ["Research", "Supplies", 500],
    ["Research Total", "", 2500],
    ["Teaching", "Stipends", 900], ["Teaching", "Supplies", 300], ["Teaching Total", "", 1200],
    ["Service", "Travel", 700], ["Service", "Printing", 100], ["Service Total", "", 800],
    ["Grand Total", "", 4500],
)


def money(value: Decimal) -> str:
    return f"${value:,.2f}"


@pytest.fixture(scope="module")
def sheets(tmp_path_factory):
    """wide: one row per unit. long: the 412-row export. subtotal: a pivot."""
    rows = export_rows()
    long_text = export_text(tmp_path_factory.mktemp("export"), rows=rows)
    total, counts, sums = expected(rows)
    long = st.parse_tables(long_text, document="export.xlsx", extension="xlsx")
    ranked = sorted(sums.items(), key=lambda kv: kv[1], reverse=True)
    top = sorted((r for r in rows if r[2] is not None), key=lambda r: r[2], reverse=True)
    hours = {c: sum(r[3] for r in rows if r[1] == c) for c in CATEGORIES}
    return SimpleNamespace(
        wide=st.parse_tables(WIDE_TEXT, document="units.xlsx", extension="xlsx"),
        long=long, long_text=long_text,
        subtotal=st.parse_tables(SUBTOTAL_TEXT, document="pivot.xlsx", extension="xlsx"),
        rows=rows, total=total, counts=counts, sums=sums, ranked=ranked, top=top, hours=hours,
    )


def _issues(sheets, case):
    return table_claim_issues(
        case["reply"], getattr(sheets, case.get("sheet", "wide")),
        user_message=case.get("question", ""), tool_outputs=case.get("tools", ()),
    )


def _kinds(issues):
    return sorted({issue.kind for issue in issues})


# ---------------------------------------------------------------------------
# Wrong replies that must be sent back
# ---------------------------------------------------------------------------


def wrong_cases(s) -> list[dict]:
    counts, ranked = s.counts, s.ranked
    off = {c: counts[c] + d for c, d in zip(CATEGORIES, (-8, 9, -6, 5))}
    second = ranked[1]
    swapped = [ranked[0], ranked[2], ranked[1], ranked[3]]
    grouped = run_query(s.long, "aggregate", function="count", group_by="Category")
    return [
        dict(id="second-highest-named-highest", kinds=["superlative"], question="Which unit has the highest total?",
             reply="Chemistry has the highest total, $1,198,750."),
        dict(id="second-highest-bold", kinds=["superlative"], question="Which unit has the highest total?",
             reply="**Chemistry** has the highest total at **$1,198,750**, followed by Biology ($1,204,500)."),
        dict(id="second-highest-inverted-wording", kinds=["superlative"],
             reply="The unit with the highest total is Chemistry ($1,198,750)."),
        dict(id="second-highest-no-figure", kinds=["superlative"], question="Which unit has the highest total?",
             reply="Chemistry has the highest total of all the units."),
        dict(id="second-highest-with-its-share", kinds=["superlative"],
             reply="Chemistry has the highest total, $1,198,750 (28.3% of all funding)."),
        dict(id="second-highest-rounded", kinds=["superlative"],
             reply="Chemistry has the largest total, about $1.2M."),
        dict(id="lowest-is-wrong-row", kinds=["superlative"], reply="English has the lowest total, $120,500."),
        dict(id="wrong-category-highest", kinds=["superlative"], reply="Letters has the highest total, $208,500."),
        dict(id="wrong-category-most-rows", kinds=["superlative"],
             reply="Engineering has the most rows in the sheet."),
        dict(id="long-second-category-highest", sheet="long", kinds=["superlative"],
             question="Which category has the highest total Amount?",
             reply=f"{second[0]} has the highest total Amount, {money(second[1])}."),
        dict(id="all-counts-drifted", sheet="long", kinds=["figure"], question="How many of each category?",
             reply="Here is the count for each category:\n" + "\n".join(f"- {c}: {off[c]}" for c in CATEGORIES)),
        dict(id="counts-drifted-table", sheet="long", kinds=["figure"], question="Count of 4 categories",
             reply="| Category | Count |\n|---|---|\n" + "\n".join(f"| {c} | {off[c]} |" for c in CATEGORIES)),
        dict(id="one-count-wrong", sheet="long", kinds=["figure"], question="Break the rows down by category.",
             reply="\n".join(f"- **{c}**: {counts[c] + (7 if c == 'Service' else 0)} rows" for c in CATEGORIES)),
        dict(id="rank-table-two-amounts-swapped", sheet="long", kinds=["figure"],
             question="Rank the categories by total Amount",
             reply="| Rank | Category | Total Amount |\n|---|---|---|\n" + "\n".join(
                 f"| {i} | {ranked[i - 1][0]} | {money(swapped[i - 1][1])} |" for i in range(1, 5))),
        dict(id="rank-list-amounts-drifted", sheet="long", kinds=["figure"],
             question="Rank the categories by total Amount",
             reply="\n".join(f"{i}. {c} — {money(v + (Decimal(i * 1500) if i < 4 else 0))}"
                             for i, (c, v) in enumerate(ranked, start=1))),
        dict(id="rank-order-wrong-figures-right", sheet="long", kinds=["order"],
             question="Rank the categories by total Amount",
             reply="\n".join(f"{i}. {c}: {money(v)}" for i, (c, v) in enumerate(swapped, start=1))),
        dict(id="total-wrong", sheet="long", kinds=["total"], question="What's the total of Amount?",
             reply=f"The total Amount is {money(s.total - Decimal('31250.40'))}."),
        dict(id="total-wrong-no-column-in-reply", sheet="long", kinds=["total"], question="Total the Amount column",
             reply=f"**Total:** {money(s.total + 9000)}"),
        dict(id="total-double-counts-the-grand-total-row", sheet="long", kinds=["total"],
             question="What's the total of Amount?", reply=f"The sum of Amount is {money(s.total * 2)}."),
        dict(id="no-total-in-the-document", sheet="long", kinds=["no_total"], question="Total this column",
             reply="The spreadsheet does not include a total for that column, so there is no total in the document."),
        dict(id="breakdown-total-line-wrong", sheet="long", kinds=["figure"], question="How many of each category?",
             reply="\n".join(f"- {c}: {counts[c]}" for c in CATEGORIES) + "\n- **Total**: 400"),
        dict(id="tool-figures-attached-to-the-wrong-category", sheet="long", kinds=["figure"],
             question="How many of each category?", tools=[("query_table", json.dumps(grouped))],
             reply="\n".join(f"- {c}: {counts[o]}" for c, o in zip(CATEGORIES, [CATEGORIES[1], CATEGORIES[0], *CATEGORIES[2:]]))),
        dict(id="top-rows-wrong-amount", sheet="long", kinds=["figure"], question="Top 3 rows by Amount",
             reply="| Unit | Amount |\n|---|---|\n" + "\n".join(
                 f"| {r[0]} | {money(r[2] + (500 if i == 2 else 0))} |" for i, r in enumerate(s.top[:3]))),
        dict(id="subtotal-sheet-wrong-category-highest", sheet="subtotal", kinds=["superlative"],
             reply="Teaching has the highest total Amount, $1,200."),
    ]


def test_every_wrong_reply_is_caught(sheets):
    missed = []
    for case in wrong_cases(sheets):
        found = _kinds(_issues(sheets, case))
        if not set(case["kinds"]) <= set(found):
            missed.append((case["id"], found))
    assert not missed


def test_a_reply_naming_the_second_highest_row_as_highest_is_corrected_in_the_instruction(sheets):
    """#1290 acceptance: the two top totals are $1,204,500 and $1,198,750."""
    issues = table_claim_issues("Chemistry has the highest total, $1,198,750.", sheets.wide,
                                user_message="Which unit has the highest total?")
    assert [i.text for i in issues] == [
        "Chemistry is not the highest for Total: it has 1,198,750, the second-highest of 6. "
        "The highest is Biology with 1,204,500."
    ]


def test_a_wrong_count_and_a_wrong_total_name_the_right_figures(sheets):
    """#1291 acceptance."""
    counts = sheets.counts
    reply = "\n".join(f"- {c}: {counts[c] + (3 if c == 'Research' else 0)}" for c in CATEGORIES)
    issues = table_claim_issues(reply, sheets.long, user_message="How many of each category?")
    assert [i.text for i in issues] == [
        f"Research, row count: the reply says {counts['Research'] + 3}; the spreadsheet gives {counts['Research']}."
    ]
    issues = table_claim_issues(f"The total Amount is {money(sheets.total - 1000)}.", sheets.long,
                                user_message="What's the total of Amount?")
    assert issues[0].kind == "total"
    assert f"adds up to {sheets.total:,.2f} over 412 rows, leaving out 1 total row" in issues[0].text


# ---------------------------------------------------------------------------
# Correct replies that must never be sent back
# ---------------------------------------------------------------------------


def correct_cases(s) -> list[dict]:
    counts, sums, ranked, total = s.counts, s.sums, s.ranked, s.total
    top = s.top
    most_rows = max(counts, key=lambda c: counts[c])
    most_hours = max(s.hours, key=lambda c: s.hours[c])
    filtered = run_query(s.long, "aggregate", function="count", group_by="Category",
                         filters=[st.Filter("Amount", ">=", "5000")])
    filtered_sum = run_query(s.long, "aggregate", function="sum", column="Amount",
                             filters=[st.Filter("Category", "=", "Research")])
    means = {g["group"]: g["result"] for g in run_query(
        s.long, "aggregate", function="mean", column="Amount", group_by="Category")["groups"]}
    research_over = sum(1 for r in s.rows if r[1] == "Research" and r[2] is not None and r[2] >= 5000)
    wide = [
        # Highest and lowest, in the wordings a model uses.
        dict(reply="Biology has the highest total, $1,204,500."),
        dict(reply="**Biology** has the highest total at **$1,204,500**, narrowly ahead of Chemistry ($1,198,750)."),
        dict(reply="The unit with the highest total is Biology ($1,204,500)."),
        dict(reply="Biology has the highest total, about $1.2M.", question="Which unit has the highest total?"),
        dict(reply="Biology leads with the largest total ($1.20M); Chemistry is close behind at $1.20M."),
        dict(reply="History has the lowest total, $88,000."),
        dict(reply="Biology has the highest total, $1,204,500 (28.4% of all funding)."),
        dict(reply="Chemistry doesn’t have the highest total; at $1,198,750 it is just behind Biology."),
        dict(reply="History has the smallest total of the six units."),
        # Qualified claims are not claims about the whole column.
        dict(reply="Chemistry has the second-highest total, $1,198,750."),
        dict(reply="Chemistry has the next-highest total at $1,198,750."),
        dict(reply="Chemistry has one of the highest totals, $1,198,750."),
        dict(reply="Chemistry's total of $1,198,750 is not the highest; Biology's is."),
        dict(reply="After Biology, Chemistry has the highest total, $1,198,750."),
        dict(reply="Excluding Biology, Chemistry has the highest total ($1,198,750)."),
        dict(reply="Chemistry has a higher total than Physics, which has the lowest of the Science units."),
        # A subset of the rows.
        dict(reply="In the Letters college, English has the highest total, $120,500."),
        dict(reply="English has the highest total, $120,500.", question="Which Letters unit has the highest total?"),
        dict(reply="Among Science units, Physics has the lowest total ($640,000)."),
        # Ties.
        dict(reply="Biology and Civil Engineering are tied for the most awards (12 each)."),
        dict(reply="Civil Engineering has the most awards, 12."),
        dict(reply="Biology has the highest number of awards, 12."),
        # Figures quoted from other columns.
        dict(reply="Civil Engineering has the highest hours (310), while Biology has the highest total ($1,204,500)."),
        dict(reply="Biology has the highest total ($1,204,500) from 12 awards and 300 hours."),
        dict(reply="Civil Engineering logged the most hours, 310, on a total of $990,000."),
        # Derived quantities the sheet does not hold.
        dict(reply="Biology has the highest total per award."),
        dict(reply="Physics has the largest increase, $640,000."),
        dict(reply="Chemistry has the highest average award, $133,194."),
        dict(reply="History has the highest share of Letters hours at 34.8%."),
        # Categories: sums and counts.
        dict(reply="Science has the highest total, $3,043,250."),
        dict(reply="Science has the most units (3)."),
        dict(reply="Engineering has the fewest units, with just Civil Engineering."),
        dict(reply="- Science: $3,043,250\n- Letters: $208,500\n- Engineering: $990,000\n- **Total: $4,241,750**",
             question="Total by college"),
        dict(reply="- Science: 3 units\n- Letters: 2 units\n- Engineering: 1 unit", question="How many units per college?"),
        dict(reply="| College | Units | Total | Share |\n|---|---|---|---|\n| Science | 3 | $3,043,250 | 71.7% |\n"
                   "| Letters | 2 | $208,500 | 4.9% |\n| Engineering | 1 | $990,000 | 23.3% |"),
        dict(reply="| College | Average Total |\n|---|---|\n| Science | $1,014,416.67 |\n| Letters | $104,250 |\n"
                   "| Engineering | $990,000 |"),
        dict(reply="| College | Total per award |\n|---|---|\n| Science | $108,687.50 |\n| Letters | $26,062.50 |\n"
                   "| Engineering | $82,500 |"),
        dict(reply="| College | Awards |\n|---|---|\n| Science | 28 |\n| Letters | 8 |\n| Engineering | 12 |"),
        dict(reply="- Science: 21\n- Letters: 8\n- Engineering: 12",
             question="How many awards does each college have excluding Physics?"),
        dict(reply="- Science: 2\n- Letters: 0\n- Engineering: 1", question="How many units in each college have over 250 hours?"),
        dict(reply="- Science: $2.4M\n- Letters: $0\n- Engineering: $0.99M", question="Total by college for units with more than 250 hours"),
        # Rows listed with their own cells, rounded or in other units.
        dict(reply="| Unit | Total |\n|---|---|\n| Biology | $1,204,500 |\n| Chemistry | $1,198,750 |\n| Civil Engineering | $990,000 |",
             question="Top 3 units by total"),
        dict(reply="1. Biology — $1.20M\n2. Chemistry — $1.20M\n3. Civil Engineering — $990K", question="Rank the top three units"),
        dict(reply="| Unit | Total ($K) |\n|---|---|\n| Biology | 1,204.5 |\n| Chemistry | 1,198.75 |\n| Physics | 640 |"),
        dict(reply="| Unit | Total | Hours | Total per hour |\n|---|---|---|---|\n| Biology | $1,204,500 | 300 | $4,015 |\n"
                   "| Chemistry | $1,198,750 | 280 | $4,281.25 |\n| Physics | $640,000 | 150 | $4,266.67 |"),
        dict(reply="| Unit | Projected Total |\n|---|---|\n| Biology | $1,264,725 |\n| Chemistry | $1,258,687.50 |\n| Physics | $672,000 |",
             question="Project each unit's total with 5% growth"),
        dict(reply="Biology: $1,204,500 across 12 awards.\nChemistry: $1,198,750 across 9 awards.\nPhysics: $640,000 across 7 awards."),
        # Totals of a column.
        dict(reply="The total across all units is $4,241,750."),
        dict(reply="Total awards: 48."),
        dict(reply="The grand total is about $4.2M.", question="What's the total?"),
        dict(reply="The sheet's Total row gives $4,241,750, which matches the sum of the six units."),
        dict(reply="Total hours are 1,155 and total awards are 48."),
        dict(reply="Science's total is $3,043,250."),
        dict(reply="The combined total for Biology and Chemistry is $2,403,250."),
        dict(reply="The total for the two Letters units is $208,500.", question="What is the total for Letters?"),
        dict(reply="The total budget request this year is $5,000,000, per the notice.", question="What is the total request?"),
        dict(reply="The sheet has no total for effort, since it does not track effort.", question="What's the effort?"),
        dict(reply="There are 6 units in total."),
    ]
    long = [
        dict(reply="\n".join(f"- {c}: {counts[c]}" for c in CATEGORIES), question="How many of each category?"),
        dict(reply="| Category | Count |\n|---|---|\n" + "\n".join(f"| {c} | {counts[c]} |" for c in CATEGORIES)
                   + "\n| **Total** | **412** |", question="Count of 4 categories"),
        dict(reply="\n".join(f"- **{c}** — {counts[c]} rows, {money(sums[c])}" for c in CATEGORIES)),
        dict(reply="| Rank | Category | Total Amount |\n|---|---|---|\n" + "\n".join(
            f"| {i} | {c} | {money(v)} |" for i, (c, v) in enumerate(ranked, start=1)),
            question="Rank the categories by total Amount"),
        dict(reply="\n".join(f"{i}. {c}: ${v / 1000:,.1f}K" for i, (c, v) in enumerate(ranked, start=1)),
             question="Rank the categories by total Amount"),
        dict(reply="\n".join(f"{i}. {c}: {money(v)}" for i, (c, v) in enumerate(reversed(ranked), start=1)),
             question="Rank the categories from lowest to highest total Amount"),
        dict(reply="\n".join(f"{i}. {c}: {money(sums[c])}" for i, c in enumerate(CATEGORIES, start=1)),
             question="List the total Amount for each category"),
        dict(reply=f"{ranked[0][0]} has the highest total Amount, {money(ranked[0][1])}."),
        dict(reply=f"{ranked[-1][0]} has the lowest total Amount ({money(ranked[-1][1])})."),
        dict(reply=f"{most_rows} has the most rows ({counts[most_rows]})."),
        dict(reply=f"{most_hours} has the highest total Hours, {s.hours[most_hours]:,}."),
        dict(reply=f"The total Amount is {money(total)}.", question="What's the total of Amount?"),
        dict(reply=f"**Total Amount:** {money(total)} (sum of Amount over 412 rows; 3 blank cells skipped).",
             question="Total this column"),
        dict(reply=f"The total is roughly ${total / 1_000_000:.2f} million.", question="What's the total of Amount?"),
        dict(reply=f"The Amount column adds up to ${total:,.0f}.", question="Total the Amount column"),
        dict(reply=f"The sheet has no separate subtotal rows, but its Grand Total row shows {money(total)}, "
                   "which matches the sum of the rows.", question="Is there a total?"),
        dict(reply=f"There is no total row for Hours in my summary, but the total Amount is {money(total)}.",
             question="Total the Amount column"),
        dict(reply=f"Total Amount for Research is {money(sums['Research'])}.", question="What is the total Amount for Research?"),
        dict(reply=f"Rows in Research total {filtered_sum['result']}.", question="Sum of Amount for Research",
             tools=[("query_table", json.dumps(filtered_sum))]),
        dict(reply="Rows with Amount of at least $5,000:\n" + "\n".join(
            f"- {g['group']}: {g['value']}" for g in filtered["groups"]),
            question="How many rows per category?", tools=[("query_table", json.dumps(filtered))]),
        dict(reply="\n".join(f"- {g['group']}: {g['value']}" for g in filtered["groups"]),
             question="How many of each category are over $5,000?"),
        dict(reply=f"Research has {research_over} rows of $5,000 or more.", question="How many Research rows are over 5000?"),
        dict(reply="| Category | Average Amount |\n|---|---|\n" + "\n".join(f"| {c} | ${means[c]} |" for c in CATEGORIES),
             question="Average Amount by category"),
        dict(reply="\n".join(f"- {c}: {s.hours[c]:,} hours" for c in CATEGORIES), question="Total Hours by category"),
        dict(reply=f"{top[0][0]} has the highest Amount, {money(top[0][2])}."),
        dict(reply=f"The top three rows by Amount are {top[0][0]} ({money(top[0][2])}), {top[1][0]} "
                   f"({money(top[1][2])}) and {top[2][0]} ({money(top[2][2])})."),
        dict(reply="| Unit | Category | Amount |\n|---|---|---|\n" + "\n".join(
            f"| {r[0]} | {r[1]} | {money(r[2])} |" for r in top[:5]), question="Top 5 rows by Amount"),
        dict(reply="\n".join(f"- {c}: {counts[c]} unique units" for c in CATEGORIES),
             question="How many unique instances occurred for each category?"),
        dict(reply="\n".join(f"- {c}: {round(counts[c] / 412 * 100, 1)}" for c in CATEGORIES),
             question="What percent of rows is each category?"),
        dict(reply="\n".join(f"- {c}: {counts[c] - 10}" for c in CATEGORIES),
             question="How many of each category in FY2024 only?"),
        dict(reply="The four categories are Research, Teaching, Service and Outreach.", question="What categories are there?"),
        dict(reply="Research and Teaching are the two categories with the most activity overall."),
    ]
    subtotal = [
        dict(reply="- Research: $2,500\n- Teaching: $1,200\n- Service: $800\n- Grand total: $4,500", question="Total by category"),
        dict(reply="Research has the highest total Amount, $2,500."),
        dict(reply="The total Amount is $4,500.", question="What's the total of Amount?"),
        dict(reply="The Research subtotal is $2,500 and the grand total is $4,500."),
        dict(reply="| Category | Items | Amount |\n|---|---|---|\n| Research | 3 | $2,500 |\n| Teaching | 2 | $1,200 |\n| Service | 2 | $800 |"),
        dict(reply="Service has the lowest total Amount at $800, and the fewest items along with Teaching."),
    ]
    return ([dict(c, sheet="wide") for c in wide] + [dict(c, sheet="long") for c in long]
            + [dict(c, sheet="subtotal") for c in subtotal])


def test_no_correct_reply_is_sent_back(sheets):
    """The adversarial set: correct answers in many wordings. Zero may fire."""
    cases = correct_cases(sheets)
    fired = [(case["reply"][:70], [i.text for i in _issues(sheets, case)]) for case in cases if _issues(sheets, case)]
    assert len(cases) >= 90
    assert fired == []


def test_the_checks_do_not_read_a_sheet_cut_short_or_text_that_is_not_a_table(sheets):
    cut = st.parse_tables(WIDE_TEXT + "\n\n" + st.TRUNCATION_MARKER, document="units.xlsx", extension="xlsx")
    assert table_claim_issues("Chemistry has the highest total, $1,198,750.", cut) == []
    assert table_claim_issues("Chemistry has the highest total, $1,198,750.", []) == []
    assert table_claim_issues("", sheets.wide) == []


def test_a_label_in_two_sheets_is_not_guessed_between(sheets):
    other = st.parse_tables(_pipe(["Unit", "Total"], ["Chemistry", 5], ["Biology", 1]), document="b.xlsx", extension="xlsx")
    assert table_claim_issues("Chemistry has the highest total, $1,198,750.", [*sheets.wide, *other]) == []


def test_the_check_is_quick_on_a_large_sheet():
    import time

    rows = [["Unit", "Group", "Amount"]] + [[f"u{i}", f"g{i % 40}", str(i)] for i in range(40_000)]
    tables = st.parse_tables(_pipe(*rows), document="big.xlsx", extension="xlsx")
    reply = "u39999 has the highest Amount, 39,999.\n" + "\n".join(f"- g{i}: 1,000" for i in range(40))
    started = time.perf_counter()
    issues = table_claim_issues(reply, tables, user_message="How many rows in each group?")
    assert time.perf_counter() - started < 20
    assert issues == []  # 1,000 rows in each of 40 groups, and u39999 is the maximum.


# ---------------------------------------------------------------------------
# Held-out sets: correct replies written after the check, on sheets it was
# not tuned on. Five of the first 120 fired before the rules were tightened
# (a comparison line read as a figure, a list ranked by its other figure, a
# question in thousands, "its highest year", a lower-case filter); none may.
# ---------------------------------------------------------------------------

YEARS_TEXT = _pipe(
 ["Sponsored Awards by Department"],
 ["Department","FY22","FY23","FY24","Total"],
 ["Plant Sciences",410000,455000,502000,1367000],
 ["Animal Sciences",380000,465000,498000,1343000],
 ["Soil & Water",220000,210000,260000,690000],
 ["Food Science",95000,120000,101000,316000],
 ["Extension",50000,50000,50000,150000],
 ["Total",1155000,1300000,1411000,3866000])
GRANTS_TEXT = _pipe(
 ["PI","Sponsor","Status","Award Amount","Indirect Rate","Start"],
 ["Alvarez","NSF","Active","$450,000.00","52.5%","2023-07-01"],
 ["Baker","NIH","Active","$1,250,000.00","52.5%","2022-09-01"],
 ["Chen","NSF","Closed","$98,500.00","26%","2021-01-15"],
 ["Diaz","USDA","Active","$310,250.50","30%","2024-03-01"],
 ["Evans","NIH","Pending","$1,249,000.00","52.5%","2025-01-01"],
 ["Foster","DOE","Active","$780,000.00","52.5%","2023-10-01"],
 ["Gupta","NSF","Active","$450,000.00","52.5%","2024-08-15"],
 ["Hall","USDA","Closed","$75,000.00","30%","2020-06-01"],
)
YEARS_CORRECT = [
 ("Which department has the highest total?", "Plant Sciences has the highest total, $1,367,000, just ahead of Animal Sciences at $1,343,000."),
 ("Which department has the highest total?", "**Plant Sciences** — $1,367,000 over the three years."),
 ("Who was highest in FY23?", "Animal Sciences had the highest FY23 figure, $465,000."),
 ("Who was highest in FY24?", "In FY24, Plant Sciences was highest at $502,000, with Animal Sciences close behind at $498,000."),
 ("", "Animal Sciences had the highest FY23 ($465,000) but Plant Sciences has the highest three-year total ($1,367,000)."),
 ("lowest?", "Extension has the lowest total ($150,000), flat at $50,000 each year."),
 ("", "Soil & Water has the third-highest total, $690,000."),
 ("total for FY24?", "The FY24 total is $1,411,000."),
 ("grand total", "The grand total across FY22–FY24 is $3,866,000."),
 ("", "FY22: $1,155,000\nFY23: $1,300,000\nFY24: $1,411,000\nTotal: $3,866,000"),
 ("show me the totals", "| Department | Total |\n|---|---|\n| Plant Sciences | $1,367,000 |\n| Animal Sciences | $1,343,000 |\n| Soil & Water | $690,000 |\n| Food Science | $316,000 |\n| Extension | $150,000 |\n| **Total** | **$3,866,000** |"),
 ("growth?", "| Department | FY22 | FY24 | Change |\n|---|---|---|---|\n| Plant Sciences | $410,000 | $502,000 | +$92,000 |\n| Animal Sciences | $380,000 | $498,000 | +$118,000 |\n| Soil & Water | $220,000 | $260,000 | +$40,000 |"),
 ("growth?", "Animal Sciences had the largest growth from FY22 to FY24 ($118,000)."),
 ("", "Plant Sciences: $410,000 → $455,000 → $502,000 (total $1,367,000)"),
 ("", "The two largest departments, Plant Sciences and Animal Sciences, make up $2,710,000 of the $3,866,000 total (70.1%)."),
 ("Rank by FY24", "1. Plant Sciences — $502,000\n2. Animal Sciences — $498,000\n3. Soil & Water — $260,000\n4. Food Science — $101,000\n5. Extension — $50,000"),
 ("average per year?", "- Plant Sciences: $455,667 per year\n- Animal Sciences: $447,667 per year\n- Soil & Water: $230,000 per year"),
 ("", "Food Science peaked in FY23 at $120,000, its highest year."),
 ("which had the smallest FY22", "Extension had the smallest FY22 amount: $50,000."),
 ("", "Total sponsored awards rose from $1,155,000 in FY22 to $1,411,000 in FY24."),
]

GRANTS_CORRECT = [
 ("Which PI has the largest award?", "Baker has the largest award, $1,250,000, just above Evans's $1,249,000."),
 ("Which PI has the largest award?", "**Baker** — $1,250,000.00 (NIH, Active). Evans is $1,000 behind."),
 ("", "The largest Award Amount is $1,250,000.00 (Baker); the smallest is $75,000.00 (Hall)."),
 ("", "Hall has the smallest award amount: $75,000."),
 ("which sponsor funds the most", "NIH has the highest total Award Amount, $2,499,000.00, from two awards."),
 ("which sponsor has the most awards", "NSF has the most awards (3)."),
 ("", "NSF has the most awards (3), but NIH has the largest total ($2,499,000)."),
 ("Total award amount?", "The total Award Amount is $4,662,750.50 across 8 awards."),
 ("Total award amount?", "**$4,662,750.50** — the sum of the Award Amount column over 8 rows."),
 ("total active?", "Active awards total $3,240,250.50 (Alvarez, Baker, Diaz, Foster and Gupta)."),
 ("by sponsor", "| Sponsor | Awards | Total Award Amount |\n|---|---|---|\n| NIH | 2 | $2,499,000.00 |\n| NSF | 3 | $998,500.00 |\n| DOE | 1 | $780,000.00 |\n| USDA | 2 | $385,250.50 |\n| **Total** | **8** | **$4,662,750.50** |"),
 ("by status", "- Active: 5 awards, $3,240,250.50\n- Closed: 2 awards, $173,500.00\n- Pending: 1 award, $1,249,000.00"),
 ("how many by status", "Active: 5\nClosed: 2\nPending: 1"),
 ("", "Alvarez and Gupta are tied at $450,000."),
 ("", "Chen has the lowest indirect rate, 26%."),
 ("", "Most awards carry the 52.5% rate; Chen (26%) has the lowest."),
 ("rank sponsors", "1. NIH — $2.50M\n2. NSF — $998.5K\n3. DOE — $780K\n4. USDA — $385.3K"),
 ("", "Evans's pending award ($1,249,000) would be the second-largest if funded."),
 ("newest?", "Evans has the latest start date, 2025-01-01."),
 ("", "The NSF total is $998,500 across Alvarez, Chen and Gupta."),
 ("how many NSF awards are active?", "Two NSF awards are active: Alvarez and Gupta ($450,000 each, $900,000 together)."),
 ("", "Baker's $1,250,000 is the highest; at a 52.5% rate that implies roughly $656,250 in indirect costs."),
 ("average award", "The average Award Amount is $582,843.81."),
 ("", "Sponsor counts: NSF 3, NIH 2, USDA 2, DOE 1."),
 ("What is the total for NIH and NSF?", "NIH and NSF together total $3,497,500.00."),
 ("", "| PI | Award Amount |\n|---|---|\n| Baker | $1,250,000.00 |\n| Evans | $1,249,000.00 |\n| Foster | $780,000.00 |"),
 ("", "Top award: Baker, $1.25M. Runner-up: Evans, $1.249M."),
 ("", "USDA has the smallest average award, $192,625.25."),
 ("Which active PI has the largest award?", "Baker has the largest award, $1,250,000.00."),
 ("Which pending PI has the largest award?", "Evans has the largest award, $1,249,000.00."),
]
GRANTS_CORRECT += [
 ("How many active awards does each sponsor have?", "- NSF: 2\n- NIH: 1\n- USDA: 1\n- DOE: 1"),
 ("Awards per sponsor in thousands", "- NSF: 998.5\n- NIH: 2,499\n- USDA: 385.3\n- DOE: 780"),
]
WIDE_CORRECT_MORE = [
 ("Which unit has the highest total?", "Looking at the Total column, **Biology** comes out on top with **$1,204,500**. Chemistry is a close second at $1,198,750 — a gap of only $5,750."),
 ("Which unit has the highest total?", "Biology ($1,204,500).\n\nFor context, the next three are:\n- Chemistry: $1,198,750\n- Civil Engineering: $990,000\n- Physics: $640,000"),
 ("Which unit has the highest total?", "The highest total is $1,204,500, for Biology."),
 ("Check again", "You're right to ask — I rechecked. Biology has the highest total ($1,204,500), not Chemistry ($1,198,750)."),
 ("lowest?", "The lowest is History at $88,000; English is next at $120,500."),
 ("", "Ranked by Total, highest to lowest:\n\n1. Biology — $1,204,500\n2. Chemistry — $1,198,750\n3. Civil Engineering — $990,000\n4. Physics — $640,000\n5. English — $120,500\n6. History — $88,000"),
 ("Rank the units by hours", "| # | Unit | Hours |\n|---|---|---|\n| 1 | Civil Engineering | 310 |\n| 2 | Biology | 300 |\n| 3 | Chemistry | 280 |\n| 4 | Physics | 150 |\n| 5 | English | 75 |\n| 6 | History | 40 |"),
 ("", "Chemistry's total ($1,198,750) is the highest of any unit with fewer than 10 awards."),
 ("", "Within Science, Biology has the highest total ($1,204,500) and Physics the lowest ($640,000)."),
 ("Which college has the most awards?", "Science has the most awards, 28, followed by Engineering (12) and Letters (8)."),
 ("Which college has the most awards?", "Science, with 28 awards across its three units."),
 ("", "Civil Engineering is the only Engineering unit, and it has the highest hours of any unit (310)."),
 ("", "The largest single total is Biology's $1,204,500, about 28% of the $4,241,750 grand total."),
 ("What's the total?", "The Total column sums to **$4,241,750** across the 6 units (the sheet's own Total row agrees)."),
 ("What's the total?", "$4,241,750."),
 ("Sum the hours", "Total hours: 1,155 (300 + 280 + 150 + 40 + 75 + 310)."),
 ("Sum the awards column", "The Awards column adds up to 48."),
 ("total for science?", "Science units total $3,043,250: Biology $1,204,500, Chemistry $1,198,750 and Physics $640,000."),
 ("", "Without Physics, the total drops to $3,601,750."),
 ("", "If History and English were merged, their combined total would be $208,500, still the lowest."),
 ("How many units have more than 10 awards?", "Two units have more than 10 awards: Biology (12) and Civil Engineering (12)."),
 ("How many units per college?", "| College | Units |\n|---|---|\n| Science | 3 |\n| Letters | 2 |\n| Engineering | 1 |\n| **Total** | **6** |"),
 ("Average total by college", "- Science: $1,014,416.67 average\n- Letters: $104,250.00 average\n- Engineering: $990,000.00 average"),
 ("", "| Unit | Awards | Total | Avg per award |\n|---|---|---|---|\n| Biology | 12 | $1,204,500 | $100,375 |\n| Chemistry | 9 | $1,198,750 | $133,194 |\n| Physics | 7 | $640,000 | $91,429 |\n| History | 3 | $88,000 | $29,333 |\n| English | 5 | $120,500 | $24,100 |\n| Civil Engineering | 12 | $990,000 | $82,500 |"),
 ("Compare Biology and Chemistry", "- Biology: $1,204,500, 12 awards, 300 hours\n- Chemistry: $1,198,750, 9 awards, 280 hours\n\nBiology has the higher total by $5,750."),
 ("", "Biology and Chemistry are nearly tied for the top spot; Biology is ahead by $5,750."),
 ("", "The top two units (Biology and Chemistry) account for $2,403,250 of the total."),
 ("", "Chemistry has the highest total among units with under 300 hours."),
 ("What would totals be with a 10% cut?", "| Unit | Total after 10% cut |\n|---|---|\n| Biology | $1,084,050 |\n| Chemistry | $1,078,875 |\n| Physics | $576,000 |"),
 ("Who has the least hours", "History has the least hours (40)."),
]

HELD_OUT_WRONG = [
    ("years", "Which department has the highest total?", "Animal Sciences has the highest total, $1,343,000."),
    ("years", "Who was highest in FY24?", "Animal Sciences had the highest FY24 amount, $498,000."),
    ("years", "", "Food Science has the lowest total, $316,000."),
    ("grants", "Which PI has the largest award?", "Evans has the largest award, $1,249,000."),
    ("grants", "", "NSF has the highest total Award Amount, $998,500."),
    ("grants", "how many by status", "Active: 4\nClosed: 3\nPending: 1"),
    ("grants", "Total award amount?", "The total Award Amount is $4,587,750.50."),
    ("grants", "", "USDA has the fewest awards (2)."),
]


@pytest.fixture(scope="module")
def held_out(sheets):
    return {
        "years": st.parse_tables(YEARS_TEXT, document="awards.xlsx", extension="xlsx"),
        "grants": st.parse_tables(GRANTS_TEXT, document="grants.xlsx", extension="xlsx"),
        "wide": sheets.wide,
    }


def test_no_held_out_correct_reply_is_sent_back(held_out):
    cases = ([("years", q, a) for q, a in YEARS_CORRECT] + [("grants", q, a) for q, a in GRANTS_CORRECT]
             + [("wide", q, a) for q, a in WIDE_CORRECT_MORE])
    fired = [(a[:70], [i.text for i in table_claim_issues(a, held_out[sheet], user_message=q)])
             for sheet, q, a in cases if table_claim_issues(a, held_out[sheet], user_message=q)]
    assert len(cases) >= 80
    assert fired == []


@pytest.mark.parametrize("sheet,question,reply", HELD_OUT_WRONG)
def test_held_out_wrong_replies_are_caught(held_out, sheet, question, reply):
    assert table_claim_issues(reply, held_out[sheet], user_message=question)


def test_a_title_row_above_the_header_does_not_hide_the_columns(held_out):
    assert held_out["years"][0].columns == ["Department", "FY22", "FY23", "FY24", "Total"]
    assert held_out["years"][0].title_rows == ["Sponsored Awards by Department"]


def long_held_out(s) -> list[tuple[str, str]]:
    """Full-length answers about the 412-row export, as a model writes them."""
    rows, total, counts, sums, ranked, hours, top = s.rows, s.total, s.counts, s.sums, s.ranked, s.hours, s.top
    low = sorted((r for r in rows if r[2] is not None), key=lambda r: r[2])
    g_sum = run_query(s.long, "aggregate", function="sum", column="Amount", group_by="Category")
    g_cnt = run_query(s.long, "aggregate", function="count", group_by="Category")
    share = {c: sums[c] / total * 100 for c in CATEGORIES}
    return [
     ("What's the total of Amount?", f"The **total Amount is {money(total)}**.\n\nThis is the sum of Amount over 412 rows (409 numbers); 3 blank cells were skipped. The sheet's own Grand Total row states the same figure."),
     ("Total this column", f"Summing the Amount column gives {money(total)} (412 data rows, 3 of them blank)."),
     ("how many of each category", "Here's the breakdown of the 412 rows by Category:\n\n" + "\n".join(f"- **{g['group']}**: {g['value']} rows" for g in g_cnt["groups"]) + "\n\nThat accounts for all 412 rows."),
     ("Count of 4 categories", "There are 4 categories:\n\n| Category | Rows |\n|---|---|\n" + "\n".join(f"| {g['group']} | {g['value']} |" for g in g_cnt["groups"])),
     ("Rank the 4 categories and give amounts for each", "Ranked by total Amount:\n\n" + "\n".join(f"{g['rank']}. **{g['group']}** — ${g['result']} ({g['rows']} rows)" for g in g_sum["groups"]) + f"\n\nTogether they total {money(total)}."),
     ("Rank the categories", "| Rank | Category | Total Amount | Share |\n|---|---|---|---|\n" + "\n".join(f"| {i} | {c} | {money(v)} | {share[c]:.1f}% |" for i,(c,v) in enumerate(ranked,1))),
     ("", f"{ranked[0][0]} leads at {money(ranked[0][1])}; {ranked[1][0]} is second at {money(ranked[1][1])}, {money(ranked[0][1]-ranked[1][1])} behind."),
     ("which category is smallest", f"{ranked[-1][0]} is the smallest category by total Amount, at {money(ranked[-1][1])}."),
     ("", f"The highest single Amount is {money(top[0][2])} ({top[0][0]}, {top[0][1]}); the lowest is {money(low[0][2])} ({low[0][0]})."),
     ("top 5", "The five largest amounts:\n\n" + "\n".join(f"{i}. {r[0]} ({r[1]}): {money(r[2])}" for i, r in enumerate(top[:5], 1))),
     ("bottom 3", "\n".join(f"- {r[0]}: {money(r[2])}" for r in low[:3])),
     ("Hours by category", "| Category | Total Hours | Rows |\n|---|---|---|\n" + "\n".join(f"| {c} | {hours[c]:,} | {counts[c]} |" for c in CATEGORIES)),
     ("", f"Average Amount per row is {money((total/409).quantize(Decimal('0.01')))} across the 409 rows with a value."),
     ("how many rows", "The sheet has 412 data rows, plus a Grand Total row."),
     ("", f"Research accounts for {counts['Research']} of the 412 rows ({counts['Research']/412*100:.1f}%)."),
     ("", "\n".join(f"- {c}: {counts[c]} rows, averaging {money((sums[c]/max(1,sum(1 for r in rows if r[1]==c and r[2] is not None))).quantize(Decimal('0.01')))}" for c in CATEGORIES)),
     ("Total Amount by category, in thousands", "\n".join(f"- {c}: {sums[c]/1000:,.1f}" for c in CATEGORIES)),
     ("What is the difference between the top two categories?", f"- {ranked[0][0]}: {money(ranked[0][1])}\n- {ranked[1][0]}: {money(ranked[1][1])}\n- Difference: {money(ranked[0][1]-ranked[1][1])}"),
     ("How many rows have a blank amount?", "3 rows have a blank Amount (Unit 6, Unit 51 and Unit 100)."),
     ("", f"Excluding the 3 blank cells, the Amount column totals {money(total)}."),
    ]


def staff_held_out():
    """A staff list: 36 people, four departments, a Status column to filter on."""
    import random
    from collections import Counter, defaultdict

    rng = random.Random(5)
    depts = ["Finance","IT","Legal","Facilities"]
    people = []
    for i in range(36):
        people.append([f"Employee {chr(65+i%26)}{i}", rng.choice(depts), rng.choice(["Active","Active","Active","Leave"]), rng.randrange(42000, 130000, 500), rng.choice([1,1,1,0.5,0.75]), f"20{rng.randint(10,24)}-0{rng.randint(1,9)}-1{rng.randint(0,9)}"])
    tables = st.parse_tables(_pipe(["Name","Dept","Status","Salary","FTE","Start Date"], *people), document="staff.csv.xlsx", extension="xlsx")
    cnt = Counter(p[1] for p in people)
    sal = defaultdict(int)
    for p in people:
        sal[p[1]] += p[3]
    tot_sal = sum(p[3] for p in people)
    top = sorted(people, key=lambda p: -p[3])
    act = Counter(p[1] for p in people if p[2] == "Active")
    dr = sorted(depts, key=lambda d: -sal[d])
    dc = sorted(depts, key=lambda d: -cnt[d])
    fte = defaultdict(Decimal)
    for p in people:
        fte[p[1]] += Decimal(str(p[4]))

    def m(v):
        return f"${v:,.0f}"

    correct = [
     ("How many people in each department?", "\n".join(f"- {d}: {cnt[d]}" for d in depts) + f"\n\nTotal: {len(people)} employees."),
     ("Headcount by dept", "| Dept | Headcount |\n|---|---|\n" + "\n".join(f"| {d} | {cnt[d]} |" for d in dc)),
     ("How many active in each department?", "\n".join(f"- {d}: {act[d]} active" for d in depts)),
     ("Total salary?", f"Total Salary across all 36 employees is {m(tot_sal)}."),
     ("Total salary by dept, ranked", "\n".join(f"{i}. {d}: {m(sal[d])}" for i, d in enumerate(dr, 1))),
     ("", f"{dr[0]} has the highest total Salary, {m(sal[dr[0]])}."),
     ("", f"{dc[0]} has the most rows ({cnt[dc[0]]})." if cnt[dc[0]] != cnt[dc[1]] else "Two departments tie for the most rows."),
     ("Who is paid the most?", f"{top[0][0]} has the highest Salary, {m(top[0][3])} ({top[0][1]})."),
     ("Top 3 salaries", "\n".join(f"{i}. {p[0]} — {m(p[3])}" for i, p in enumerate(top[:3], 1))),
     ("lowest paid?", f"The lowest Salary is {m(top[-1][3])}, for {top[-1][0]}."),
     ("FTE by dept", "| Dept | FTE | Headcount |\n|---|---|---|\n" + "\n".join(f"| {d} | {fte[d]} | {cnt[d]} |" for d in depts)),
     ("average salary by dept", "\n".join(f"- {d}: {m(sal[d]/cnt[d])} average Salary" for d in depts)),
     ("", f"{top[0][0]} earns {m(top[0][3])}, {m(top[0][3]-top[1][3])} more than {top[1][0]}."),
     ("How many are on leave?", f"{sum(1 for p in people if p[2]=='Leave')} employees are on Leave; the other {sum(1 for p in people if p[2]=='Active')} are Active."),
     ("", "\n".join(f"- {s}: {n}" for s, n in Counter(p[2] for p in people).items())),
     ("Salary total for Finance", f"Finance salaries total {m(sal['Finance'])} across {cnt['Finance']} people."),
     ("", f"Highest-paid in IT: {max((p for p in people if p[1]=='IT'), key=lambda p: p[3])[0]} ({m(max(p[3] for p in people if p[1]=='IT'))})."),
     ("who started first", f"{min(people, key=lambda p: p[5])[0]} has the earliest Start Date, {min(p[5] for p in people)}."),
     ("", f"With a 3% raise, total Salary would be {m(tot_sal*1.03)}."),
     ("How many earn over 100k by dept?", "\n".join(f"- {d}: {sum(1 for p in people if p[1]==d and p[3]>100000)}" for d in depts)),
    ]
    wrong = [
        ("How many people in each department?", "\n".join(f"- {d}: {cnt[d]+2}" for d in depts)),
        ("Total salary?", f"Total Salary is {m(tot_sal-44000)}."),
        ("", f"{dr[1]} has the highest total Salary, {m(sal[dr[1]])}."),
        ("Who is paid the most?", f"{top[1][0]} has the highest Salary, {m(top[1][3])}."),
    ]
    return tables, correct, wrong


def test_no_held_out_answer_about_the_export_or_a_staff_list_is_sent_back(sheets):
    long_cases = long_held_out(sheets)
    staff, staff_cases, staff_wrong = staff_held_out()
    fired = [(a[:70], [i.text for i in table_claim_issues(a, tables, user_message=q)])
             for tables, cases in ((sheets.long, long_cases), (staff, staff_cases))
             for q, a in cases if table_claim_issues(a, tables, user_message=q)]
    assert len(long_cases) + len(staff_cases) >= 40
    assert fired == []
    assert all(table_claim_issues(a, staff, user_message=q) for q, a in staff_wrong)


# ---------------------------------------------------------------------------
# The note under a reply
# ---------------------------------------------------------------------------


def test_the_note_lists_only_a_wrong_highest_or_lowest(sheets):
    note = table_claims_note("Chemistry has the highest total, $1,198,750.", sheets.wide)
    assert NOTE_HEADING in note and "The highest is Biology with 1,204,500." in note
    counts = "\n".join(f"- {c}: 1" for c in CATEGORIES)
    assert table_claims_note(counts, sheets.long, user_message="How many of each category?") == ""
    assert table_claims_note("Biology has the highest total, $1,204,500.", sheets.wide) == ""


async def _reply(chat_harness, answer, question="Which unit has the highest total?"):
    chat_harness.conversation.get_file_attachments.return_value = [
        SimpleNamespace(filename="units.xlsx", file_type=".xlsx", content=WIDE_TEXT),
    ]

    async def respond(messages, info):
        yield answer

    chunks = await chat_harness.run(Agent(FunctionModel(stream_function=respond)), message=question)
    return "".join(c["content"] for c in chunks if c.get("kind") == "text")


async def test_a_reply_that_still_names_the_wrong_row_reaches_the_user_with_a_note(chat_harness):
    reply = await _reply(chat_harness, "Chemistry has the highest total, $1,198,750.")
    assert NOTE_HEADING in reply
    assert "Chemistry is not the highest for Total" in reply and "The highest is Biology with 1,204,500." in reply


async def test_a_correct_reply_reaches_the_user_unmarked(chat_harness):
    assert NOTE_HEADING not in await _reply(chat_harness, "Biology has the highest total, $1,204,500.")


# ---------------------------------------------------------------------------
# The send-back
# ---------------------------------------------------------------------------


def _agent(replies):
    async def model(messages, info: AgentInfo):
        retried = any(isinstance(p, RetryPromptPart) for p in messages[-1].parts)
        yield replies[1] if retried and len(replies) > 1 else replies[0]

    agent = Agent(FunctionModel(stream_function=model), deps_type=SimpleNamespace)
    agent.output_validator(require_table_claims)
    return agent


async def _run(agent, deps, question):
    async with agent.iter(question, deps=deps) as run:
        async for node in run:
            if Agent.is_model_request_node(node) or Agent.is_call_tools_node(node):
                async with node.stream(run.ctx) as stream:
                    async for _ in stream:
                        pass
    return run.result


def _deps(text=WIDE_TEXT, name="units.xlsx", question=""):
    return SimpleNamespace(
        context_document_uuids=[], documents_read=[], attachment_names=[name], attachment_texts=[text],
        table_claims_retry_used=False, table_cache={}, user_message=question,
    )


async def test_a_wrong_highest_is_sent_back_once_and_corrected_before_the_user_sees_it():
    question = "Which unit has the highest total?"
    wrong, right = "Chemistry has the highest total, $1,198,750.", "Biology has the highest total, $1,204,500."
    deps = _deps(question=question)
    result = await _run(_agent([wrong, right]), deps, question)
    assert result.output == right and deps.table_claims_retry_used
    retry = next(p for m in result.all_messages() for p in m.parts if isinstance(p, RetryPromptPart))
    assert "The highest is Biology with 1,204,500." in retry.content
    assert "query_table" in retry.content


async def test_a_wrong_count_and_total_are_sent_back_and_corrected(sheets):
    question = "How many of each category? Then give the total."
    right = "\n".join(f"- {c}: {sheets.counts[c]}" for c in CATEGORIES) + f"\n\nThe total Amount is {money(sheets.total)}."
    wrong = "\n".join(f"- {c}: {sheets.counts[c] + 4}" for c in CATEGORIES) + f"\n\nThe total Amount is {money(sheets.total - 5000)}."
    deps = _deps(sheets.long_text, "export.xlsx", question)
    result = await _run(_agent([wrong, right]), deps, question)
    assert result.output == right
    retry = next(p for m in result.all_messages() for p in m.parts if isinstance(p, RetryPromptPart))
    assert f"Research, row count: the reply says {sheets.counts['Research'] + 4}; the spreadsheet gives {sheets.counts['Research']}." in retry.content
    assert "Total of Amount: the reply says" in retry.content


async def test_a_correct_reply_is_not_sent_back_and_a_second_wrong_one_is_not_looped():
    question = "Which unit has the highest total?"
    right, wrong = "Biology has the highest total, $1,204,500.", "Chemistry has the highest total, $1,198,750."
    deps = _deps(question=question)
    assert (await _run(_agent([right]), deps, question)).output == right
    assert not deps.table_claims_retry_used
    assert (await _run(_agent([wrong, wrong]), _deps(question=question), question)).output == wrong


async def test_only_spreadsheets_are_recomputed_and_partial_output_is_left_alone():
    wrong = "Chemistry has the highest total, $1,198,750."
    not_a_sheet = _deps(name="units.pdf")
    assert await require_table_claims(SimpleNamespace(deps=not_a_sheet, partial_output=False, messages=[]), wrong) == wrong
    streaming = SimpleNamespace(deps=_deps(), partial_output=True, messages=[])
    assert await require_table_claims(streaming, wrong) == wrong
    with pytest.raises(ModelRetry):
        await require_table_claims(SimpleNamespace(deps=_deps(), partial_output=False, messages=[]), wrong)


async def test_a_library_spreadsheet_attached_to_the_chat_is_recomputed():
    doc = SimpleNamespace(uuid="units", title="units.xlsx", extension="xlsx", raw_text=WIDE_TEXT)
    deps = _deps(name="notes.txt", text="nothing")
    deps.context_document_uuids = ["units"]
    found = SimpleNamespace(to_list=AsyncMock(return_value=[doc]))
    with patch("app.models.document.SmartDocument", SimpleNamespace(find=lambda query: found)):
        with pytest.raises(ModelRetry) as retry:
            await require_table_claims(SimpleNamespace(deps=deps, partial_output=False, messages=[]),
                                       "Chemistry has the highest total, $1,198,750.")
    assert "The highest is Biology" in str(retry.value)


async def test_a_failure_inside_the_check_never_costs_the_reply():
    from app.services.chat_table_claims import ranking_note

    wrong = "Chemistry has the highest total, $1,198,750."
    with patch("app.services.chat_table_claims.table_claim_issues", side_effect=RuntimeError("boom")):
        ctx = SimpleNamespace(deps=_deps(), partial_output=False, messages=[])
        assert await require_table_claims(ctx, wrong) == wrong
        attachment = SimpleNamespace(filename="units.xlsx", content=WIDE_TEXT)
        assert ranking_note(wrong, [], [attachment]) == ""
