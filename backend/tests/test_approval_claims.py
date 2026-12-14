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


def test_project_viewer_denial_replaces_false_missing_document_recovery():
    ctx = _extraction_context()
    ctx.deps.requested_extraction_retry_used = True
    ctx.messages = [ModelResponse(parts=[
        ToolReturnPart(
            tool_name="run_pin_on_project", tool_call_id="denied",
            content={"error": "You need edit access to this project to run its tools."},
        ),
    ])]
    cleaned = require_requested_extraction(ctx, "The proposal is not found. Re-upload it.")
    assert "viewer access" in cleaned
    assert "Ask a project owner or editor" in cleaned
    assert "not found" not in cleaned
    assert "Re-upload" not in cleaned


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


def test_terminal_workflow_summary_must_include_equipment(monkeypatch):
    ctx = _workflow_context()
    monkeypatch.setattr(
        "app.services.approval_claims._tools_called_this_turn",
        lambda messages: {"run_workflow", "get_workflow_status"},
    )
    monkeypatch.setattr(
        "app.services.calculation_claims._tool_outputs",
        lambda messages: [("get_workflow_status", "Cost Categories: Personnel; Travel; Equipment: $0")],
    )
    with pytest.raises(ModelRetry, match="including zero-value Equipment"):
        require_workflow_status(ctx, "Budget is incomplete.")
    completed = require_workflow_status(ctx, "Budget is incomplete.")
    assert "Equipment: $0" in completed


def test_workflow_technical_ids_and_model_alias_are_removed(monkeypatch):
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
    cleaned = require_workflow_status(ctx, output)
    assert "abc123" not in cleaned
    assert "default-llm-large" not in cleaned
    assert "**Status**: Completed" in cleaned


def test_workflow_started_without_a_future_promise_is_allowed(monkeypatch):
    ctx = _workflow_context()
    monkeypatch.setattr(
        "app.services.approval_claims._tools_called_this_turn",
        lambda messages: {"run_workflow"},
    )
    reply = "The workflow has started. Watch the live run card for progress."
    assert require_workflow_status(ctx, reply) == reply
