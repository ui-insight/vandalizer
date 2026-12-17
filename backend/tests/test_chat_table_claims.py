"""A reply's totals, counts and "highest/lowest" are held to the spreadsheet (#1290, #1291).

#1290: asked which unit had the highest total, chat named the unit with the
second-highest; its figure was that unit's real total, so nothing flagged it.
#1291: a column total and the counts of four categories were wrong, and a
count is not a figure any other check reads.

A check that corrects a right answer is worse than none, so the check leans
on what is certain: what ``query_table`` returned this turn, whether it was
called at all, and (only for a question that can mean nothing but the whole
column) the sheet itself. Most of this file is correct replies that must not
be contradicted: subset questions, follow-ups, figures from another document,
negatives.
"""

import json
import random
from collections import Counter
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import openpyxl
import pytest
from pydantic_ai import Agent, ModelRetry
from pydantic_ai.messages import ModelRequest, ModelResponse, RetryPromptPart, TextPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from app.services import chat_table_claims as claims
from app.services import spreadsheet_tables as st
from app.services.answer_sources import within_retry_budget
from app.services.chat_table_claims import (
    COMPUTE_ISSUE,
    NOTE_HEADING,
    figures,
    ranking_note,
    require_table_claims,
    table_claim_issues,
    table_claims_note,
)
from app.services.chat_table_tool import query_table, run_query, table_formulas
from app.services.document_readers import extract_text_from_xlsx
from app.services.hidden_drafts import unseen_draft_retry
from app.services.llm_service import CHAT_OUTPUT_RETRIES
from tests.test_chat_output import chat_harness as chat_harness
from tests.test_spreadsheet_tables import CATEGORIES, expected, export_rows, export_text

# One row per unit, with a Total row. The two top Awarded figures are close,
# two balances are negative, and "Animal Science" contains a college's name.
UNITS = [  # Unit, College, Proposals, Awards, Awarded, Expended, Balance
    ("Plant Sciences", "Agriculture", 14, 9, 2310400, 1975200, 335200),
    ("Animal Science", "Agriculture", 11, 6, 2304950, 2011000, 293950),
    ("Forestry", "Natural Resources", 14, 8, 1480000, 1510250, -30250),
    ("Fisheries", "Natural Resources", 6, 4, 905300, 610000, 295300),
    ("Geology", "Science", 9, 5, 770000, 498000, 272000),
    ("Mathematics", "Science", 4, 2, 151200, 149900, 1300),
    ("Philosophy", "Letters", 3, 1, 42000, 12500, 29500),
    ("Music", "Letters", 5, 2, 61750, 70100, -8350),
]
DEPARTMENTS = ["Biological Sciences", "Chemistry", "Civil Engineering", "Psychology", "English"]
SPONSORS = ["NIH", "NSF", "USDA", "DOE", "State of Idaho"]
PIS = ["Alvarez", "Brandt", "Chen", "Dube", "Eriksen", "Farouk", "Gupta", "Hale", "Ito", "Jensen", "Kowalski", "Lindqvist"]


def award_rows():
    rng = random.Random(1316)
    rows = []
    for department, weight in zip(DEPARTMENTS, [16, 11, 9, 7, 3]):
        for _ in range(weight):
            amount = rng.choice([25, 40, 60, 75, 90, 120, 150, 185, 240, 310, 420, 515]) * 1000 + rng.randrange(0, 999)
            rows.append((f"AW-{1001 + len(rows)}", rng.choice(PIS[:8] if department != "English" else PIS[8:]),
                         department, rng.choice(SPONSORS), rng.choice(["Active", "Closed", "Pending"]),
                         rng.choice([2023, 2024, 2025]), amount, round(amount * rng.choice([0, 0.1, 0.26, 0.475]), 2)))
    return rows


AWARDS = award_rows()
AWARDED = {u[0]: u[4] for u in UNITS}
AWARDED_TOTAL = sum(AWARDED.values())
AMOUNT_TOTAL = sum(r[6] for r in AWARDS)
FEDERAL = sum(r[6] for r in AWARDS if r[3] != "State of Idaho")


def money(value, places: int = 0) -> str:
    return f"${value:,.{places}f}"


def _save(tmp, name, sheets) -> str:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows in sheets:
        ws = wb.create_sheet(title)
        for row in rows:
            ws.append(list(row))
    path = tmp / name
    wb.save(path)
    return extract_text_from_xlsx(str(path))


class Book:
    def __init__(self, text: str, name: str) -> None:
        self.text, self.name = text, name
        self.tables = st.parse_tables(text, document=name, extension="xlsx")

    def tool(self, operation: str, **kwargs) -> tuple[str, str]:
        """A real ``query_table`` result for this book, as the validator sees it."""
        kwargs["filters"] = [st.Filter(*f) for f in kwargs.get("filters", [])]
        result = run_query(self.tables, operation, **kwargs)
        assert "error" not in result, result
        return ("query_table", json.dumps(result, default=str))


@pytest.fixture(scope="module")
def books(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("claims")
    unit_header = ("Unit", "College", "Proposals", "Awards", "Awarded", "Expended", "Balance")
    unit_total = ("Total", None, *(sum(u[i] for u in UNITS) for i in range(2, 7)))
    award_header = ("Award ID", "PI", "Department", "Sponsor", "Status", "Fiscal Year", "Amount", "F&A")
    award_total = ("Grand Total", None, None, None, None, None, AMOUNT_TOTAL, round(sum(r[7] for r in AWARDS), 2))
    total, counts, sums = expected(export_rows())
    return SimpleNamespace(
        units=Book(_save(tmp, "units.xlsx", [("Summary", [unit_header, *UNITS, unit_total])]), "units.xlsx"),
        awards=Book(_save(tmp, "awards.xlsx", [("Awards", [
            ("Sponsored Awards Report",), ("Filter: Fiscal Year 2023-2025; all sponsors",), award_header, *AWARDS, award_total,
        ])]), "awards.xlsx"),
        awards_no_total=Book(_save(tmp, "awards2.xlsx", [("Awards", [award_header, *AWARDS])]), "awards.xlsx"),
        staff=Book(_save(tmp, "staff.xlsx", [
            ("FY24", [("Category", "Budget", "Actual"), ("Salaries", 410000, 402300), ("Travel", 22000, 30150)]),
            ("Staff", [("Name", "Office", "Salary", "Start Year"), ("Omar Reyes", "Pre-Award", 74800, 2015),
                       ("Ruth Abara", "Compliance", 112000, 2011), ("Sam Okafor", "Post-Award", 91000, 2013)]),
        ]), "budget.xlsx"),
        # #1291's sheet: about 400 rows in 4 categories under Tableau's title rows, two numeric columns.
        export=Book(export_text(tmp, grand_total=False), "export.xlsx"),
        total=total, counts=counts, sums=sums,
    )


def _kinds(issues) -> set[str]:
    return {issue.kind for issue in issues}


# ---------------------------------------------------------------------------
# Figures as a reply writes them
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["-$30,250", "−$30,250", "$-30,250", "($30,250)", "-30,250", "(30,250)"])
def test_a_negative_amount_is_read_as_negative_however_it_is_written(text):
    assert [f.value for f in figures(f"Forestry: {text} this year")] == [Decimal(-30250)]


