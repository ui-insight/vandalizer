"""The ``query_table`` chat tool reads only what this chat may read (#1291).

It follows ``get_document_text``: a library document must belong to the user
or their team, and a file is reachable by its filename only when it is
attached to this conversation.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.services import assistant_capabilities, chat_tools, llm_service
from app.services.chat_service import _build_open_documents_block
from app.services import spreadsheet_tables as st
from app.services.chat_table_tool import TableFilter, query_table, run_query
from tests.test_spreadsheet_tables import _pipe

SHEET = _pipe(["Unit", "Category", "Amount"], ["a", "x", "10"], ["b", "y", "20.5"], ["c", "x", "5"], ["Total", "", "35.5"])
CSV = "Unit,Amount\na,1\nb,2\n"


def _doc(uuid="doc-1", **overrides):
    values = dict(uuid=uuid, title="awards.xlsx", extension="xlsx", raw_text=SHEET, user_id="me", team_id="team-1",
                  extraction_nonletter_ratio=None)
    return SimpleNamespace(**{**values, **overrides})


def _context(**overrides):
    deps = dict(user_id="me", team_id="team-1", context_document_uuids=[], documents_read=[],
                attachment_names=[], attachment_texts=[], attachment_table_texts=[], system_config_doc=None,
                table_cache={})
    return SimpleNamespace(deps=SimpleNamespace(**{**deps, **overrides}))


def _library(*docs):
    by_uuid = {doc.uuid: doc for doc in docs}

    class Query:
        def __eq__(self, other):
            return ("uuid", other)

    def find_one(condition):
        async def result():
            return by_uuid.get(condition[1])
        return result()

    def find(query):
        wanted = query["uuid"]["$in"]
        return SimpleNamespace(to_list=AsyncMock(return_value=[by_uuid[u] for u in wanted if u in by_uuid]))

    return patch("app.models.document.SmartDocument", SimpleNamespace(uuid=Query(), find_one=find_one, find=find))


async def test_a_library_spreadsheet_the_user_may_read_is_totalled_and_recorded_as_read():
    context = _context()
    with _library(_doc()):
        result = await query_table(context, "aggregate", document="doc-1", column="Amount", function="sum")
    assert result["value"] == "35.5" and result["document"] == "awards.xlsx"
    assert "1 row left out on the reading that it is a total or summary row" in result["description"]
    assert context.deps.documents_read == ["doc-1"]


@pytest.mark.parametrize("owner", [
    dict(user_id="someone-else", team_id="team-2"),
    dict(user_id="someone-else", team_id=None),
])
async def test_another_teams_spreadsheet_is_refused_without_reading_it(owner):
    context = _context()
    with _library(_doc(**owner)):
        result = await query_table(context, "aggregate", document="doc-1", column="Amount", function="sum")
    assert result == {"error": "You do not have access to this document."}
    assert context.deps.documents_read == [] and context.deps.table_cache == {}


async def test_a_user_without_a_team_reads_only_their_own_documents():
    with _library(_doc(team_id="team-1", user_id="someone-else")):
        result = await query_table(_context(team_id=None), "describe", document="doc-1")
    assert result == {"error": "You do not have access to this document."}
    with _library(_doc(team_id=None)):
        assert (await query_table(_context(team_id=None), "describe", document="doc-1"))["operation"] == "describe"


async def test_a_file_attached_to_this_chat_is_read_by_filename_or_as_the_only_spreadsheet():
    context = _context(attachment_names=["notes.txt", "export.csv"], attachment_texts=["hello", CSV])
    with _library():
        named = await query_table(context, "aggregate", document="Export.csv", column="Amount", function="sum")
        implied = await query_table(context, "aggregate", function="count")
    assert named["value"] == "3" and named["document"] == "export.csv"
    assert implied["value"] == "2"


async def test_a_filename_not_attached_to_this_chat_cannot_be_reached():
    context = _context(attachment_names=["export.csv"], attachment_texts=[CSV])
    with _library(_doc(uuid="other", title="payroll.xlsx", user_id="someone-else", team_id="team-2")):
        result = await query_table(context, "describe", document="payroll.xlsx")
    assert "No spreadsheet “payroll.xlsx” is attached to this chat" in result["error"]


async def test_a_title_resolves_only_among_this_chats_documents_and_still_checks_access():
    mine = _doc(uuid="mine", title="awards.xlsx")
    with _library(mine):
        result = await query_table(_context(context_document_uuids=["mine"]), "aggregate",
                                   document="awards.xlsx", function="count")
    assert result["value"] == "3"
    theirs = _doc(uuid="theirs", title="awards.xlsx", user_id="someone-else", team_id="team-2")
    with _library(theirs):
        refused = await query_table(_context(context_document_uuids=["theirs"]), "describe", document="awards.xlsx")
    assert refused == {"error": "You do not have access to this document."}


async def test_the_spreadsheet_must_be_named_when_several_are_attached_and_must_be_a_spreadsheet():
    two = _context(context_document_uuids=["doc-1"], attachment_names=["export.csv"], attachment_texts=[CSV])
    with _library(_doc()):
        result = await query_table(two, "describe")
    assert result["error"] == "Say which spreadsheet to read."
    assert "awards.xlsx (uuid: doc-1)" in result["hint"] and "export.csv (attached file)" in result["hint"]
    with _library(_doc(title="notice.pdf", extension="pdf")):
        pdf = await query_table(_context(), "describe", document="doc-1")
    assert "is not a spreadsheet" in pdf["error"]
    with _library():
        assert (await query_table(_context(), "describe"))["error"] == "No spreadsheet is attached to this chat."


async def test_filters_from_the_model_arrive_as_text_or_numbers():
    with _library(_doc()):
        result = await query_table(
            _context(), "aggregate", document="doc-1", function="count",
            filters=[TableFilter(column="Amount", op=">=", value=10), TableFilter(column="Category", value="x")],
        )
    assert result["value"] == "1" and result["where"] == ["Amount ≥ 10", "Category = x"]


async def test_a_sheet_is_parsed_once_per_turn():
    context = _context()
    with _library(_doc()), patch("app.services.spreadsheet_tables.parse_tables",
                                 wraps=__import__("app.services.spreadsheet_tables", fromlist=["x"]).parse_tables) as parse:
        await query_table(context, "describe", document="doc-1")
        await query_table(context, "aggregate", document="doc-1", function="count")
    assert parse.call_count == 1


def test_the_tool_is_registered_as_a_read_and_placed_on_the_assistant_page():
    names = [tool.__name__ for tool in chat_tools.TOOLS]
    assert "query_table" in names
    assert "query_table" in chat_tools.COMPACTABLE_TOOLS and "query_table" in chat_tools.PARALLEL_SAFE_TOOLS
    files = next(c for c in assistant_capabilities.ALWAYS_ON if c.id == "files")
    assert "query_table" in files.tools


def test_the_prompt_routes_sheet_totals_counts_and_rankings_to_the_tool():
    prompt = llm_service.AGENTIC_CHAT_SYSTEM_PROMPT
    assert "→ query_table, however the question is worded and without being asked to calculate" in prompt
    assert "\"there is no total in the document\" is never the answer" in prompt
    assert "comes from query_table, never from reading the cells" in llm_service.DOCUMENT_CHAT_RULES
    doc = query_table.__doc__
    assert "If the sheet has no total row, compute the total here" in doc


def test_an_attached_spreadsheet_is_listed_with_the_tool_to_use_and_other_files_are_not():
    block = _build_open_documents_block(
        [SimpleNamespace(uuid="s1", title="export.xlsx", extension="xlsx"),
         SimpleNamespace(uuid="p1", title="notice.pdf", extension="pdf")],
        [SimpleNamespace(filename="data.csv"), SimpleNamespace(filename="memo.docx")],
    )
    lines = {line.split('"')[1]: line for line in block.splitlines() if line.startswith("- ")}
    assert "call query_table with this uuid as document" in lines["export.xlsx"]
    assert "call query_table with this filename as document" in lines["data.csv"]
    assert "query_table" not in lines["notice.pdf"] and "query_table" not in lines["memo.docx"]


# ---------------------------------------------------------------------------
# In a turn: the figures the tool returns are computed, not recalled
# ---------------------------------------------------------------------------

LEDGER = _pipe(["Unit", "Category", "Amount"], ["a", "x", "1200.5"], ["b", "y", "2300"], ["c", "x", "4100.25"])
FROM_TOOL = (
    "The total Amount is $7,600.75 (sum of Amount over 3 rows). By category: x is $5,300.75 from 2 rows "
    "and y is $2,300 from 1 row, so x has the highest total Amount."
)


def _turn_agent(replies):
    import json

    from pydantic_ai import Agent
    from pydantic_ai.messages import RetryPromptPart
    from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

    from app.services.calculation_claims import require_calculated_figures
    from app.services.chat_table_claims import require_table_claims
    from app.services.llm_service import CHAT_OUTPUT_RETRIES

    async def model(messages, info: AgentInfo):
        if not any(type(p).__name__ == "ToolReturnPart" for m in messages for p in m.parts):
            yield {0: DeltaToolCall(name="query_table", json_args=json.dumps({
                "operation": "aggregate", "document": "doc-1", "column": "Amount", "function": "sum",
                "group_by": "Category"}))}
            return
        retried = any(isinstance(p, RetryPromptPart) for p in messages[-1].parts)
        yield replies[1] if retried and len(replies) > 1 else replies[0]

    # The turn's send-back budget as in production: with none in reserve the check keeps the reply.
    agent = Agent(FunctionModel(stream_function=model), deps_type=SimpleNamespace, tools=[query_table],
                  retries={"output": CHAT_OUTPUT_RETRIES})
    agent.output_validator(require_calculated_figures)
    agent.output_validator(require_table_claims)
    return agent


async def _turn(agent, question):
    from pydantic_ai import Agent

    deps = _context(context_document_uuids=["doc-1"], user_message=question, calculation_retry_used=False,
                    table_claims_retry_used=False).deps
    with _library(_doc(raw_text=LEDGER)):
        async with agent.iter(question, deps=deps) as run:
            async for node in run:
                if Agent.is_model_request_node(node) or Agent.is_call_tools_node(node):
                    async with node.stream(run.ctx) as stream:
                        async for _ in stream:
                            pass
    return run.result, deps


async def test_figures_stated_from_the_tool_pass_every_check_without_a_retry():
    from pydantic_ai.messages import RetryPromptPart, ToolReturnPart

    result, deps = await _turn(_turn_agent([FROM_TOOL]), "Total Amount, and by category?")
    assert result.output == FROM_TOOL
    parts = [p for m in result.all_messages() for p in m.parts]
    assert not [p for p in parts if isinstance(p, RetryPromptPart)]
    returned = next(p for p in parts if isinstance(p, ToolReturnPart)).content
    assert [(g["group"], g["value"]) for g in returned["groups"]] == [("x", "5300.75"), ("y", "2300")]
    assert returned["overall"]["value"] == "7600.75"
    assert not deps.calculation_retry_used and not deps.table_claims_retry_used


async def test_tool_figures_put_against_the_wrong_category_are_sent_back():
    from pydantic_ai.messages import RetryPromptPart

    swapped = "By category:\n- x: $2,300\n- y: $5,300.75"
    right = "By category:\n- x: $5,300.75\n- y: $2,300"
    result, deps = await _turn(_turn_agent([swapped, right]), "Total Amount by category?")
    assert result.output == right and deps.table_claims_retry_used
    retry = next(p for m in result.all_messages() for p in m.parts if isinstance(p, RetryPromptPart))
    assert "$2,300 is not a figure query_table returned for x" in retry.content and "5,300.75" in retry.content


def test_a_figure_the_tool_computed_is_listed_with_what_it_covered():
    import json

    from app.services import spreadsheet_tables as st
    from app.services.chat_table_tool import run_query, table_formulas

    tables = st.parse_tables(LEDGER, document="ledger.xlsx", extension="xlsx")
    grouped = json.dumps(run_query(tables, "aggregate", function="sum", column="Amount", group_by="Category"))
    counted = json.dumps(run_query(tables, "aggregate", function="count", group_by="Category"))
    assert table_formulas(FROM_TOOL + " Unrelated: $99.", [grouped, counted]) == {
        "$7,600.75": "sum of Amount by Category over 3 rows in 2 groups = 7,600.75",
        "$5,300.75": "sum of Amount where Category = x (2 rows) = 5,300.75",
        "$2,300": "sum of Amount where Category = y (1 rows) = 2,300",
    }
    assert table_formulas("x is $2", [counted]) == {}  # A count is not a dollar amount.
    assert table_formulas(FROM_TOOL, ["not json"], skip=set()) == {}


async def test_two_attachments_with_one_filename_are_told_apart_not_silently_merged():
    """Two files named budget.xlsx: the tool must not answer from the last one."""
    from app.services.chat_table_tool import turn_tables

    first = "## S\n" + _pipe(["Unit", "Amount"], ["a", "1"])
    second = "## S\n" + _pipe(["Unit", "Amount"], ["a", "1000"])
    context = _context(attachment_names=["budget.xlsx", "budget.xlsx"], attachment_texts=[first, second])
    with _library():
        unnamed = await query_table(context, "aggregate", column="Amount", function="sum")
        named = await query_table(context, "aggregate", document="budget.xlsx", column="Amount", function="sum")
        one = await query_table(context, "aggregate", document="budget.xlsx (attachment 1)", column="Amount", function="sum")
        two = await query_table(context, "aggregate", document="budget.xlsx (attachment 2)", column="Amount", function="sum")
        tables = await turn_tables(context.deps)
    assert "value" not in unnamed and "budget.xlsx (attachment 1)" in unnamed["hint"] and "budget.xlsx (attachment 2)" in unnamed["hint"]
    assert "value" not in named and named["error"] == "2 files named “budget.xlsx” are attached to this chat."
    assert "“budget.xlsx (attachment 1)” or “budget.xlsx (attachment 2)”" in named["hint"]
    assert (one["value"], one["document"]) == ("1", "budget.xlsx (attachment 1)")
    assert (two["value"], two["document"]) == ("1000", "budget.xlsx (attachment 2)")
    assert [t.document for t in tables] == ["budget.xlsx (attachment 1)", "budget.xlsx (attachment 2)"]


async def test_two_attached_library_documents_with_one_title_need_the_uuid():
    context = _context(context_document_uuids=["d1", "d2"])
    with _library(_doc(uuid="d1"), _doc(uuid="d2")):
        result = await query_table(context, "aggregate", document="awards.xlsx", column="Amount", function="sum")
    assert "value" not in result and "d1; d2" in result["hint"]


async def test_the_whole_sheet_is_computed_when_the_upload_kept_it_though_the_model_got_a_cut_copy():
    """A chat attachment is stored cut at 50,000 characters (the model sees
    the first 10,000); the tool reads the full text stored beside it, so the
    total covers every row."""
    rows = [["Unit", "Amount"], *[[f"Unit {i}", str(i)] for i in range(1, 6001)]]
    full = "## Data\n\n" + _pipe(*rows)
    cut = full[:50000] + "\n\n[Content truncated...]"
    whole = _context(attachment_names=["big.xlsx"], attachment_texts=[cut], attachment_table_texts=[full])
    partial = _context(attachment_names=["big.xlsx"], attachment_texts=[cut], attachment_table_texts=[None])
    with _library():
        total = await query_table(whole, "aggregate", column="Amount", function="sum")
        short = await query_table(partial, "aggregate", column="Amount", function="sum")
    assert total["value"] == str(sum(range(1, 6001))) and total["rows"] == 6000 and "incomplete" not in total
    assert short["incomplete"] is True and short["rows"] < 6000 and "INCOMPLETE" in short["description"]


def test_an_upload_keeps_a_spreadsheets_whole_text_beside_the_cut_copy_and_never_returns_it():
    import inspect

    from app.models.chat import MAX_ATTACHMENT_TABLE_TEXT, FileAttachment
    from app.routers import chat as chat_router

    attachment = FileAttachment.model_construct(filename="big.xlsx", content="cut", table_text="whole", user_id="me",
                                                created_at=None, file_type=".xlsx")
    assert "table_text" not in attachment.to_dict() and "whole" not in str(attachment.to_dict())
    source = inspect.getsource(chat_router)
    assert "table_text = content_text[:MAX_ATTACHMENT_TABLE_TEXT]" in source and "if ext in SPREADSHEET_EXTENSIONS" in source
    assert MAX_ATTACHMENT_TABLE_TEXT <= 4_000_000  # well inside one MongoDB document


def test_the_prompt_does_not_promise_rows_the_tool_was_never_given():
    prompt = llm_service.AGENTIC_SYSTEM_PROMPT if hasattr(llm_service, "AGENTIC_SYSTEM_PROMPT") else ""
    source = prompt or open(llm_service.__file__).read()
    assert "It reads every row of the sheet" not in source
    assert "when its result says INCOMPLETE" in source
    assert "exactly" not in (query_table.__doc__ or "").split("Operations:")[0]


async def test_the_whole_sheet_is_fetched_by_id_only_when_a_turn_computes_over_it():
    """Chat loads a conversation's attachments without the whole text (it can
    be megabytes); the tool reads that one field by id, once a turn."""
    from unittest.mock import AsyncMock, patch

    rows = [["Unit", "Amount"], *[[f"Unit {i}", str(i)] for i in range(1, 6001)]]
    full = "## Data\n\n" + _pipe(*rows)
    cut = full[:50000] + "\n\n[Content truncated...]"
    context = _context(attachment_names=["notes.pdf", "big.xlsx"], attachment_texts=["A letter.", cut],
                       attachment_ids=["id-pdf", "id-sheet"], attachment_table_texts=[])
    with _library(), patch("app.services.chat_table_tool.stored_table_text", new=AsyncMock(return_value=full)) as load:
        load.assert_not_awaited()  # Nothing is read until the tool runs.
        total = await query_table(context, "aggregate", column="Amount", function="sum")
        again = await query_table(context, "aggregate", function="count")
    # Only the spreadsheet's, and only once for the turn's two calls.
    load.assert_awaited_once_with("id-sheet")
    assert total["value"] == str(sum(range(1, 6001))) and "incomplete" not in total and again["value"] == "6000"

    # No stored copy (an older upload, or the read failed): the cut copy, said to be INCOMPLETE.
    context = _context(attachment_names=["big.xlsx"], attachment_texts=[cut], attachment_ids=["id-sheet"],
                       attachment_table_texts=[])
    with _library(), patch("app.services.chat_table_tool.stored_table_text", new=AsyncMock(return_value=None)):
        short = await query_table(context, "aggregate", column="Amount", function="sum")
    assert short["incomplete"] is True and short["rows"] < 6000


async def test_a_failed_read_of_the_whole_sheet_costs_the_whole_sheet_not_the_turn():
    from unittest.mock import MagicMock, patch

    from app.services.chat_table_tool import stored_table_text

    with patch("app.models.chat.FileAttachment") as attachment:
        attachment.get_motor_collection = MagicMock(side_effect=RuntimeError("database away"))
        assert await stored_table_text("id-sheet") is None
    assert await stored_table_text(None) is None


async def test_the_header_row_can_be_set_from_the_tool_and_a_doubtful_read_says_how():
    headerless = _pipe(["Alice", "2020", "50000"], ["Bob", "2019", "60000"], ["Cara", "2021", "70000"])
    context = _context(context_document_uuids=["doc-1"])
    with _library(_doc(raw_text=headerless)):
        read = await query_table(context, "aggregate", function="count")
        forced = await query_table(context, "aggregate", function="count", header_row=1)
        bad = await query_table(context, "aggregate", function="count", header_row=40)
    assert read["value"] == "3" and "NO HEADER ROW" in read["description"] and "header_row=1" in read["description"]
    assert forced["value"] == "2" and "value" not in bad and "error" in bad
    # As a model may write it.
    tables = st.parse_tables(SHEET, document="awards.xlsx", extension="xlsx")
    assert run_query(tables, "aggregate", function="count", header_row="none")["read_as"].startswith("NO HEADER ROW")
    assert "error" in run_query(tables, "aggregate", function="count", header_row="the second one")
    assert "header_row" in (query_table.__doc__ or "")
