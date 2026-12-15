"""A reply that points at an approval button no tool prepared is sent back."""

from types import SimpleNamespace

import pytest
from pydantic_ai import Agent, ModelRetry, RunContext
from pydantic_ai.messages import ModelResponse, RetryPromptPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from app.services.approval_claims import (
    UNPREPARED_CARD_NOTE,
    approval_card_is_live,
    promises_approval_button,
    require_approval_card,
    require_requested_save,
    require_requested_extraction,
    require_requested_workflow,
    require_workflow_status,
    unprepared_card_note,
)

# The support ticket's reply, verbatim apart from the workflow description.
TICKET_REPLY = (
    "I've prepared a new **“Multi-Agency Subaward Compliance Scan”** workflow.\n\n"
    "[Create workflow]—click the **Create workflow** button to confirm."
)


@pytest.mark.parametrize("text", [
    TICKET_REPLY,
    "Click **Run workflow** when you're ready.",
    "Press the Confirm button to proceed.",
    "Use the approval card below to create it.",
    "Hit “Approve create knowledge base” and I'll build it.",
    # Second support ticket (kimi-k3), verbatim.
    "I've prepared the workflow — review the card and use **Create workflow** if it looks right:",
    "Review the workflow card, then approve it.",
])
def test_recognizes_a_promised_approval_button(text):
    assert promises_approval_button(text)


@pytest.mark.parametrize("text", [
    "Go to Files → Upload button, then pick your PDF.",
    "In the Validate tab, click **Add Documents** and choose the award.",
    "The workflow was created. Open it from the Library.",
    "[Create workflow](https://example.org/docs) explains the editor.",
    "[ACTION:build-workflow]Build a workflow[/ACTION]",
    "Want me to create the workflow?",
    "See the run card below for the results.",
    "Use approved budget templates when you can.",
    "You can use the confirmation from the sponsor.",
])
def test_ignores_other_buttons_and_plain_offers(text):
    assert not promises_approval_button(text)


def _deps(*turns, marker=10):
    conversation = SimpleNamespace(pending_confirmations=[{"fp": f"f{t}", "turn": t} for t in turns])
    return SimpleNamespace(conversation=conversation, turn_marker=marker, approval_card_retry_used=False)


def test_a_card_from_this_turn_or_the_last_is_live():
    assert approval_card_is_live(_deps(10))
    assert approval_card_is_live(_deps(8))
    assert not approval_card_is_live(_deps(4))
    assert not approval_card_is_live(_deps())


def _agent(tool_calls: list[str]):
    """An agent whose model first writes the ticket's reply; on retry it calls the tool."""

    async def model(messages, info: AgentInfo):
        last = messages[-1].parts
        if any(isinstance(p, RetryPromptPart) for p in last):
            yield {0: DeltaToolCall(name="create_workflow", json_args='{"name": "Scan"}')}
        elif any(isinstance(p, ToolReturnPart) for p in last):
            yield "I've prepared the workflow for your approval."
        else:
            yield TICKET_REPLY

    agent = Agent(FunctionModel(stream_function=model), deps_type=SimpleNamespace)

    @agent.tool
    def create_workflow(ctx: RunContext[SimpleNamespace], name: str) -> dict:
        tool_calls.append(name)
        ctx.deps.conversation.pending_confirmations.append({"fp": "wf", "turn": ctx.deps.turn_marker})
        return {"needs_confirmation": True}

    agent.output_validator(require_approval_card)
    return agent


async def _run(agent, deps):
    """Drive the agent the way chat_stream does: agent.iter with streamed nodes."""
    async with agent.iter("Update this workflow", deps=deps) as run:
        async for node in run:
            if Agent.is_model_request_node(node) or Agent.is_call_tools_node(node):
                async with node.stream(run.ctx) as stream:
                    async for _ in stream:
                        pass
    return run.result.output


@pytest.mark.asyncio
async def test_a_promised_button_without_a_card_makes_the_model_call_the_tool():
    calls: list[str] = []
    output = await _run(_agent(calls), _deps())
    assert calls == ["Scan"]
    assert output == "I've prepared the workflow for your approval."