def test_a_long_reply_is_not_rescanned_for_every_figure_in_it():
    import time

    reply = " ".join(f"Dept {i % 40} has ${i * 1000 + 7:,} in all." for i in range(4000))
    started = time.perf_counter()
    assert len(figures(reply)) >= 4000
    assert time.perf_counter() - started < 2


# ---------------------------------------------------------------------------
# Review of #1316, must fix 1: a subset's "highest" is never corrected to the whole column's
# ---------------------------------------------------------------------------

SUBSET_SUPERLATIVES = [
    ("units", "Which unit with fewer than 5 awards has the highest Awarded?", "Fisheries has the highest Awarded, $905,300.", ()),
    ("units", "Which unit under $1M has the highest awarded total?", "Fisheries has the highest awarded total, $905,300.", ()),
    # After an earlier turn limited the conversation to the Science units.
    ("units", "Which one has the highest Awarded?", "Geology has the highest Awarded, $770,000.", ()),
    ("units", "Which unit has the highest Awarded?", "Geology has the highest Awarded, $770,000.",
     ("Look only at the Science units from here on.",)),
    ("units", "Which humanities unit has the highest awarded total?",
     "Music has the highest awarded total, $61,750. Philosophy is the other humanities unit, at $42,000.", ()),
    ("units", "Besides the ag units, which unit is top on Awarded?", "Forestry has the highest Awarded, $1,480,000.", ()),
    ("units", "Who is lowest on Awarded of the units that overspent?", "Of that group, Music has the lowest Awarded, $61,750.", ()),
    ("units", "Which unit is closest to running out of money?", "Mathematics has the lowest positive balance, $1,300.", ()),
    ("staff", "Who is the lowest-paid person hired before 2015?", "Sam Okafor has the lowest salary of the three, $91,000.", ()),
    ("staff", "Who's the highest paid person who isn't a director?", "Sam Okafor has the highest salary, $91,000.", ()),
    ("awards", "Ignoring the Pending ones, what's the largest award?", "The largest award is AW-1003 at $515,412.", ()),
]


@pytest.mark.parametrize("book, question, reply, earlier", SUBSET_SUPERLATIVES)
def test_a_correct_answer_about_some_of_the_rows_is_never_corrected_to_the_whole_column(books, book, question, reply, earlier):
    tables = getattr(books, book).tables
    issues = table_claim_issues(reply, tables, user_message=question, earlier_messages=earlier)
    # At most "compute it with the tool": no figure of the reply is contradicted.
    assert _kinds(issues) <= {"compute"}, [i.text for i in issues]
    assert table_claims_note(reply, tables, user_message=question, earlier_messages=earlier) == ""


def test_a_filtered_tool_result_is_what_the_reply_is_held_to(books):
    """The reviewer's case: a real filtered top_n was run, the reply states its
    top row, and the old check "corrected" it to the whole column's maximum."""
    units = books.units
    filtered = units.tool("top_n", column="Awarded", limit=3, filters=[("Awards", "<", "5")])
    question = "Which unit with fewer than 5 awards has the highest Awarded?"
    right = "Fisheries has the highest Awarded, $905,300."
    assert table_claim_issues(right, units.tables, user_message=question, tool_outputs=[filtered]) == []
    assert table_claims_note(right, units.tables, user_message=question, tool_outputs=[filtered]) == ""
    # And the same result catches the wrong row being named.
    wrong = table_claim_issues("Mathematics has the highest Awarded, $151,200.", units.tables,
                               user_message=question, tool_outputs=[filtered])
    assert _kinds(wrong) == {"tool_ranking"}
    assert "Fisheries" in wrong[0].text and "Plant Sciences" not in wrong[0].text
    science = units.tool("top_n", column="Awarded", limit=1, filters=[("College", "=", "Science")])
    assert table_claim_issues("Geology has the highest Awarded, $770,000.", units.tables,
                              user_message="Which one has the highest Awarded?", tool_outputs=[science]) == []


# ---------------------------------------------------------------------------
# Must fix 2: a figure from another document
# ---------------------------------------------------------------------------


def test_a_figure_the_reply_takes_from_another_document_is_not_corrected_to_the_column_sum(books):
    awards = books.awards
    question = "Compare the Amount total with the sponsor letter"
    reply = (f"The sponsor letter (PDF) states a total commitment of $8,500,000.\n\n"
             f"The spreadsheet's Amount column adds up to {money(AMOUNT_TOTAL)}.")
    computed = awards.tool("aggregate", function="sum", column="Amount")
    assert table_claim_issues(reply, awards.tables, user_message=question, tool_outputs=[computed], other_sources=True) == []
    # Without a tool call it may be asked to compute, but the letter's figure is never called wrong.
    for other in (True, False):
        issues = table_claim_issues(reply, awards.tables, user_message=question, other_sources=other)
        assert not any("8,500,000" in issue.text for issue in issues)
        assert table_claims_note(reply, awards.tables, user_message=question, other_sources=other) == ""
    # A plain question, but another document is attached: the figure could be its.
    plain, letter = "What is the Amount total?", "The total is $8,500,000."
    assert _kinds(table_claim_issues(letter, awards.tables, user_message=plain, other_sources=True)) == {"compute"}
    assert _kinds(table_claim_issues(letter, awards.tables, user_message=plain)) == {"total"}
    capped = "Yes. The policy caps the total at $9,000,000. The sheet's Grand Total is under the cap."
    assert table_claim_issues(capped, awards.tables, user_message="Is the Amount total under the cap in the policy PDF?",
                              tool_outputs=[computed], other_sources=True) == []


