"""Budget arithmetic in chat: the calculate tool, the "calculated" label, and the
send-back for figures worked out in the model's head (NIH R01 budget ticket)."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pydantic_ai import Agent, ModelRetry, RunContext
from pydantic_ai.messages import RetryPromptPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from app.services.calculation_claims import CALCULATION_RETRY_INSTRUCTION, require_calculated_figures
from app.services.chat_calculator import Calculation, run
from app.services.kb_answer_grounding import calculated_only, calculation_formulas, unsupported_figures

# The ticket's sheet: five cost rows, an indirect row, and stated totals.
SHEET = """## Budget
| Category | Y1 | Y2 | Y3 | Y4 | Y5 | Total |
| --- | --- | --- | --- | --- | --- | --- |
| Personnel | $200,000 | $150,000 | $150,000 | $152,000 | $140,000 | $792,000 |
| Equipment | $15,000 | $15,000 | $0 | $0 | $0 | $30,000 |
| Travel | $8,000 | $6,000 | $6,000 | $7,000 | $5,000 | $32,000 |
| Supplies | $20,000 | $6,000 | $20,000 | $20,000 | $15,000 | $81,000 |
| Other | $10,000 | $10,000 | $10,000 | $10,000 | $10,000 | $50,000 |
| Total | $304,000 | $240,000 | $241,000 | $246,000 | $219,000 | $1,250,000 |
Indirect costs are expected to be $51k–$57k per year, $265,000 in total."""
ROWS = {"Personnel": [200000, 150000, 150000, 152000, 140000], "Equipment": [15000, 15000, 0, 0, 0],
        "Travel": [8000, 6000, 6000, 7000, 5000], "Supplies": [20000, 6000, 20000, 20000, 15000],
        "Other": [10000] * 5}
TOTALS = [304000, 240000, 241000, 246000, 219000]


def _steps(results):
    return {s["label"]: s for s in results["steps"]}


def test_ticket_budget_reconciles_exactly_with_every_row():
    calcs = []
    for year in range(5):
        terms = " + ".join(str(values[year]) for values in ROWS.values())
        calcs.append(Calculation(label=f"Y{year + 1} direct", expression=terms))
        calcs.append(Calculation(label=f"Y{year + 1} indirect", expression=f"{TOTALS[year]} - {{Y{year + 1} direct}}"))
        calcs.append(Calculation(label=f"Y{year + 1} in range", expression=f"51000 <= {{Y{year + 1} indirect}} <= 57000"))
    calcs.append(Calculation(label="Indirect total", expression=", ".join(f"{{Y{y} indirect}}" for y in range(1, 6)).join(["sum(", ")"])))
    steps = _steps(run(calcs))
    assert [steps[f"Y{y} direct"]["result"] for y in range(1, 6)] == ["253,000", "187,000", "186,000", "189,000", "170,000"]
    assert [steps[f"Y{y} indirect"]["result"] for y in range(1, 6)] == ["51,000", "53,000", "55,000", "57,000", "49,000"]
    assert [steps[f"Y{y} in range"]["check"] for y in range(1, 6)] == [True, True, True, True, False]
    assert steps["Indirect total"]["result"] == "265,000"
    assert steps["Y2 indirect"]["expression"] == "240000 - (187000)"


@pytest.mark.parametrize("expression, expected", [
    ("0.1 + 0.2", "0.3"),
    ("round(51234 / 1000) * 1000", "51,000"),
    ("max(1, 5, 3) - min(4, 2)", "3"),
    ("(1250000 - 985000) / 1250000 * 100", "21.2"),
    ("2 ** 10", "1,024"),
])
def test_exact_arithmetic(expression, expected):
    assert run([Calculation(label="x", expression=expression)])["steps"][0]["result"] == expected


@pytest.mark.parametrize("expression, error", [
    ("__import__('os').system('ls')", "Only numbers"),
    ("open('/etc/passwd')", "Only numbers"),
    ("sum(1,250,000)", "thousands separators"),
    ("1 / 0", "Division by zero"),
    ("10 ** 100", "Powers"),
    ("{missing} + 1", "No earlier step"),
    ("1 +", "Not a valid expression"),
])
def test_unsafe_or_ambiguous_input_is_refused_not_guessed(expression, error):
    step = run([Calculation(label="x", expression=expression)])["steps"][0]
    assert error in step["error"] and "result" not in step


def test_currency_symbols_are_accepted_and_failed_steps_stay_out_of_references():
    steps = _steps(run([
        Calculation(label="a", expression="$15,000"),
        Calculation(label="b", expression="$15000 + $5000"),
        Calculation(label="c", expression="{a} + 1"),
    ]))
    assert "error" in steps["a"] and steps["b"]["result"] == "20,000"
    assert "No earlier step" in steps["c"]["error"]


def test_calculated_figures_are_labelled_not_flagged_as_general_knowledge():
    output = json.dumps(run([Calculation(label="Y1", expression="253000"), Calculation(label="rate", expression="51000 / 253000 * 100")]))
    answer = "Y1 direct costs are $253k (20.2% indirect). Unrelated: $99,000."
    flagged = unsupported_figures(answer, "")
    assert calculated_only(flagged, answer, [output]) == ["$253k", "20.2%"]


def test_calculated_figures_carry_the_step_as_their_formula():
    # Merged onto 6ef022e1's calculated_figures shape ({figure, formula}).
    output = json.dumps(run([Calculation(label="Y1 direct", expression="200000 + 15000 + 8000 + 20000 + 10000")]))
    assert calculation_formulas(["$253k", "$99,000"], [output]) == {
        "$253k": "Y1 direct: 200000 + 15000 + 8000 + 20000 + 10000 = 253,000",
    }


@pytest.mark.parametrize("expression", [
    "1e400",  # a float literal that is infinite
    "9e999999 * 9e999999",  # Decimal overflow
    "-" * 1500 + "1",  # recursion past the stack limit
    "0 ** -1",
])
def test_pathological_input_is_a_step_error_not_a_crash(expression):
    step = run([Calculation(label="x", expression=expression)])["steps"][0]
    assert "error" in step and "result" not in step


def test_later_steps_use_full_precision_not_the_displayed_rounding():
    steps = _steps(run([
        Calculation(label="rate", expression="1 / 3"),
        Calculation(label="amount", expression="{rate} * 300000"),
    ]))
    assert steps["rate"]["result"] == "0.333333"
    # 0.333333 × 300000 would be 99,999.9.
    assert steps["amount"]["result"] == "100,000"


def _agent(replies: list[str], calculate_first: bool = False):
    async def model(messages, info: AgentInfo):
        if calculate_first and not any(type(p).__name__ == "ToolReturnPart" for m in messages for p in m.parts):
            yield {0: DeltaToolCall(name="calculate", json_args=json.dumps({"calculations": [
                {"label": "Y1 direct", "expression": "200000 + 15000 + 8000 + 20000 + 10000"},
                {"label": "Y1 indirect", "expression": "304000 - {Y1 direct}"},
            ]}))}
            return
        retried = any(isinstance(p, RetryPromptPart) for p in messages[-1].parts)
        yield replies[1] if retried and len(replies) > 1 else replies[0]

    agent = Agent(FunctionModel(stream_function=model), deps_type=SimpleNamespace)

    @agent.tool
    def calculate(ctx: RunContext[SimpleNamespace], calculations: list[Calculation]) -> dict:
        return run(calculations)

    agent.output_validator(require_calculated_figures)
    return agent


async def _run(agent, deps):
    async with agent.iter("Do the numbers in this budget add up?", deps=deps) as run_:
        async for node in run_:
            if Agent.is_model_request_node(node) or Agent.is_call_tools_node(node):
                async with node.stream(run_.ctx) as stream:
                    async for _ in stream:
                        pass
    return run_.result.output


def _deps(**kw):
    return SimpleNamespace(context_document_uuids=["budget"], documents_read=[], user_message="Do the numbers add up?",
                           calculation_retry_used=False, **kw)


TICKET_REPLY = "Direct costs by year: Y1 $243k, Y2 $205k. Indirect needed: Y1 $61k."
CALCULATED = "Calculated from the table: Y1 direct $253,000 (all five rows), so Y1 indirect is $51,000."
FROM_SHEET = "Y1 totals $304,000 and the budget totals $1,250,000, as stated in the sheet."


def test_calculation_retry_requires_the_complete_revised_answer():
    assert "complete revised reply" in CALCULATION_RETRY_INSTRUCTION
    assert "preserving every supported section" in CALCULATION_RETRY_INSTRUCTION
    assert "Do not repeat your previous reply" not in CALCULATION_RETRY_INSTRUCTION


@pytest.mark.asyncio
async def test_head_arithmetic_about_a_document_is_sent_back_once():
    with patch("app.services.calculation_claims._document_texts", AsyncMock(return_value=[SHEET])):
        assert await _run(_agent([TICKET_REPLY, CALCULATED]), _deps()) == CALCULATED
        # A second miss is accepted rather than failing the turn.
        assert await _run(_agent([TICKET_REPLY]), _deps()) == TICKET_REPLY


@pytest.mark.asyncio
async def test_figures_from_the_sheet_or_a_calculate_step_pass():
    with patch("app.services.calculation_claims._document_texts", AsyncMock(return_value=[SHEET])):
        assert await _run(_agent([FROM_SHEET, "retried"]), _deps()) == FROM_SHEET
        assert await _run(_agent([CALCULATED, "retried"], calculate_first=True), _deps()) == CALCULATED


@pytest.mark.asyncio
async def test_turns_without_documents_are_not_checked():
    texts = AsyncMock(return_value=[SHEET])
    with patch("app.services.calculation_claims._document_texts", texts):
        deps = _deps()
        deps.context_document_uuids = []
        assert await _run(_agent([TICKET_REPLY, "retried"]), deps) == TICKET_REPLY
    texts.assert_not_awaited()


def test_a_share_the_tool_returned_as_a_fraction_matches_its_percentage():
    """Support ticket: "625000 / 1250000 = 0.5", stated as "50.0%", was flagged."""
    output = json.dumps(run([Calculation(label="Personnel share", expression="625000 / 1250000"),
                             Calculation(label="Gap", expression="625000 - 265000")]))
    assert calculation_formulas(["50.0%", "50%", "$360,000", "0.5%"], [output]) == {
        "50.0%": "Personnel share: 625000 / 1250000 = 0.5",
        "50%": "Personnel share: 625000 / 1250000 = 0.5",
        "$360,000": "Gap: 625000 - 265000 = 360,000",
    }  # "0.5%" is the share off by 100×, so it stays unmatched.
    # A step that doesn't divide is not read as a share: 0.5 isn't 50%.
    plain = json.dumps(run([Calculation(label="Half", expression="0.25 + 0.25")]))
    assert calculation_formulas(["50%"], [plain]) == {}
    # A step that already scales its share is compared as written.
    scaled = json.dumps(run([Calculation(label="Share", expression="625000 / 1250000 * 100")]))
    assert calculation_formulas(["50%", "5000%"], [scaled]) == {"50%": "Share: 625000 / 1250000 * 100 = 50"}
@pytest.mark.asyncio
async def test_deterministically_derived_conditional_figure_does_not_retry():
    document = "The maximum direct-cost request is $180,000. Indirect costs may not exceed 25% of direct costs."
    reply = "If direct costs were reduced to $180,000, indirect costs would be $45,000 (25% × $180,000)."
    with patch("app.services.calculation_claims._document_texts", AsyncMock(return_value=[document])):
        assert await _run(_agent([reply, "retried"]), _deps()) == reply


@pytest.mark.asyncio
async def test_overage_explanation_requires_the_explicit_subtraction():
    document = "Direct-cost total: $200,000. Maximum direct-cost request: $180,000."
    incomplete = "The overage is $20,000, calculated by comparing the proposal and cap."
    complete = "The overage is $200,000 − $180,000 = $20,000."
    deps = _deps()
    deps.user_message = "Explain exactly how the direct-cost overage was calculated."
    with patch("app.services.calculation_claims._document_texts", AsyncMock(return_value=[document])):
        assert await _run(_agent([incomplete, complete]), deps) == complete


@pytest.mark.asyncio
async def test_overage_equation_is_still_required_after_an_arithmetic_retry():
    document = "Direct-cost total: $200,000. Maximum direct-cost request: $180,000."
    incomplete = "The proposal exceeds the cap by $20,000."
    deps = _deps()
    deps.user_message = "Explain exactly how the direct-cost overage was calculated without running another tool."
    deps.calculation_retry_used = True
    deps.overage_retry_used = False
    ctx = SimpleNamespace(partial_output=False, messages=[], deps=deps)
    with patch("app.services.calculation_claims._document_texts", AsyncMock(return_value=[document])):
        with pytest.raises(ModelRetry, match="omits the explicit subtraction"):
            await require_calculated_figures(ctx, incomplete)
        assert deps.overage_retry_used is True


@pytest.mark.asyncio
async def test_hyphenated_words_do_not_count_as_an_overage_subtraction():
    document = "Direct-cost total: $200,000. Maximum direct-cost request: $180,000."
    incomplete = "The direct-cost overage = proposed-cap; the result is $20,000."
    complete = "The overage is $200,000 − $180,000 = $20,000."
    deps = _deps()
    deps.user_message = "Explain exactly how the direct-cost overage was calculated."
    with patch("app.services.calculation_claims._document_texts", AsyncMock(return_value=[document])):
        assert await _run(_agent([incomplete, complete]), deps) == complete


@pytest.mark.asyncio
async def test_multi_document_money_claims_require_page_citations():
    documents = ["Direct-cost total: $200,000", "Maximum direct-cost request: $180,000"]
    uncited = "**Total Direct Costs:** $200,000\n**Allowed Cap:** $180,000"
    cited = (
        "**Total Direct Costs:** $200,000 [proposal-draft.pdf, p. 2]\n"
        "**Allowed Cap:** $180,000 [sponsor-notice.pdf, p. 3]"
    )
    deps = _deps()
    deps.context_document_uuids = ["proposal", "notice"]
    deps.citation_retry_used = False
    ctx = SimpleNamespace(partial_output=False, messages=[], deps=deps)
    with patch("app.services.calculation_claims._document_texts", AsyncMock(return_value=documents)):
        with pytest.raises(ModelRetry, match="money, percentage, and document-date claim"):
            await require_calculated_figures(ctx, uncited)
        assert deps.citation_retry_used is True
        assert await require_calculated_figures(ctx, uncited) == uncited
        deps.citation_retry_used = False
        assert await require_calculated_figures(ctx, cited) == cited
        wrong_source = "The draft requests $200,000 [sponsor-notice.pdf, p. 3]."
        with pytest.raises(ModelRetry, match="money, percentage, and document-date claim"):
            await require_calculated_figures(ctx, wrong_source)
        deps.citation_retry_used = False
        uncited_date = "The original sponsor notice listed November 12, 2026."
        with pytest.raises(ModelRetry, match="document-date claim"):
            await require_calculated_figures(ctx, uncited_date)
        cited_date = "The original sponsor notice listed November 12, 2026 [sponsor-notice.pdf, p. 2]."
        assert await require_calculated_figures(ctx, cited_date) == cited_date
        assert await require_calculated_figures(ctx, uncited_date) == "The cited sources do not support that answer.\n"


@pytest.mark.asyncio
async def test_kb_proposal_date_requires_the_proposal_snippet():
    documents = ["Direct-cost total: $200,000", "Maximum direct-cost request: $180,000"]
    deps = _deps()
    deps.context_document_uuids = []
    deps.citation_retry_used = False
    deps.citation_annotations = {
        "kb-1": [
            {"ref": 1, "document_title": "sponsor-notice.pdf", "evidence_text": "Maximum direct-cost request: $180,000"},
            {"ref": 4, "document_title": "proposal-draft.pdf", "evidence_text": "Internal tracking deadline: November 12, 2026"},
        ],
    }
    ctx = SimpleNamespace(partial_output=False, messages=[], deps=deps)
    uncited = "The proposal draft shows November 12, 2026 [S1]."
    cited = "The proposal draft shows November 12, 2026 [S4]."
    with patch("app.services.calculation_claims._document_texts", AsyncMock(return_value=documents)):
        with pytest.raises(ModelRetry, match="document-date claim"):
            await require_calculated_figures(ctx, uncited)
        # Sent back once; a cited line is never dropped (its citation is the
        # citation checks' to judge), so it is kept as written.
        assert await require_calculated_figures(ctx, uncited) == uncited
        assert await require_calculated_figures(ctx, cited) == cited


@pytest.mark.asyncio
async def test_prefetched_kb_evidence_also_requires_the_proposal_snippet():
    documents = ["Direct-cost total: $200,000", "Maximum direct-cost request: $180,000"]
    deps = _deps()
    deps.context_document_uuids = []
    deps.citation_annotations = {}
    deps.kb_evidence_citations = [
        {"ref": 4, "document_title": "sponsor-notice.pdf", "evidence_text": "Maximum direct-cost request: $180,000"},
    ]
    deps.citation_retry_used = False
    ctx = SimpleNamespace(partial_output=False, messages=[], deps=deps)
    uncited = "The proposal draft lists November 12, 2026 [S4]."
    with patch("app.services.calculation_claims._document_texts", AsyncMock(return_value=documents)):
        with pytest.raises(ModelRetry, match="document-date claim"):
            await require_calculated_figures(ctx, uncited)
        assert await require_calculated_figures(ctx, uncited) == uncited


@pytest.mark.asyncio
async def test_prefetched_kb_evidence_counts_as_the_proposal_snippet():
    # [S4] resolves through kb_citations, so a pre-fetched proposal snippet
    # cites the proposal's own date (review finding 3).
    documents = ["Direct-cost total: $200,000"]
    deps = _deps()
    deps.context_document_uuids = []
    deps.citation_annotations = {}
    deps.kb_evidence_citations = [
        {"ref": 4, "document_title": "proposal-draft.pdf", "evidence_text": "Internal tracking deadline: November 12, 2026"},
    ]
    deps.citation_retry_used = False
    ctx = SimpleNamespace(partial_output=False, messages=[], deps=deps)
    cited = "The proposal draft lists November 12, 2026 [S4]."
    with patch("app.services.calculation_claims._document_texts", AsyncMock(return_value=documents)):
        assert await require_calculated_figures(ctx, cited) == cited
    assert deps.citation_retry_used is False


@pytest.mark.asyncio
async def test_a_sponsor_deadline_in_a_line_about_the_proposal_is_not_a_proposal_date():
    # "The proposal is due …" is the sponsor's deadline: any cited page backs
    # it, and the line is never sent back or dropped (review finding 2).
    deps = _deps()
    deps.context_document_uuids = ["notice", "draft"]
    deps.citation_annotations = {}
    deps.citation_retry_used = False
    ctx = SimpleNamespace(partial_output=False, messages=[], deps=deps)
    reply = "The proposal is due March 5, 2027 (sponsor-notice.pdf, p. 2)."
    with patch("app.services.calculation_claims._document_texts", AsyncMock(return_value=["Proposals are due March 5, 2027."])):
        assert await require_calculated_figures(ctx, reply) == reply
    assert deps.citation_retry_used is False


@pytest.mark.asyncio
async def test_kb_evidence_supports_a_documented_percentage_without_documents():
    deps = _deps()
    deps.context_document_uuids = []
    deps.citation_annotations = {}
    deps.kb_evidence_citations = [
        {
            "ref": 4,
            "document_title": "sponsor-notice.pdf",
            "cite_label": "sponsor-notice.pdf, p. 3",
            "evidence_text": "Indirect costs may not exceed 25% of direct costs.",
        },
    ]
    ctx = SimpleNamespace(partial_output=False, messages=[], deps=deps)
    reply = "The sponsor's limit for this opportunity is 25% of direct costs [S4]."
    with patch("app.services.calculation_claims._document_texts", AsyncMock(return_value=[])):
        assert await require_calculated_figures(ctx, reply) == reply


@pytest.mark.asyncio
async def test_a_streamed_kb_passage_counts_as_evidence():
    """The streaming layer pops a KB search's citations from
    citation_annotations once its chips are sent; the copy it keeps in
    streamed_kb_citations is still evidence for the figures."""
    deps = _deps()
    deps.citation_annotations = {}
    deps.kb_evidence_citations = []
    deps.citation_retry_used = False
    deps.streamed_kb_citations = [
        {"ref": 4, "document_title": "sponsor-notice.pdf", "cite_label": "sponsor-notice.pdf, p. 3",
         "evidence_text": "Maximum direct-cost request: $180,000 per year."},
    ]
    ctx = SimpleNamespace(partial_output=False, messages=[], deps=deps)
    reply = "The sponsor caps direct costs at $180,000 per year [S4]."
    with patch("app.services.calculation_claims._document_texts", AsyncMock(return_value=["Travel: $5,000"])):
        assert await require_calculated_figures(ctx, reply) == reply


@pytest.mark.asyncio
async def test_altered_exact_quote_is_retried_then_downgraded_to_paraphrase():
    document = "This notice does not give an exception or waiver process."
    altered = 'The notice states, "This notice does not specify an exception or waiver process."'
    supported = 'The notice states, "This notice does not give an exception or waiver process."'
    deps = _deps()
    deps.calculation_retry_used = True  # Quote checks still run after arithmetic.
    deps.exact_quote_retry_used = False
    ctx = SimpleNamespace(partial_output=False, messages=[], deps=deps)
    with patch("app.services.calculation_claims._document_texts", AsyncMock(return_value=[document])):
        with pytest.raises(ModelRetry, match="does not appear verbatim"):
            await require_calculated_figures(ctx, altered)
        paraphrased = await require_calculated_figures(ctx, altered)
        assert '"This notice does not specify' not in paraphrased
        assert "This notice does not specify an exception or waiver process." in paraphrased
        assert await require_calculated_figures(ctx, supported) == supported


@pytest.mark.asyncio
async def test_quote_of_a_document_tool_result_is_not_unquoted_by_the_figures_check():
    from pydantic_ai.messages import ModelResponse, ToolReturnPart

    deps = _deps()
    deps.calculation_retry_used = True
    deps.exact_quote_retry_used = False
    ctx = SimpleNamespace(partial_output=False, deps=deps, messages=[ModelResponse(parts=[ToolReturnPart(
        tool_name="get_document_text", tool_call_id="s1",
        content={"text": "Overall readiness: Needs Work — the budget justification is missing."},
    )])])
    reply = 'The review concluded "Overall readiness: Needs Work — the budget justification is missing."'
    with patch("app.services.calculation_claims._document_texts", AsyncMock(return_value=["Unrelated budget text."])):
        assert await require_calculated_figures(ctx, reply) == reply
    assert deps.exact_quote_retry_used is False


async def test_a_workflow_outputs_text_is_not_a_quote_source():
    from pydantic_ai import ModelRetry
    from pydantic_ai.messages import ModelResponse, ToolReturnPart

    deps = _deps()
    deps.calculation_retry_used = True
    deps.exact_quote_retry_used = False
    ctx = SimpleNamespace(partial_output=False, deps=deps, messages=[ModelResponse(parts=[ToolReturnPart(
        tool_name="get_workflow_status", tool_call_id="s1",
        content={"output": "Overall readiness: Needs Work — the budget justification is missing."},
    )])])
    reply = 'The notice says "Overall readiness: Needs Work — the budget justification is missing."'
    with patch("app.services.calculation_claims._document_texts", AsyncMock(return_value=["Unrelated budget text."])):
        with pytest.raises(ModelRetry):
            await require_calculated_figures(ctx, reply)