@pytest.mark.asyncio
async def test_a_live_card_is_left_alone():
    calls: list[str] = []
    output = await _run(_agent(calls), _deps(10))
    assert calls == []
    assert output == TICKET_REPLY


@pytest.mark.asyncio
async def test_a_second_miss_is_accepted_rather_than_failing_the_turn():
    async def stubborn(messages, info: AgentInfo):
        yield TICKET_REPLY

    agent = Agent(FunctionModel(stream_function=stubborn), deps_type=SimpleNamespace)
    agent.output_validator(require_approval_card)
    assert await _run(agent, _deps()) == TICKET_REPLY


@pytest.mark.asyncio
async def test_the_chat_agent_sends_such_a_reply_back(monkeypatch):
    from app.services import llm_service

    requests: list[list[str]] = []

    async def model(messages, info: AgentInfo):
        requests.append([type(p).__name__ for p in messages[-1].parts])
        yield TICKET_REPLY

    monkeypatch.setattr(llm_service, "get_agent_model", lambda *a, **k: FunctionModel(stream_function=model))
    llm_service._agentic_chat_agent_cache.clear()
    try:
        agent = llm_service.create_agentic_chat_agent("unit-test-model", system_config_doc={})
        deps = _deps()
        deps.queued_user_parts = []
        await _run(agent, deps)
    finally:
        llm_service._agentic_chat_agent_cache.clear()
    assert len(requests) == 2
    assert "RetryPromptPart" in requests[1]


def test_a_reply_still_pointing_at_a_missing_card_gets_a_plain_note():
    reply = "I've prepared the workflow — review the card and use **Create workflow** if it looks right:"
    assert unprepared_card_note(reply, _deps()) == UNPREPARED_CARD_NOTE
    assert "nothing has been created" in UNPREPARED_CARD_NOTE


def test_no_note_when_the_card_exists_or_nothing_was_promised():
    reply = "Review the card and use **Create workflow** if it looks right."
    assert unprepared_card_note(reply, _deps(10)) is None
    assert unprepared_card_note("Want me to build that workflow?", _deps()) is None
    assert unprepared_card_note(reply, None) is None


def _save_context(message="Save a private text document in Files and wait for approval."):
    return SimpleNamespace(
        partial_output=False,
        messages=[],
        deps=SimpleNamespace(user_message=message, requested_save_retry_used=False),
    )


def test_explicit_save_with_only_handwritten_preview_is_sent_back_once():
    ctx = _save_context()
    reply = "I will prepare a save preview. Shall I proceed with saving it?"
    with pytest.raises(ModelRetry, match="Call save_to_folder now"):
        require_requested_save(ctx, reply)
    assert ctx.deps.requested_save_retry_used is True
    assert require_requested_save(ctx, reply) == reply


def test_save_guard_ignores_other_requests_and_honest_errors():
    other = _save_context("What does the notice say?")
    assert require_requested_save(other, "The save deadline is November 19.") == "The save deadline is November 19."
    error = _save_context()
    reply = "I couldn't save the document because permission was denied."
    assert require_requested_save(error, reply) == reply


def test_save_guard_ignores_a_turn_that_already_called_the_tool(monkeypatch):
    ctx = _save_context()
    monkeypatch.setattr(
        "app.services.approval_claims._tools_called_this_turn",
        lambda messages: {"save_to_folder"},
    )
    reply = "I have prepared the save preview."
    assert require_requested_save(ctx, reply) == reply


def _extraction_context(message="Use the project's pinned NIHAwardExtract on the proposal draft only."):
    return SimpleNamespace(
        partial_output=False,
        messages=[],
        deps=SimpleNamespace(user_message=message, requested_extraction_retry_used=False),
    )


def test_pinned_extraction_with_only_prose_is_sent_back_once():
    ctx = _extraction_context()
    reply = "I will run the pinned NIHAwardExtract. Shall I proceed?"
    with pytest.raises(ModelRetry, match="run_pin_on_project"):
        require_requested_extraction(ctx, reply)
    assert ctx.deps.requested_extraction_retry_used is True
    assert require_requested_extraction(ctx, reply) == reply