# ---------------------------------------------------------------------------
# Must fix 3: negative amounts
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("style", ["hyphen", "minus", "parentheses", "words"])
def test_a_correct_list_of_balances_with_negatives_is_not_sent_back_as_wrong(books, style):
    def write(value):
        if value >= 0:
            return money(value)
        return {"hyphen": f"-{money(-value)}", "minus": f"−{money(-value)}", "parentheses": f"({money(-value)})",
                "words": f"{money(-value)} over"}[style]

    units = books.units
    as_list = "Balance by unit:\n\n" + "\n".join(f"- {u[0]}: {write(u[6])}" for u in UNITS)
    as_table = "| Unit | Balance |\n|---|---|\n" + "\n".join(f"| {u[0]} | {write(u[6])} |" for u in UNITS)
    listed = units.tool("sort", column="Balance")
    for reply in (as_list, as_table):
        assert table_claim_issues(reply, units.tables, user_message="List balance by unit", tool_outputs=[listed]) == []
        assert _kinds(table_claim_issues(reply, units.tables, user_message="List balance by unit")) <= {"compute"}
        assert table_claims_note(reply, units.tables, user_message="List balance by unit") == ""
    # A wrong balance in the same list is still caught.
    broken = as_list.replace(write(295300), money(259300))
    assert _kinds(table_claim_issues(broken, units.tables, user_message="List balance by unit", tool_outputs=[listed])) == {"tool_figure"}
    assert _kinds(table_claim_issues(broken, units.tables, user_message="Balance by unit")) == {"row"}


# ---------------------------------------------------------------------------
# Should fix 4-7: correct replies the old check sent back
# ---------------------------------------------------------------------------


def correct_without_a_tool(books) -> list[tuple[str, str, str]]:
    federal_counts = Counter(r[2] for r in AWARDS if r[3] != "State of Idaho")
    indirect = round(sum(r[7] for r in AWARDS), 2)
    rows = export_rows()
    through_300 = sum((r[2] for r in rows[:300] if r[2] is not None), Decimal(0))
    two_categories = books.sums["Research"] + books.sums["Teaching"]
    chen_brandt = [r for r in AWARDS if r[1] in ("Chen", "Brandt")]
    return [
        # 4. A total that is not the whole column's.
        ("awards", "What's the total Amount of federal awards?", f"Federal awards total {money(FEDERAL)}."),
        ("awards", "What's the Amount total without the F and A portion?",
         f"Without that portion the total comes to {money(AMOUNT_TOTAL - indirect, 2)}."),
        ("export", "what's the amount total through row 300?", f"Through row 300, the Amount total is {money(through_300, 2)}."),
        ("export", "What's the Amount total for the core work?",
         f"Core work (the research and teaching categories) totals {money(two_categories, 2)}."),
        ("units", "If Awarded grows 5% next year what's the total?", f"Next year's total would be {money(AWARDED_TOTAL * 1.05)}."),
        ("units", "Reduce the Awarded total by 10% — what do we get?", f"Applying the reduction, the new total is {money(AWARDED_TOTAL * 0.9)}."),
        ("units", "What's the Awarded total across both files?", f"The combined total across both files is {money(AWARDED_TOTAL + 1250000)}."),
        # 5. A listing of rows where a label repeats is not a per-label total.
        ("awards", "Show me the awards held by Chen and Brandt",
         "| PI | Award ID | Amount |\n|---|---|---|\n" + "\n".join(f"| {r[1]} | {r[0]} | {money(r[6])} |" for r in chen_brandt)),
        # 6. Counts of a subset the sheet has no label for.
        ("awards", "How many federal awards does each department hold?",
         "Federal awards by department:\n\n" + "\n".join(f"- {d}: {federal_counts[d]}" for d in DEPARTMENTS)),
        # Whole-column answers, correct.
        ("units", "Which unit has the highest awarded total?",
         "**Plant Sciences** has the highest awarded total at **$2,310,400**, narrowly ahead of Animal Science ($2,304,950)."),
        ("units", "Which unit has the lowest balance?",
         "Forestry has the lowest balance, -$30,250 — it has spent more than it was awarded. Music is also negative at -$8,350."),
        ("units", "What's the total awarded?", f"Total Awarded across all eight units is {money(AWARDED_TOTAL)}. That matches the sheet's own Total row."),
        ("units", "which college has the highest total awarded?",
         f"Agriculture has the highest total Awarded, {money(2310400 + 2304950)} — more than the other three colleges combined."),
        ("units", "Rank the units by Awarded.",
         "| Rank | Unit | College | Awarded |\n|---|---|---|---|\n"
         + "\n".join(f"| {i + 1} | {u[0]} | {u[1]} | {money(u[4])} |" for i, u in enumerate(sorted(UNITS, key=lambda u: -u[4])))),
        ("units", "Show awarded by unit, in thousands",
         "| Unit | Awarded ($K) |\n|---|---|\n" + "\n".join(f"| {u[0]} | {u[4] / 1000:,.1f} |" for u in UNITS)),
        ("awards", "Total the Amount column", f"The Amount column totals **{money(AMOUNT_TOTAL)}** across 46 awards (the sheet's Grand Total row agrees)."),
        ("awards", "what's the total amount?", f"The awards total approximately ${AMOUNT_TOTAL / 1e6:.2f}M ({money(AMOUNT_TOTAL)} exactly)."),
        ("export", "count of 4 categories", "\n".join(f"- {c}: {books.counts[c]}" for c in CATEGORIES)),
        ("export", "rank the 4 categories and give amounts for each",
         "\n".join(f"{i + 1}. {c} — {money(books.sums[c], 2)}" for i, c in enumerate(sorted(CATEGORIES, key=lambda c: -books.sums[c])))),
        ("export", "total the Amount column", f"The Amount column totals {money(books.total, 2)} (3 cells are blank)."),
        ("units", "Tell me about Forestry",
         "Forestry (Natural Resources) submitted 14 proposals and received 8 awards totaling $1,480,000. It has expended "
         "$1,510,250, leaving a balance of -$30,250."),
    ]


