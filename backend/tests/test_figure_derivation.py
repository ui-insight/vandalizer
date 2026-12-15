"""Calculated figures are labelled as calculated, not as general knowledge.

Support ticket: chat added up nih-r01-neuroscience.pdf's budget table (p. 2)
and tested its 52% indirect rate correctly. The figure check flagged
"$131.6K" in one run, all 16 calculated values on a follow-up, and nothing in
a new chat; the p. 2 chip said "passage not found" every time.
"""

import pytest

from app.services.citation_grounding import FOUND, NOT_FOUND, _judge
from app.services.figure_derivation import derive_figures
from app.services.kb_answer_grounding import _money_values, _percent_values, check_figures
from tests import test_chat_output

PAGE_2 = """Detailed Budget for Initial Budget Period
Category Year 1 Year 2 Year 3
Personnel $150,000 $120,000 $118,000
Equipment $50,000 $0 $0
Travel $8,000 $8,000 $9,000
Supplies $30,000 $40,000 $40,000
Other $15,000 $19,000 $19,000
Indirect (52%) $51,000 $53,000 $55,000
Total $304,000 $240,000 $241,000"""

ANSWER = """**Year 1:** $150,000 + $50,000 + $8,000 + $30,000 + $15,000 = $253,000 direct. Adding indirect: $253,000 + $51,000 = $304,000, which matches the Total row.
**Year 2:** $120,000 + $0 + $8,000 + $40,000 + $19,000 = $187,000 direct, and $187,000 + $53,000 = $240,000.

| Year | Direct | Indirect | Indirect ÷ Direct | 52% of direct |
|---|---|---|---|---|
| 1 | $253,000 | $51,000 | 20.2% | $131,560 |
| 2 | $187,000 | $53,000 | 28.3% | $97,240 |

So 52% × $253,000 = $131.6K, far above the $51,000 shown."""


def _formulas(answer: str, source: str) -> dict[str, str]:
    return {d.label: d.formula for d in derive_figures(answer, set(_money_values(source)), set(_percent_values(source)))}


def test_the_ticket_calculations_are_labelled_with_their_formulas():
    missing, calculated = check_figures(ANSWER, PAGE_2)
    assert missing == []
    formulas = {d.label: d.formula for d in calculated}
    assert formulas["$253,000"] == "$150,000 + $50,000 + $8,000 + $30,000 + $15,000 = $253,000"
    assert formulas["20.2%"] == "$51,000 ÷ $253,000 = 20.2%"
    assert formulas["28.3%"] == "$53,000 ÷ $187,000 = 28.3%"
    assert formulas["$131,560"] == "52% × $253,000 = $131,560"  # the rate is in the column header
    assert formulas["$131.6K"] == "52% × $253,000 = $131.6K"  # rounded as written


def test_the_same_answer_gets_the_same_labels_every_time():
    assert check_figures(ANSWER, PAGE_2) == check_figures(ANSWER, PAGE_2)


def test_an_invented_figure_is_still_flagged():
    missing, _ = check_figures(ANSWER + "\nThe NIH salary cap is $199,300.", PAGE_2)
    assert missing == ["$199,300"]


def test_figures_in_different_sentences_are_not_listed_as_calculated():
    """$150,000 + $50,000 = $200,000, but nothing in the reply says so: no
    derivation is claimed. It is not flagged either: the sum of two figures
    the answer states and the sources support is arithmetic, not recall
    (kb_answer_grounding._worked_figures; attached-document eval 2026-10-30,
    flags 192 -> 16 with correctness unchanged)."""
    answer = "Personnel is $150,000. Equipment is $50,000. The award is capped at $200,000."
    missing, calculated = check_figures(answer, PAGE_2)
    assert missing == [] and calculated == []


def test_a_wrong_calculation_is_not_calculated():
    missing, _ = check_figures("Direct costs: $150,000 + $50,000 = $210,000.", PAGE_2)
    assert missing == ["$210,000"]