def test_guessed_project_subset_before_listing_is_sent_back():
    ctx = _extraction_context()
    ctx.messages = [ModelResponse(parts=[
        ToolCallPart(tool_name="run_pin_on_project", tool_call_id="guessed", args={
            "pin_type": "extraction", "target_id": "ss-1", "document_uuids": ["guessed"],
        }),
        ToolCallPart(tool_name="list_project_documents", tool_call_id="listed", args={}),
        ToolCallPart(tool_name="run_pin_on_project", tool_call_id="valid", args={
            "pin_type": "extraction", "target_id": "ss-1", "document_uuids": ["actual"],
        }),
    ])]
    with pytest.raises(ModelRetry, match="list_project_documents first"):
        require_requested_extraction(ctx, "The one-file extraction preview is ready.")


def test_project_viewer_denial_sends_back_a_false_missing_document_recovery():
    ctx = _extraction_context()
    ctx.deps.requested_extraction_retry_used = True
    ctx.messages = [ModelResponse(parts=[
        ToolReturnPart(
            tool_name="run_pin_on_project", tool_call_id="denied",
            content={"error": "You need edit access to this project to run its tools."},
        ),
    ])]
    reply = "The proposal is not found. Re-upload it."
    with pytest.raises(ModelRetry) as raised:
        require_requested_extraction(ctx, reply)
    retry = str(raised.value)
    assert "edit access" in retry and "project owner or editor" in retry
    assert "Do not say a document is missing" in retry
    # The call's pin type is unknown here; the instruction names no document.
    assert "pinned item" in retry and "proposal" not in retry
    # Never replaced: the next pass keeps the model's reply as written.
    assert require_requested_extraction(ctx, reply) == reply


def test_a_reply_that_already_names_edit_access_is_kept():
    ctx = _extraction_context()
    ctx.messages = [ModelResponse(parts=[ToolReturnPart(
        tool_name="run_pin_on_project", tool_call_id="denied",
        content={"error": "You need edit access to this project to run its tools."},
    )])]
    reply = "You need edit access to run this project's extraction; ask an owner."
    assert require_requested_extraction(ctx, reply) == reply


def test_project_denial_names_the_refused_pin_type_for_a_workflow():
    ctx = _extraction_context("Run the pinned budget workflow on this project.")
    ctx.messages = [
        ModelResponse(parts=[ToolCallPart(
            tool_name="run_pin_on_project", tool_call_id="denied",
            args={"pin_type": "workflow", "target_id": "wf-1"},
        )]),
        ModelResponse(parts=[ToolReturnPart(
            tool_name="run_pin_on_project", tool_call_id="denied",
            content={"error": "You need edit access to this project to run its tools."},
        )]),
    ]
    with pytest.raises(ModelRetry) as raised:
        require_requested_extraction(ctx, "The workflow could not run.")
    retry = str(raised.value)
    assert "pinned workflow" in retry
    assert "extraction" not in retry and "proposal" not in retry


def test_extraction_guard_ignores_completed_tool_and_honest_error(monkeypatch):
    ctx = _extraction_context()
    monkeypatch.setattr(
        "app.services.approval_claims._tools_called_this_turn",
        lambda messages: {"run_pin_on_project"},
    )
    assert require_requested_extraction(ctx, "The extraction preview is ready.") == "The extraction preview is ready."
    error = _extraction_context()
    reply = "I couldn't find the pinned extraction on this project."
    assert require_requested_extraction(error, reply) == reply


def test_requested_workflow_with_only_prose_is_sent_back_once():
    ctx = SimpleNamespace(
        partial_output=False,
        messages=[],
        deps=SimpleNamespace(
            user_message="Run the 'Proposal Readiness Review' workflow on all three attached documents. Show the run preview and wait for my approval.",
            requested_workflow_retry_used=False,
        ),
    )
    reply = "I will prepare the workflow. Would you like me to proceed?"
    with pytest.raises(ModelRetry, match="run_workflow with confirmed=false"):
        require_requested_workflow(ctx, reply)
    assert ctx.deps.requested_workflow_retry_used is True
    assert require_requested_workflow(ctx, reply) == reply