def test_correct_replies_given_without_the_tool_are_never_contradicted(books):
    """No figure of a correct reply is called wrong and nothing is noted under
    it. (Where the question asked for a computation and no tool ran, it may
    still be sent back to compute: that asserts nothing.)"""
    contradicted = []
    for book, question, reply in correct_without_a_tool(books):
        tables = getattr(books, book).tables
        issues = table_claim_issues(reply, tables, user_message=question)
        if _kinds(issues) - {"compute"} or table_claims_note(reply, tables, user_message=question):
            contradicted.append((question, [i.text for i in issues]))
    assert contradicted == []


@pytest.mark.parametrize("question, reply", [
    ("Is there a total row in this sheet?", "No, the sheet has no total row."),
    ("Does the sheet sum F&A anywhere?", "No. The sheet doesn't include a sum of F&A — only the per-award figures."),
    ("What's the total effort committed?",
     "The sheet has no effort column, so it contains no total for effort. It only lists Amount and F&A per award."),
    ("What columns are in this file?", "Award ID, PI, Department, Sponsor, Status, Fiscal Year, Amount and F&A."),
    ("What is this spreadsheet about?", "It lists sponsored awards by department, with the PI, sponsor, status and amount of each."),
])
def test_describing_the_sheet_or_saying_what_it_lacks_is_not_sent_back(books, question, reply):
    assert table_claim_issues(reply, books.awards_no_total.tables, user_message=question) == []


def test_no_total_in_the_document_is_sent_back_when_a_total_was_asked_for(books):
    """#1291: "total this column" got "there is no total in the document"."""
    reply = "The document does not contain a total for this column."
    issues = table_claim_issues(reply, books.export.tables, user_message="total this column")
    assert _kinds(issues) == {"no_total"} and "can still be totalled" in issues[0].text
    named = table_claim_issues("The sheet has no total row for Amount.", books.awards_no_total.tables,
                               user_message="total the Amount column")
    assert _kinds(named) == {"no_total"} and f"Amount sums to {AMOUNT_TOTAL:,}" in named[0].text
    # Saying so and then giving the computed total is an answer.
    given = f"The sheet has no total row, so I computed it: **${AMOUNT_TOTAL / 1e6:.1f}M** (exactly {money(AMOUNT_TOTAL)})."
    assert _kinds(table_claim_issues(given, books.awards_no_total.tables, user_message="total amount pls")) <= {"compute"}


# ---------------------------------------------------------------------------
# What the tool returned this turn
# ---------------------------------------------------------------------------


def test_figures_that_differ_from_this_turns_tool_result_are_sent_back(books):
    """#1291 as the tester saw it: a numbered ranking whose amounts drifted."""
    export = books.export
    by_category = export.tool("aggregate", function="sum", column="Amount", group_by="Category")
    ranked = sorted(CATEGORIES, key=lambda c: -books.sums[c])
    question = "rank the 4 categories and give amounts for each"
    right = "\n".join(f"{i + 1}. {c} — {money(books.sums[c], 2)}" for i, c in enumerate(ranked))
    assert table_claim_issues(right, export.tables, user_message=question, tool_outputs=[by_category]) == []
    drifted = "\n".join(f"{i + 1}. {c} — {money(books.sums[c] * Decimal(f), 2)}"
                        for i, (c, f) in enumerate(zip(ranked, ("0.81", "0.9", "0.97", "1"))))
    issues = table_claim_issues(drifted, export.tables, user_message=question, tool_outputs=[by_category])
    assert _kinds(issues) == {"tool_figure"} and len(issues) == 3
    assert st.shown(books.sums[ranked[0]]) in issues[0].text
    # Two categories' figures swapped: each is a figure the tool returned, for the other.
    first, second = money(books.sums[ranked[0]], 2), money(books.sums[ranked[1]], 2)
    swapped = right.replace(first, "X").replace(second, first).replace("X", second)
    assert len(table_claim_issues(swapped, export.tables, user_message=question, tool_outputs=[by_category])) == 2
    # Rounded, in a table, with the row counts the same result carries: all the tool's.
    rounded = "| Category | Rows | Amount |\n|---|---|---|\n" + "\n".join(
        f"| {c} | {books.counts[c]} | ${books.sums[c] / 1000:,.1f}K |" for c in ranked)
    assert table_claim_issues(rounded, export.tables, user_message=question, tool_outputs=[by_category]) == []


def test_a_total_or_a_highest_that_differs_from_the_tool_result_is_sent_back(books):
    export, units = books.export, books.units
    summed = export.tool("aggregate", function="sum", column="Amount")
    low = f"The total is {money(books.total * Decimal('0.9'), 2)}."
    issues = table_claim_issues(low, export.tables, user_message="total this column", tool_outputs=[summed])
    assert _kinds(issues) == {"tool_figure"} and st.shown(books.total) in issues[0].text
    for fine in (f"The total is {money(books.total, 2)}.", f"It comes to about ${books.total / 1_000_000:.2f} million."):
        assert table_claim_issues(fine, export.tables, user_message="total this column", tool_outputs=[summed]) == []
    ranking = units.tool("top_n", column="Awarded", limit=3)
    second = table_claim_issues("Animal Science has the highest Awarded, $2,304,950.", units.tables,
                                user_message="who's top?", tool_outputs=[ranking])
    assert _kinds(second) == {"tool_ranking"} and "Plant Sciences" in second[0].text
    for fine in ("Plant Sciences has the highest Awarded, $2,310,400.",
                 "Animal Science has the second-highest Awarded, $2,304,950.",
                 "Plant Sciences is highest, just ahead of Animal Science."):
        assert table_claim_issues(fine, units.tables, user_message="who's top?", tool_outputs=[ranking]) == []
    # A descending top 3 says nothing about the lowest.
    assert table_claim_issues("Forestry has the lowest Awarded.", units.tables, user_message="lowest?", tool_outputs=[ranking]) == []