def test_a_table_total_row_sums_its_column():
    answer = "| Year | Indirect |\n|---|---|\n| 1 | $51,000 |\n| 2 | $53,000 |\n| 3 | $55,000 |\n| Total | $159,000 |"
    assert _formulas(answer, PAGE_2)["$159,000"] == "$51,000 + $53,000 + $55,000 = $159,000"


def test_a_page_with_the_inputs_is_found_for_a_calculated_claim():
    claim = "Year 1 direct costs are $150,000 + $50,000 + $8,000 + $30,000 + $15,000 = $253,000 (p. 2)."
    assert _judge(claim, PAGE_2) == FOUND
    assert _judge("Year 1 indirect is $73,000 (p. 2).", PAGE_2) == NOT_FOUND


def test_a_chip_accepts_a_figure_calculated_earlier_in_the_answer():
    """$253,000 is summed in one sentence and divided into in the next."""
    import re

    from app.services.citation_grounding import ground_citation

    ref_re = re.compile(r"\(p\.\s*(\d+)\)")
    answer = ("Year 1 direct costs: $150,000 + $50,000 + $8,000 + $30,000 + $15,000 = $253,000. "
              "Indirect is $51,000 ÷ $253,000 = 20.2% of direct costs, not 52% (p. 2).")
    ref = next(ref_re.finditer(answer)).span()
    status, passage = ground_citation(answer, [ref], PAGE_2, ref_re)
    assert status == FOUND and passage and "÷" not in passage
    invented = answer.replace("$51,000 ÷", "$61,000 ÷")
    assert ground_citation(invented, [next(ref_re.finditer(invented)).span()], PAGE_2, ref_re)[0] == NOT_FOUND


chat_harness = test_chat_output.chat_harness


@pytest.mark.asyncio
async def test_chat_checks_an_attached_file_without_any_tool_call(chat_harness):
    """The new-chat run: attachment only, no tools, so the check used to be skipped."""
    from types import SimpleNamespace

    from pydantic_ai import Agent
    from pydantic_ai.models.function import FunctionModel

    reply = ANSWER + "\nThe NIH salary cap is $199,300."

    async def respond(messages, info):
        yield reply

    attachment = SimpleNamespace(filename="nih-r01-neuroscience.pdf", content="Page 1 narrative.\n" + PAGE_2)
    chat_harness.conversation.get_file_attachments.return_value = [attachment]
    await chat_harness.run(Agent(FunctionModel(stream_function=respond)),
                           message="For each year, add the categories. Do the yearly totals match the Total row?")
    kwargs = chat_harness.finalize.call_args.kwargs
    assert kwargs["unsupported_figures"] == ["$199,300"]
    assert {"figure": "$131,560", "formula": "52% × $253,000 = $131,560"} in kwargs["calculated_figures"]


# Support ticket (NIH_R01_Budget_Clean.xlsx, "Which budget category is the
# largest?"): the working was written without "$", and the warning said "Not
# in the retrieved sources: 50.0%, $360,000".
CATEGORY_SHEET = """Category Y1 Y2 Y3 Y4 Y5 Total
Personnel 120000 124000 128000 132000 121000 625000
Indirect (52% rate) 51000 53000 55000 57000 49000 265000
Total 304000 240000 241000 246000 219000 1250000"""
LARGEST = """**Personnel** is the largest category at **$625,000**, which is:
- 625,000 ÷ 1,250,000 = **50.0%** of the total budget
- 625,000 − 265,000 = **$360,000 more** than the next largest (Indirect)"""


def _as_sources(text: str) -> str:
    from app.services.kb_answer_grounding import bare_amounts_as_money
    return text + "\n" + bare_amounts_as_money(text)