def test_do_not_run_workflow_is_not_an_affirmative_workflow_request():
    ctx = SimpleNamespace(
        partial_output=False,
        messages=[],
        deps=SimpleNamespace(
            user_message="Use NIHAwardExtract only. Do not run a workflow. Show every field.",
            requested_workflow_retry_used=False,
        ),
    )
    reply = "All 58 extraction fields are shown."
    assert require_requested_workflow(ctx, reply) == reply
    assert ctx.deps.requested_workflow_retry_used is False


def _workflow_context():
    return SimpleNamespace(
        partial_output=False,
        messages=[],
        deps=SimpleNamespace(workflow_status_retry_used=False),
    )


def test_workflow_status_promise_requires_actual_followthrough(monkeypatch):
    ctx = _workflow_context()
    monkeypatch.setattr(
        "app.services.approval_claims._tools_called_this_turn",
        lambda messages: {"run_workflow"},
    )
    with pytest.raises(ModelRetry, match="get_workflow_status"):
        require_workflow_status(ctx, "I'll check the status and report the results once it finishes.")


def test_let_me_check_and_wait_promises_require_actual_followthrough(monkeypatch):
    ctx = _workflow_context()
    monkeypatch.setattr(
        "app.services.approval_claims._tools_called_this_turn",
        lambda messages: {"run_workflow"},
    )
    with pytest.raises(ModelRetry, match="get_workflow_status"):
        require_workflow_status(ctx, "Let me check its status. I'll wait for the run to complete.")


def test_workflow_status_promise_is_not_required_when_status_was_checked(monkeypatch):
    ctx = _workflow_context()
    monkeypatch.setattr(
        "app.services.approval_claims._tools_called_this_turn",
        lambda messages: {"run_workflow", "get_workflow_status"},
    )
    reply = "The workflow completed successfully."
    assert require_workflow_status(ctx, reply) == reply


def _status_messages(text):
    return [ModelResponse(parts=[ToolReturnPart(
        tool_name="get_workflow_status", tool_call_id="status", content={"status": "completed", "output": text},
    )])]


def test_terminal_workflow_summary_must_include_reported_categories(monkeypatch):
    ctx = _workflow_context()
    ctx.messages = _status_messages("Cost Categories:\nPersonnel: $120,000\nTravel: $9,000\nEquipment: $45,000")
    monkeypatch.setattr(
        "app.services.approval_claims._tools_called_this_turn",
        lambda messages: {"run_workflow", "get_workflow_status"},
    )
    with pytest.raises(ModelRetry, match="omits cost categories the workflow result reports: Equipment"):
        require_workflow_status(ctx, "Budget: Personnel $120,000 and Travel $9,000.")
    # Sent back once, never edited: no figure or note is added.
    reply = "Budget: Personnel $120,000 and Travel $9,000."
    assert require_workflow_status(ctx, reply) == reply


@pytest.mark.parametrize("result", [
    "| Category | Amount |\n|---|---|\n| Personnel | $120,000 |\n| Equipment | $0 |",
    '{"Personnel": 120000, "Equipment": 0}',
    "Personnel - $120,000\nEquipment - $0",
])
def test_a_category_in_a_table_a_json_zero_or_a_dash_line_is_found(monkeypatch, result):
    ctx = _workflow_context()
    ctx.messages = _status_messages(result)
    monkeypatch.setattr(
        "app.services.approval_claims._tools_called_this_turn",
        lambda messages: {"run_workflow", "get_workflow_status"},
    )
    with pytest.raises(ModelRetry, match="reports: Equipment"):
        require_workflow_status(ctx, "Budget: Personnel $120,000.")