def test_a_figure_worked_out_from_tool_results_is_not_called_wrong(books):
    awards = books.awards
    by_sponsor = awards.tool("aggregate", function="sum", column="Amount", group_by="Sponsor")
    calculated = ("calculate", json.dumps({"steps": [{"label": "federal", "expression": "a+b+c+d", "result": str(FEDERAL)}]}))
    reply = f"Federal awards total {money(FEDERAL)}."
    question = "What's the total Amount of federal awards?"
    assert table_claim_issues(reply, awards.tables, user_message=question, tool_outputs=[by_sponsor, calculated]) == []
    assert table_claim_issues(reply, awards.tables, user_message=question, tool_outputs=[by_sponsor]) == []


# ---------------------------------------------------------------------------
# Whether the tool was used at all
# ---------------------------------------------------------------------------


def test_figures_given_for_a_computing_question_without_the_tool_are_sent_back_to_compute(books):
    export = books.export
    low = f"The total is {money(books.total * Decimal('0.9'), 2)}."
    # Two numeric columns, so "this column" names neither: no figure is asserted, only "compute it".
    issues = table_claim_issues(low, export.tables, user_message="total this column")
    assert [i.kind for i in issues] == ["compute"] and issues[0].text == COMPUTE_ISSUE
    assert table_claims_note(low, export.tables, user_message="total this column") == ""
    named = table_claim_issues("Geology has the highest total.", books.units.tables, user_message="Which Science unit has the highest total?")
    assert _kinds(named) == {"compute"}


def test_a_figure_repeated_from_an_earlier_turns_tool_result_is_not_sent_back(books):
    units = books.units
    earlier = [units.tool("aggregate", function="sum", column="Awarded")]
    reply = f"As computed above, the total Awarded is {money(AWARDED_TOTAL)}."
    question = "remind me, what did the awarded total come to again?"
    assert table_claim_issues(reply, units.tables, user_message=question, earlier_tool_outputs=earlier) == []


# ---------------------------------------------------------------------------
# Recomputing from the sheet: only for a question about the whole column
# ---------------------------------------------------------------------------


def test_a_plain_question_answered_wrongly_gets_the_whole_column_figure_with_its_scope(books):
    units, awards, export = books.units, books.awards, books.export
    highest = table_claim_issues("The unit with the highest awarded total is animal science, at $2,304,950.", units.tables,
                                 user_message="Which unit has the highest awarded total?")
    assert [i.kind for i in highest] == ["superlative"]
    assert highest[0].text.startswith("Across all 8 rows of Summary, the highest Awarded is Plant Sciences (2,310,400)")
    listed = table_claim_issues("The top unit is:\n\n- **Animal Science** — the highest Awarded, $2,304,950", units.tables,
                                user_message="which unit is top for awarded?")
    assert _kinds(listed) == {"superlative"}
    # "Is the Amount total $8,100,000?" - a figure from the question is not evidence for itself.
    echoed = table_claim_issues("Yes, the Amount column's total is $8,100,000.", awards.tables, user_message="Is the Amount total $8,100,000?")
    assert [i.kind for i in echoed] == ["total"]
    assert "Across all 46 rows of Awards" in echoed[0].text and f"Amount sums to {AMOUNT_TOTAL:,}" in echoed[0].text
    counts = "\n".join(f"- {c}: {books.counts[c] + d}" for c, d in zip(CATEGORIES, (-9, 4, 5, -3)))
    miscounted = table_claim_issues(counts, export.tables, user_message="count of 4 categories")
    assert _kinds(miscounted) == {"breakdown"} and len(miscounted) == 4
    assert "Across all 412 rows of Productivity" in miscounted[0].text and str(books.counts["Research"]) in miscounted[0].text
    ranked = sorted(CATEGORIES, key=lambda c: -books.sums[c])
    drifted = [(c, money(books.sums[c] * Decimal(f), 2)) for c, f in zip(ranked, ("0.81", "0.9", "0.97", "1"))]
    for reply in ("\n".join(f"{i + 1}. {c} — {amount}" for i, (c, amount) in enumerate(drifted)),
                  "| Rank | Category | Amount |\n|---|---|---|\n" + "\n".join(
                      f"| {i + 1} | {c} | {amount} |" for i, (c, amount) in enumerate(drifted))):
        amounts = table_claim_issues(reply, export.tables, user_message="rank the 4 categories and give amounts for each")
        assert _kinds(amounts) == {"breakdown"} and len(amounts) == 3
    swapped = "| Unit | Awarded |\n|---|---|\n| Plant Sciences | $2,304,950 |\n| Animal Science | $2,310,400 |\n| Forestry | $1,480,000 |"
    rows = table_claim_issues(swapped, units.tables, user_message="Awarded by unit?")
    assert _kinds(rows) == {"row"} and "Plant Sciences's Awarded is 2,310,400; the reply gives $2,304,950" in rows[0].text


@pytest.mark.parametrize("why, kwargs, book, question", [
    ("another document is attached", dict(other_sources=True), "units", "Which unit has the highest awarded total?"),
    ("an earlier turn narrowed the rows", dict(earlier_messages=["Only the Agriculture units please"]), "units",
     "Which unit has the highest awarded total?"),
    ("the question refers back", {}, "units", "Which of those has the highest awarded total?"),
    ("the question names a subset", {}, "units", "Which Science unit has the highest awarded total?"),
    ("the workbook has several sheets", {}, "staff", "Who has the highest Salary?"),
])
def test_anything_that_could_narrow_the_rows_silences_the_recomputation(books, why, kwargs, book, question):
    reply = "Animal Science has the highest awarded total, $2,304,950." if book == "units" else "Sam Okafor has the highest Salary, $91,000."
    tables = getattr(books, book).tables
    assert _kinds(table_claim_issues(reply, tables, user_message=question, **kwargs)) <= {"compute"}, why
    assert table_claims_note(reply, tables, user_message=question, **kwargs) == "", why