def test_working_written_without_dollar_signs_counts_as_calculated():
    missing, calculated = check_figures(LARGEST, _as_sources(CATEGORY_SHEET))
    assert missing == []
    formulas = {d.label: d.formula for d in calculated}
    assert formulas["50.0%"] == "625,000 ÷ 1,250,000 = 50.0%"
    assert formulas["$360,000"] == "625,000 − 265,000 = $360,000"


@pytest.mark.parametrize("answer,flagged", [
    # Wrong arithmetic over bare amounts is still flagged.
    ("625,000 − 265,000 = $370,000 more than Indirect.", ["$370,000"]),
    # Bare inputs that aren't in the sources don't make a figure calculated.
    ("700,000 − 265,000 = $435,000 more.", ["$435,000"]),
    # A year is not an amount: "2027 − 2026" doesn't explain $1.
    ("Between 2026 and 2027 it grew by $1.", ["$1"]),
])
def test_bare_operands_do_not_excuse_unsupported_figures(answer, flagged):
    assert check_figures(answer, _as_sources(CATEGORY_SHEET))[0] == flagged


@pytest.mark.parametrize("answer,flagged", [
    # Review of #1152: bare numbers listed in a sentence are not operands.
    # $0.9M is invented; 240,000 + 241,000 + 246,000 + 219,000 is near it only
    # within "$0.9M"'s ±$50K rounding.
    ("Yearly totals are 304,000, 240,000, 241,000, 246,000 and 219,000; equipment adds roughly $0.9M.", ["$0.9M"]),
    # Years 1-3 are $785K; "$1M" is within ±$500K of 304,000 + 240,000.
    ("Years 1-3 (304,000, 240,000 and 241,000) cost about $1M.", ["$1M"]),
    # Written working must equal the figure, not just round to it.
    ("Years 1-3: 304,000 + 240,000 = $1M.", ["$1M"]),
    # A leading minus is kept: -265,000 + 625,000 is $360,000, not $890,000.
    ("-265,000 + 625,000 = $890,000 net.", ["$890,000"]),
    # Another currency is not dollars.
    ("€625,000 − 265,000 = $360,000 more.", ["$360,000"]),
    # A percentage needs working that divides.
    ("625,000 + 265,000 = 50% of the budget.", ["50%"]),
    # The 100× error: 625,000 ÷ 1,250,000 is 50%, not 0.5%.
    ("625,000 ÷ 1,250,000 = 0.5% of the budget.", ["0.5%"]),
])
def test_bare_numbers_do_not_clear_invented_figures(answer, flagged):
    sources = _as_sources(CATEGORY_SHEET)
    assert check_figures(answer, sources)[0] == flagged
    # The same derivation backs Page figure checks and citation verdicts.
    assert _formulas(answer, sources) == {}


@pytest.mark.parametrize("answer,figure,formula", [
    ("-265,000 + 625,000 = $360,000 net.", "$360,000", "-265,000 + 625,000 = $360,000"),
    ("625,000 minus 265,000 is $360,000.", "$360,000", "625,000 minus 265,000 = $360,000"),
    ("Years 1-3: 304,000 + 240,000 + 241,000 = $785K.", "$785K", "304,000 + 240,000 + 241,000 = $785K"),
    ("625,000 divided by 1,250,000 is 50%.", "50%", "625,000 divided by 1,250,000 = 50%"),
])
def test_written_working_is_evaluated_as_written(answer, figure, formula):
    sources = _as_sources(CATEGORY_SHEET)
    assert check_figures(answer, sources)[0] == []
    assert _formulas(answer, sources) == {figure: formula}

def test_a_negative_claim_with_no_figures_is_unchecked_not_not_found():
    from app.services.citation_grounding import UNCHECKED

    page = "This page covers indirect costs and budgets."
    assert _judge('The notice does not mention "cost sharing"', page) == UNCHECKED
    # A comparison whose figure is on no page is still not found.
    assert _judge("$30,000 exceeds the cap", "The cap is $20,000.") == NOT_FOUND