def test_an_earlier_turns_workflow_result_is_not_this_summarys_source(monkeypatch):
    from pydantic_ai.messages import ModelRequest, UserPromptPart

    ctx = _workflow_context()
    ctx.messages = [
        ModelRequest(parts=[UserPromptPart(content="Run the subaward budget workflow.")]),
        *_status_messages("Personnel: $50,000\nSubawards: $50,000"),
        ModelRequest(parts=[UserPromptPart(content="Now run the travel budget workflow.")]),
        *_status_messages("Personnel: $10,000\nTravel: $4,000"),
    ]
    monkeypatch.setattr(
        "app.services.approval_claims._tools_called_this_turn",
        lambda messages: {"run_workflow", "get_workflow_status"},
    )
    reply = "Budget: Personnel $10,000 and Travel $4,000."
    assert require_workflow_status(ctx, reply) == reply


def test_summary_without_budget_discussion_or_categories_is_unchanged(monkeypatch):
    ctx = _workflow_context()
    ctx.messages = _status_messages("Readiness: Needs Work")
    monkeypatch.setattr(
        "app.services.approval_claims._tools_called_this_turn",
        lambda messages: {"run_workflow", "get_workflow_status"},
    )
    assert require_workflow_status(ctx, "The budget section is incomplete.") == "The budget section is incomplete."
    ctx.messages = _status_messages("Equipment: $45,000")
    assert require_workflow_status(ctx, "The readiness review is done.") == "The readiness review is done."


def test_model_names_survive_outside_a_workflow_run(monkeypatch):
    ctx = _workflow_context()
    monkeypatch.setattr("app.services.approval_claims._tools_called_this_turn", lambda messages: set())
    reply = "- **Model**: gpt-4o\nThe extraction scored 0.91 using the gpt-4o model versus 0.84 on the claude model."
    assert require_workflow_status(ctx, reply) == reply


def test_model_comparison_survives_in_a_run_summary(monkeypatch):
    ctx = _workflow_context()
    monkeypatch.setattr("app.services.approval_claims._tools_called_this_turn", lambda messages: {"run_workflow"})
    reply = "The workflow has started.\n\nEarlier, accuracy was 0.91 using the gpt-4o model.\n"
    cleaned = require_workflow_status(ctx, reply)
    assert "0.91 using the gpt-4o model" in cleaned


def test_workflow_technical_ids_and_model_alias_are_sent_back_not_removed(monkeypatch):
    ctx = _workflow_context()
    monkeypatch.setattr(
        "app.services.approval_claims._tools_called_this_turn",
        lambda messages: {"run_workflow", "get_workflow_status"},
    )
    output = (
        "It will run on the default-llm-large model.\n"
        "The workflow completed using the default-llm-large model.\n\n"
        "- **Session ID**: abc123\n"
        "- **Model**: default-llm-large\n"
        "- **Status**: Completed\n"
    )
    with pytest.raises(ModelRetry, match="internal details"):
        require_workflow_status(ctx, output)
    # Sent back once; the reply is the model's to fix and is never edited.
    assert require_workflow_status(ctx, output) == output


def test_run_details_the_user_asked_about_are_not_sent_back(monkeypatch):
    ctx = _workflow_context()
    ctx.deps.user_message = "Run the budget workflow and tell me which model it used."
    monkeypatch.setattr("app.services.approval_claims._tools_called_this_turn", lambda messages: {"get_workflow_status"})
    output = "The workflow completed.\n- **Model**: default-llm-large\n"
    assert require_workflow_status(ctx, output) == output


def test_workflow_started_without_a_future_promise_is_allowed(monkeypatch):
    ctx = _workflow_context()
    monkeypatch.setattr(
        "app.services.approval_claims._tools_called_this_turn",
        lambda messages: {"run_workflow"},
    )
    reply = "The workflow has started. Watch the live run card for progress."
    assert require_workflow_status(ctx, reply) == reply


@pytest.mark.parametrize("message", [
    "How do I save a workflow?",
    "Where are saved documents stored?",
    "Can I store PDFs in a project?",
    "What does the notice say about the save deadline?",
])
def test_questions_about_saving_stage_nothing(message):
    ctx = _save_context(message)
    reply = "Open the workflow and choose Save. A preview appears first."
    assert require_requested_save(ctx, reply) == reply
    assert ctx.deps.requested_save_retry_used is False