def test_a_sheet_cut_short_is_never_spoken_for(books):
    cut = st.parse_tables(books.units.text + "\n\n" + st.TRUNCATION_MARKER, document="units.xlsx", extension="xlsx")
    reply = "Animal Science has the highest awarded total, $2,304,950."
    assert _kinds(table_claim_issues(reply, cut, user_message="Which unit has the highest awarded total?")) <= {"compute"}
    assert table_claim_issues(reply, [], user_message="Which unit has the highest awarded total?") == []


def test_the_check_is_quick_on_a_large_sheet_and_reads_it_once():
    import time

    rng = random.Random(9)
    lines = ["## Data", "", "| ID | Department | Amount |", "| --- | --- | --- |"]
    lines += [f"| R{i:06d} | Dept {rng.randrange(40)} | {rng.randrange(100, 900000)} |" for i in range(40_000)]
    tables = st.parse_tables("\n".join(lines), document="d.xlsx", extension="xlsx")
    reply = "The total Amount is $99,999,999.\n\n" + "\n".join(f"- Dept {i}: {1000 + i}" for i in range(40))
    cache: dict = {}
    started = time.perf_counter()
    first = table_claim_issues(reply, tables, user_message="total the Amount column", cache=cache)
    built = time.perf_counter() - started
    with patch.object(claims.Sheet, "__init__", side_effect=AssertionError("the sheet is read once a turn")):
        again = table_claim_issues(reply, tables, user_message="total the Amount column", cache=cache)
    assert "total" in _kinds(first) and [i.text for i in again] == [i.text for i in first]
    assert built < 5


# ---------------------------------------------------------------------------
# Figures listed as calculated from the spreadsheet (chat_service)
# ---------------------------------------------------------------------------


def test_only_a_figure_the_tool_produced_is_listed_as_calculated_from_the_table(books):
    awards = books.awards
    total = awards.tool("aggregate", function="sum", column="Amount")[1]
    by_department = awards.tool("aggregate", function="sum", column="Amount", group_by="Department")[1]
    top = max(DEPARTMENTS, key=lambda d: sum(r[6] for r in AWARDS if r[2] == d))
    top_sum = sum(r[6] for r in AWARDS if r[2] == top)
    exact, rounded = money(AMOUNT_TOTAL), f"${AMOUNT_TOTAL / 1e6:.1f}M"
    assert table_formulas(f"The total is {exact}.", [total]) == {exact: f"sum of Amount over 46 rows (46 numbers) = {AMOUNT_TOTAL:,}"}
    assert list(table_formulas(f"The total is about {rounded}.", [total])) == [rounded]
    # An invented figure that only rounds to one department's sum is not that department's total…
    near = f"${top_sum / 1e6:.1f}M"
    assert table_formulas(f"The sponsor's cap is {near}.", [by_department]) == {}
    # …but beside the department's name it is.
    assert list(table_formulas(f"{top} received {near}.", [by_department])) == [near]
    # A figure the documents state themselves was read, not calculated.
    quoted = money(top_sum)
    assert table_formulas(f"{top}: the notice of award obligates {quoted}.", [by_department], only=set()) == {}
    assert list(table_formulas(f"{top}: {quoted}.", [by_department], only={quoted})) == [quoted]


async def test_a_rounded_table_total_is_listed_as_calculated_and_not_also_as_unsupported(chat_harness, books):
    """After a real sum, the rounded "$N.NM" was listed both as calculated from
    the table and as possibly general knowledge."""
    chat_harness.conversation.get_file_attachments.return_value = [
        SimpleNamespace(filename="awards.xlsx", file_type=".xlsx", content=books.awards.text, table_text=None),
    ]
    rounded = f"${AMOUNT_TOTAL / 1e6:.1f}M"

    async def respond(messages, info):
        if not any(isinstance(p, ToolReturnPart) for m in messages for p in m.parts):
            yield {0: DeltaToolCall(name="query_table", json_args=json.dumps(
                {"operation": "aggregate", "function": "sum", "column": "Amount"}))}
        else:
            yield f"The Amount column totals about {rounded}. The sponsor's cap is $2.7M."

    await chat_harness.run(Agent(FunctionModel(stream_function=respond), tools=[query_table]), message="total the Amount column")
    saved = chat_harness.finalize.call_args.kwargs
    assert [c["figure"] for c in saved["calculated_figures"]] == [rounded]
    assert "sum of Amount over 46 rows" in saved["calculated_figures"][0]["formula"]
    assert saved["unsupported_figures"] == ["$2.7M"]


# ---------------------------------------------------------------------------
# The send-back and the note, through the production wrapper chain
# ---------------------------------------------------------------------------


def _agent(replies):
    """A model that answers with *replies* in turn (the last one repeats)."""
    calls = []

    async def model(messages, info: AgentInfo):
        calls.append(messages)
        yield replies[min(len(calls) - 1, len(replies) - 1)]

    agent = Agent(FunctionModel(stream_function=model), deps_type=SimpleNamespace, retries={"output": CHAT_OUTPUT_RETRIES})
    agent.output_validator(within_retry_budget(unseen_draft_retry(require_table_claims)))
    return agent, calls


async def _run(agent, deps, question, history=None):
    async with agent.iter(question, deps=deps, message_history=history) as run:
        async for node in run:
            if Agent.is_model_request_node(node) or Agent.is_call_tools_node(node):
                async with node.stream(run.ctx) as stream:
                    async for _ in stream:
                        pass
    return run.result


def _deps(book, question="", **overrides):
    values = dict(
        context_document_uuids=[], documents_read=[], attachment_names=[book.name], attachment_texts=[book.text],
        attachment_table_texts=[None], table_claims_retry_used=False, table_cache={}, user_message=question,
        active_kb_uuid=None,
    )
    return SimpleNamespace(**{**values, **overrides})


def _retry(result) -> str:
    return next(p for m in result.all_messages() for p in m.parts if isinstance(p, RetryPromptPart)).content