@pytest.mark.parametrize("message", [
    "Can you save this summary to my Files?",
    "Please save the review as a document.",
    "Looks good, now save it to my folder.",
])
def test_imperative_save_requests_still_stage_the_card(message):
    ctx = _save_context(message)
    with pytest.raises(ModelRetry, match="Call save_to_folder now"):
        require_requested_save(ctx, "Here is a preview of what I would save.")


@pytest.mark.parametrize("message", [
    "Can I use the extraction results in my report?",
    "What fields does the NIHAwardExtract template use?",
    "Why did the extraction run take so long?",
])
def test_questions_about_extractions_stage_nothing(message):
    ctx = _extraction_context(message)
    reply = "The extraction results can be exported."
    assert require_requested_extraction(ctx, reply) == reply
    assert ctx.deps.requested_extraction_retry_used is False


@pytest.mark.parametrize("message", [
    "Why did the workflow run fail?",
    "How do I use a workflow on several documents?",
    "Which workflow should I use for budgets?",
])
def test_questions_about_workflows_stage_nothing(message):
    ctx = SimpleNamespace(
        partial_output=False, messages=[],
        deps=SimpleNamespace(user_message=message, requested_workflow_retry_used=False),
    )
    reply = "Open the workflow to see each step."
    assert require_requested_workflow(ctx, reply) == reply


def test_a_negated_other_clause_does_not_forbid_the_requested_run():
    message = "Don't use the project brief, just run the budget workflow."
    ctx = SimpleNamespace(
        partial_output=False, messages=[],
        deps=SimpleNamespace(user_message=message, requested_workflow_retry_used=False),
    )
    with pytest.raises(ModelRetry, match="run_workflow with confirmed=false"):
        require_requested_workflow(ctx, "I will run the budget workflow. Shall I proceed?")


@pytest.mark.parametrize("message,forbidden", [
    ("Do not run a workflow.", True),
    ("Use NIHAwardExtract only. Don't run any workflow.", True),
    ("Answer without running the budget workflow.", True),
    ("Skip the workflow this time.", True),
    ("Never start a workflow from this chat.", True),
    ("The workflow must not be run yet.", True),
    ("Don't preview or run any workflow.", True),
    ("Do not run, preview, or start any workflow.", True),
    ("Please don't go ahead and run the workflow.", True),
    ("I don't want you to run the workflow.", True),
    ("Skip to the budget workflow.", False),
    ("Skip ahead and run workflow 2", False),
    ("Skip the brief and run the budget workflow.", False),
    ("Don't use the project brief, just run the budget workflow.", False),
    ("Run the budget workflow on all three documents.", False),
    # The negation scopes to the workflow it names (review finding 12).
    ("Don't use the old budget workflow, run the NSF budget workflow.", False),
    ("Skip the intro workflow and run the budget workflow.", False),
    ("Don't run the budget workflow, just tell me what it checks.", True),
    ("Skip the workflow. I only want a summary.", True),
])
def test_workflow_refusal_needs_the_negation_to_govern_the_run(message, forbidden):
    from app.services.approval_claims import workflow_run_forbidden

    assert workflow_run_forbidden(message) is forbidden


@pytest.mark.parametrize("message,requested", [
    ("Could we run the budget workflow on these files?", True),
    ("Can we run the budget workflow?", True),
    ("Let's run the budget workflow.", True),
    ("I need the budget workflow run on proposal.pdf.", True),
    ("We want the readiness workflow run on the draft.", True),
    ("How do I run the budget workflow?", False),
    ("Can I run the workflow myself later?", False),
    ("I need the workflow run history for last week.", False),
    ("I need to know why the workflow run failed.", False),
    ("What does the budget workflow check?", False),
])
def test_workflow_requests_in_both_directions(message, requested):
    ctx = SimpleNamespace(
        partial_output=False, messages=[],
        deps=SimpleNamespace(user_message=message, requested_workflow_retry_used=False),
    )
    reply = "The budget workflow checks direct costs against the cap."
    if requested:
        with pytest.raises(ModelRetry, match="run_workflow with confirmed=false"):
            require_requested_workflow(ctx, reply)
    else:
        assert require_requested_workflow(ctx, reply) == reply