QUESTION = "Which unit has the highest awarded total?"
WRONG = "Animal Science has the highest awarded total at $2,304,950."
RIGHT = "Plant Sciences has the highest awarded total at $2,310,400."
CORRECTION = "Across all 8 rows of Summary, the highest Awarded is Plant Sciences (2,310,400)"


async def test_a_wrong_highest_is_sent_back_once_and_corrected_before_the_user_sees_it(books):
    deps = _deps(books.units, QUESTION)
    agent, calls = _agent([WRONG, RIGHT])
    result = await _run(agent, deps, QUESTION)
    assert result.output == RIGHT and deps.table_claims_retry_used and len(calls) == 2
    assert CORRECTION in _retry(result) and "query_table" in _retry(result)
    # Corrected, so nothing is noted under the reply.
    assert ranking_note(result.output, deps=deps, user_message=QUESTION) == ""


async def test_a_reply_still_wrong_after_the_send_back_is_delivered_with_a_scoped_note(books):
    deps = _deps(books.units, QUESTION)
    agent, calls = _agent([WRONG])
    result = await _run(agent, deps, QUESTION)
    assert result.output == WRONG and len(calls) == 2  # sent back once, not looped
    note = ranking_note(result.output, deps=deps, user_message=QUESTION)
    assert note.startswith(f"\n\n{NOTE_HEADING}\n- {CORRECTION}")


async def test_no_note_without_a_send_back_and_none_for_a_send_back_that_asserted_nothing(books):
    # The validator never ran (or found nothing): the note has nothing to stand on.
    assert ranking_note(WRONG, deps=_deps(books.units, QUESTION), user_message=QUESTION) == ""
    assert ranking_note(WRONG, deps=None, user_message=QUESTION) == ""
    # Sent back only to compute (a subset question): still wrong or not, no figure is asserted under the reply.
    subset = "Which Science unit has the highest awarded total?"
    deps = _deps(books.units, subset)
    agent, calls = _agent(["Mathematics has the highest awarded total, $151,200."])
    result = await _run(agent, deps, subset)
    assert deps.table_claims_retry_used and len(calls) == 2
    assert COMPUTE_ISSUE in _retry(result) and "Plant Sciences" not in _retry(result)
    assert ranking_note(result.output, deps=deps, user_message=subset) == ""


async def test_the_sheet_is_read_once_a_turn_and_off_the_event_loop(books):
    import threading

    built: list[str] = []
    original = claims.Sheet.__init__

    def counting(self, table):
        built.append(threading.current_thread().name)
        original(self, table)

    deps = _deps(books.units, QUESTION)
    agent, _calls = _agent([WRONG])
    with patch.object(claims.Sheet, "__init__", counting):
        result = await _run(agent, deps, QUESTION)
        assert ranking_note(result.output, deps=deps, user_message=QUESTION) != ""
    assert len(built) == 1 and built[0] != threading.main_thread().name


async def test_an_earlier_turns_filter_is_not_forgotten(books):
    """Turn 1 narrowed the rows with a filtered call; turn 2's "highest" is of those rows."""
    units = books.units
    earlier_call = units.tool("top_n", column="Awarded", limit=1, filters=[("College", "=", "Science")])
    history = [
        ModelRequest(parts=[UserPromptPart(content="Look only at the Science units")]),
        ModelResponse(parts=[TextPart(content="Ok.")]),
        ModelRequest(parts=[ToolReturnPart(tool_name="query_table", content=json.loads(earlier_call[1]), tool_call_id="t1")]),
        ModelResponse(parts=[TextPart(content="Geology is the largest Science unit.")]),
    ]
    question = "Which unit has the highest Awarded?"
    deps = _deps(units, question)
    agent, calls = _agent(["Geology has the highest Awarded, $770,000."])
    result = await _run(agent, deps, question, history=history)
    assert result.output.startswith("Geology")
    # Whatever was sent back, the whole column's maximum was not asserted, and nothing is noted.
    retries = [p.content for m in result.all_messages() for p in m.parts if isinstance(p, RetryPromptPart)]
    assert not any("Plant Sciences" in r for r in retries)
    assert ranking_note(result.output, deps=deps, user_message=question) == ""


async def test_only_spreadsheets_are_checked_and_partial_output_is_left_alone(books):
    not_a_sheet = _deps(books.units, QUESTION, attachment_names=["units.pdf"])
    assert await require_table_claims(SimpleNamespace(deps=not_a_sheet, partial_output=False, messages=[]), WRONG) == WRONG
    streaming = SimpleNamespace(deps=_deps(books.units, QUESTION), partial_output=True, messages=[])
    assert await require_table_claims(streaming, WRONG) == WRONG
    with pytest.raises(ModelRetry):
        await require_table_claims(SimpleNamespace(deps=_deps(books.units, QUESTION), partial_output=False, messages=[]), WRONG)
    # A non-spreadsheet attached beside the sheet: the figure could be its, so nothing is asserted.
    mixed = _deps(books.units, QUESTION, attachment_names=["units.xlsx", "letter.pdf"],
                  attachment_texts=[books.units.text, "The letter."], attachment_table_texts=[None, None])
    with pytest.raises(ModelRetry) as retry:
        await require_table_claims(SimpleNamespace(deps=mixed, partial_output=False, messages=[]), WRONG)
    assert COMPUTE_ISSUE in str(retry.value) and "Plant Sciences" not in str(retry.value)


async def test_a_library_spreadsheet_attached_to_the_chat_is_checked(books):
    doc = SimpleNamespace(uuid="units", title="units.xlsx", extension="xlsx", raw_text=books.units.text)
    deps = _deps(books.units, QUESTION, attachment_names=[], attachment_texts=[], attachment_table_texts=[],
                 context_document_uuids=["units"])
    found = SimpleNamespace(to_list=AsyncMock(return_value=[doc]))
    with patch("app.models.document.SmartDocument", SimpleNamespace(find=lambda query: found)):
        with pytest.raises(ModelRetry) as retry:
            await require_table_claims(SimpleNamespace(deps=deps, partial_output=False, messages=[]), WRONG)
        assert CORRECTION in str(retry.value)
        # The note reads the same tables the validator read, library sheets included.
        assert CORRECTION in ranking_note(WRONG, deps=deps, user_message=QUESTION)