def test_preview_then_confirmed_subset_run_on_the_next_turn_is_accepted():
    from pydantic_ai.messages import ModelRequest, UserPromptPart

    args = {"pin_type": "extraction", "target_id": "ss-1", "document_uuids": ["actual"]}
    # Turn 1: list, then preview the subset.
    turn1 = [
        ModelRequest(parts=[UserPromptPart(content="Use the pinned extraction on the proposal draft only.")]),
        ModelResponse(parts=[ToolCallPart(tool_name="list_project_documents", tool_call_id="l1", args={})]),
        ModelResponse(parts=[ToolCallPart(tool_name="run_pin_on_project", tool_call_id="p1", args={**args, "confirmed": False})]),
    ]
    ctx = _extraction_context()
    ctx.messages = turn1
    assert require_requested_extraction(ctx, "The one-file extraction preview is ready.") == "The one-file extraction preview is ready."
    # Turn 2: the approval runs the armed subset without listing again.
    ctx = _extraction_context("Approved, run the extraction on that file.")
    ctx.messages = [
        *turn1,
        ModelRequest(parts=[UserPromptPart(content="Approved, run the extraction on that file.")]),
        ModelResponse(parts=[ToolCallPart(tool_name="run_pin_on_project", tool_call_id="p2", args={**args, "confirmed": True})]),
    ]
    assert require_requested_extraction(ctx, "The extraction ran on proposal-draft.pdf.") == "The extraction ran on proposal-draft.pdf."
    assert ctx.deps.requested_extraction_retry_used is False


def test_confirmed_subset_run_that_nothing_armed_is_still_sent_back():
    from pydantic_ai.messages import ModelRequest, UserPromptPart

    ctx = _extraction_context("Approved, run the extraction on that file.")
    ctx.messages = [
        ModelRequest(parts=[UserPromptPart(content="Use the pinned extraction on the proposal draft only.")]),
        ModelResponse(parts=[ToolCallPart(tool_name="run_pin_on_project", tool_call_id="p1", args={
            "pin_type": "extraction", "target_id": "ss-1", "document_uuids": ["other"], "confirmed": False,
        })]),
        ModelRequest(parts=[UserPromptPart(content="Approved, run the extraction on that file.")]),
        ModelResponse(parts=[ToolCallPart(tool_name="run_pin_on_project", tool_call_id="p2", args={
            "pin_type": "extraction", "target_id": "ss-1", "document_uuids": ["guessed"], "confirmed": True,
        })]),
    ]
    with pytest.raises(ModelRetry, match="list_project_documents first"):
        require_requested_extraction(ctx, "The extraction ran.")


@pytest.mark.parametrize("tool", ["run_pin_on_project", "get_workflow_status"])
def test_session_ids_are_sent_back_on_pin_runs_and_status_checks(monkeypatch, tool):
    ctx = _workflow_context()
    monkeypatch.setattr("app.services.approval_claims._tools_called_this_turn", lambda messages: {tool})
    output = (
        "The workflow completed using the default-llm-large model.\n"
        "- **Session ID**: abc123\n"
        "- **Model**: default-llm-large\n"
        "Earlier comparison: 0.91 accuracy on the gpt-4o model versus 0.84.\n"
    )
    with pytest.raises(ModelRetry, match="internal details"):
        require_workflow_status(ctx, output)
    assert require_workflow_status(ctx, output) == output


def test_category_aliases_count_as_mentioned(monkeypatch):
    ctx = _workflow_context()
    ctx.messages = _status_messages(
        "Fringe Benefits: $30,000\nParticipant Support Costs: $0\nMaterials and Supplies: $4,000\n"
        "Other Direct Costs: $1,000\nF&A: $50,000"
    )
    monkeypatch.setattr(
        "app.services.approval_claims._tools_called_this_turn",
        lambda messages: {"run_workflow", "get_workflow_status"},
    )
    reply = "Budget: Fringe: $30,000; Participant support: $0; Supplies: $4,000; Other direct: $1,000; Indirect: $50,000."
    assert require_workflow_status(ctx, reply) == reply
    assert ctx.deps.workflow_status_retry_used is False


def test_budget_category_check_reads_labels_from_a_dict_result(monkeypatch):
    ctx = _workflow_context()
    ctx.messages = [ModelResponse(parts=[ToolReturnPart(
        tool_name="get_workflow_status", tool_call_id="status",
        content={"status": "completed", "budget": {"Personnel": "$120,000", "Equipment": "$45,000"}},
    )])]
    monkeypatch.setattr(
        "app.services.approval_claims._tools_called_this_turn",
        lambda messages: {"run_workflow", "get_workflow_status"},
    )
    with pytest.raises(ModelRetry, match="Equipment"):
        require_workflow_status(ctx, "Budget: Personnel $120,000.")


@pytest.mark.parametrize("message", ["Please save.", "Yes, go ahead and save.", "Save it.", "ok, save it now"])
def test_a_bare_approval_of_an_offered_save_is_a_save_request(message):
    from app.services.approval_claims import _save_requested

    assert _save_requested(message)


@pytest.mark.parametrize("message", ["Save time by skipping the appendix?", "How do I save?", "Saved searches are listed where?"])
def test_save_wording_that_asks_for_no_save_is_not_one(message):
    from app.services.approval_claims import _save_requested

    assert not _save_requested(message)


@pytest.mark.parametrize("message", [
    "When the upload finishes, run the budget workflow on proposal.pdf.",
    "Take the budget workflow and run it on proposal.pdf.",
    "The budget workflow: please run it.",
])
def test_a_run_request_that_opens_with_when_or_names_the_workflow_first(message):
    from app.services.approval_claims import _RUN_PARTICIPLES, _RUN_VERBS, _WORKFLOW_TARGET, _imperative_request

    assert _imperative_request(message, _RUN_VERBS, _WORKFLOW_TARGET, _RUN_PARTICIPLES)


@pytest.mark.parametrize("message", [
    "When do workflows run?", "Should I run the workflow", "Did the workflow run?", "How do I run a workflow",
])
def test_a_question_about_running_a_workflow_is_not_a_request(message):
    from app.services.approval_claims import _RUN_PARTICIPLES, _RUN_VERBS, _WORKFLOW_TARGET, _imperative_request

    assert not _imperative_request(message, _RUN_VERBS, _WORKFLOW_TARGET, _RUN_PARTICIPLES)


def test_a_save_request_after_a_do_clause_counts():
    from app.services.approval_claims import _save_requested

    assert _save_requested("Do a quick check, then save the summary to my folder.")


@pytest.mark.parametrize("message,target", [
    ("Use the extraction results above to draft a memo.", "extraction"),
    ("Use the extraction values to fill the table.", "extraction"),
    ("Use the workflow output to summarize the risks.", "workflow"),
    ("Please use the workflow results in the email.", "workflow"),
])
def test_using_what_a_run_produced_is_not_a_run_request(message, target):
    from app.services.approval_claims import (
        _EXTRACTION_TARGET, _RUN_PARTICIPLES, _RUN_VERBS, _WORKFLOW_TARGET, _imperative_request,
    )

    pattern = _EXTRACTION_TARGET if target == "extraction" else _WORKFLOW_TARGET
    assert not _imperative_request(message, _RUN_VERBS, pattern, _RUN_PARTICIPLES)


@pytest.mark.parametrize("message,target", [
    ("Use the budget extraction on proposal.pdf.", "extraction"),
    ("Use the extraction results above, then run the budget extraction on the new file.", "extraction"),
    ("Run the budget workflow.", "workflow"),
])
def test_a_run_request_beside_produced_results_still_counts(message, target):
    from app.services.approval_claims import (
        _EXTRACTION_TARGET, _RUN_PARTICIPLES, _RUN_VERBS, _WORKFLOW_TARGET, _imperative_request,
    )

    pattern = _EXTRACTION_TARGET if target == "extraction" else _WORKFLOW_TARGET
    assert _imperative_request(message, _RUN_VERBS, pattern, _RUN_PARTICIPLES)