async def test_a_failure_inside_the_check_never_costs_the_reply(books):
    with patch("app.services.chat_table_claims.table_claim_issues", side_effect=RuntimeError("boom")):
        deps = _deps(books.units, QUESTION)
        assert await require_table_claims(SimpleNamespace(deps=deps, partial_output=False, messages=[]), WRONG) == WRONG
        deps.table_claims_retry_used = True
        assert ranking_note(WRONG, deps=deps, user_message=QUESTION) == ""
    bare = SimpleNamespace(user_message=QUESTION)
    assert await require_table_claims(SimpleNamespace(deps=bare, partial_output=False, messages=None), WRONG) == WRONG


# ---------------------------------------------------------------------------
# Through the chat service
# ---------------------------------------------------------------------------


async def _reply(chat_harness, book, answers, question=QUESTION):
    chat_harness.conversation.get_file_attachments.return_value = [
        SimpleNamespace(filename=book.name, file_type=".xlsx", content=book.text, table_text=None),
    ]
    calls = []

    async def respond(messages, info):
        calls.append(1)
        yield answers[min(len(calls) - 1, len(answers) - 1)]

    agent = Agent(FunctionModel(stream_function=respond), retries={"output": CHAT_OUTPUT_RETRIES})
    agent.output_validator(within_retry_budget(unseen_draft_retry(require_table_claims)))
    chunks = await chat_harness.run(agent, message=question)
    return "".join(c["content"] for c in chunks if c.get("kind") == "text")


async def test_the_user_sees_the_note_only_under_a_reply_that_was_sent_back_and_is_still_wrong(chat_harness, books):
    still_wrong = await _reply(chat_harness, books.units, [WRONG])
    assert NOTE_HEADING in still_wrong and CORRECTION in still_wrong


async def test_a_corrected_reply_reaches_the_user_unmarked(chat_harness, books):
    reply = await _reply(chat_harness, books.units, [WRONG, RIGHT])
    assert NOTE_HEADING not in reply and "Plant Sciences" in reply


async def test_a_correct_subset_answer_reaches_the_user_without_a_note(chat_harness, books):
    reply = await _reply(chat_harness, books.units, ["Fisheries has the highest Awarded, $905,300."],
                         question="Which unit with fewer than 5 awards has the highest Awarded?")
    assert NOTE_HEADING not in reply and "Plant Sciences" not in reply


# ---------------------------------------------------------------------------
# Acceptance (#1291)
# ---------------------------------------------------------------------------


async def test_a_wrong_count_and_a_wrong_total_over_400_rows_are_sent_back_and_corrected(books):
    export = books.export
    question = "count of 4 categories"
    right = "\n".join(f"- {c}: {books.counts[c]}" for c in CATEGORIES)
    wrong = "\n".join(f"- {c}: {books.counts[c] + 4}" for c in CATEGORIES)
    agent, _calls = _agent([wrong, right])
    result = await _run(agent, _deps(export, question), question)
    assert result.output == right
    assert f"Research has {books.counts['Research']} rows" in _retry(result)
    question = "total the Amount column"
    right = f"The Amount column totals {money(books.total, 2)}."
    wrong = f"The Amount column totals {money(books.total - 5000, 2)}."
    agent, _calls = _agent([wrong, right])
    result = await _run(agent, _deps(export, question), question)
    assert result.output == right
    assert f"Amount sums to {st.shown(books.total)}" in _retry(result)


# ---------------------------------------------------------------------------
# Found by a blind set written without sight of this module (see the PR)
# ---------------------------------------------------------------------------


def test_a_total_beside_the_tools_row_count_and_a_figure_that_is_another_labels(books):
    export, units = books.export, books.units
    summed = export.tool("aggregate", function="sum", column="Amount")
    low = f"The Amount column totals **{money(books.total * Decimal('0.97'), 2)}** across 412 rows."
    assert _kinds(table_claim_issues(low, export.tables, user_message="total the amount column", tool_outputs=[summed])) == {"tool_figure"}
    right = f"The Amount column totals **{money(books.total, 2)}** across 412 rows."
    assert table_claim_issues(right, export.tables, user_message="total the amount column", tool_outputs=[summed]) == []
    by_college = units.tool("aggregate", function="sum", column="Awarded", group_by="College")
    science, letters = 770000 + 151200, 42000 + 61750
    other = table_claim_issues(f"Science units were awarded {money(letters)}.", units.tables,
                               user_message="what is Science's total", tool_outputs=[by_college])
    assert _kinds(other) == {"tool_figure"} and "is what query_table returned for Letters, not Science" in other[0].text
    assert table_claim_issues(f"Science units were awarded {money(science)}.", units.tables,
                              user_message="what is Science's total", tool_outputs=[by_college]) == []


def test_a_numbered_ranking_out_of_order_with_its_own_figures_is_sent_back(books):
    units = books.units
    ranked = sorted(UNITS, key=lambda u: -u[4])[:5]
    top = units.tool("top_n", column="Awarded", limit=5)
    question = "rank the top 5 units by Awarded"
    right = "\n".join(f"{i + 1}. {u[0]} — {money(u[4])}" for i, u in enumerate(ranked))
    shuffled = [ranked[0], ranked[2], ranked[1], ranked[3], ranked[4]]
    wrong = "\n".join(f"{i + 1}. {u[0]} ({money(u[4])})" for i, u in enumerate(shuffled))
    for outputs in ([top], []):
        assert _kinds(table_claim_issues(right, units.tables, user_message=question, tool_outputs=outputs)) <= {"compute"}
        issues = table_claim_issues(wrong, units.tables, user_message=question, tool_outputs=outputs)
        assert _kinds(issues) == {"order"} and "item 3 ($2,304,950) is larger than item 2 ($1,480,000)" in issues[0].text
        assert table_claims_note(wrong, units.tables, user_message=question, tool_outputs=outputs) == ""
    # A numbered list nobody asked to be ranked is left alone.
    steps = "1. Forestry has 8 awards\n2. Fisheries has 4 awards\n3. Geology has 5 awards"
    assert _kinds(table_claim_issues(steps, units.tables, user_message="tell me about three units")) <= {"compute"}
