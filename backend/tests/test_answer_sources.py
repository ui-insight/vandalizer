"""Tool results read as labelled text for the answer checks."""
from types import SimpleNamespace

from pydantic_ai.messages import ModelResponse, ToolReturnPart

from app.services.answer_sources import tool_text_leaves


def _ctx(content, name="get_workflow_status"):
    return SimpleNamespace(messages=[ModelResponse(parts=[ToolReturnPart(
        tool_name=name, tool_call_id="t1", content=content,
    )])])


def test_dict_items_keep_their_labels():
    leaves = tool_text_leaves(_ctx({"budget": {"Personnel": "$120,000", "Equipment": "$45,000", "Years": 2}}))
    assert "Personnel: $120,000" in leaves
    assert "Equipment: $45,000" in leaves
    assert "Years: 2" in leaves


def test_json_string_results_are_flattened_the_same_way():
    leaves = tool_text_leaves(_ctx('{"output": {"Equipment": "$0"}, "note": "Done — see the result."}'))
    assert "Equipment: $0" in leaves
    assert "note: Done — see the result." in leaves


def test_only_the_named_tool_is_read():
    assert tool_text_leaves(_ctx({"a": "b"}, name="calculate"), "get_workflow_status") == []


# --- Wording checks send a reply back; they never edit it (#1275) ---------

import pytest as _pytest
from pydantic_ai import ModelRetry as _ModelRetry


def _wording_ctx(message, messages=()):
    from types import SimpleNamespace

    return SimpleNamespace(partial_output=False, retry=0, max_retries=3, messages=list(messages),
                           deps=SimpleNamespace(user_message=message))



def _denied_messages():
    from pydantic_ai.messages import ModelResponse, ToolReturnPart

    return [ModelResponse(parts=[ToolReturnPart(
        tool_name="run_pin_on_project", tool_call_id="d",
        content={"error": "You need edit access to this project to run its tools."},
    )])]


_REPLIES = [
    "The notice prohibits exceptions. **PI citizenship requirement:** Not required.",
    "The notice does not specify a waiver process or a page limit.",
    "U.S. citizenship is not required.",
    "The cap is $180,000.\n\nWant me to create a workflow for this?\n",
    "You have viewer access.\n\n**To proceed, you have two options:**\n\nWhich would you prefer?",
    "The proposal is not found. Re-upload it.",
    "The direct-cost cap is $180,000.",
]


@_pytest.mark.parametrize("reply", _REPLIES)
@_pytest.mark.parametrize("validator", ["sponsor_guidance", "write_offers", "requested_extraction"])
def test_a_wording_check_returns_the_reply_unchanged_or_sends_it_back(validator, reply):
    from app.services.approval_claims import require_requested_extraction
    from app.services.evidence_next_steps import require_sponsor_guidance
    from app.services.read_only_next_steps import suppress_unsolicited_write_offers

    check = {"sponsor_guidance": require_sponsor_guidance, "write_offers": suppress_unsolicited_write_offers,
             "requested_extraction": require_requested_extraction}[validator]
    ctx = _wording_ctx("Answer only from the attached sources.", _denied_messages())
    ctx.deps.requested_extraction_retry_used = True
    for _ in range(2):
        try:
            assert check(ctx, reply) == reply
        except _ModelRetry:
            continue


def test_retry_once_asks_once_and_never_with_the_last_retry():
    from app.services.answer_sources import retry_once

    ctx = _wording_ctx("")
    with _pytest.raises(_ModelRetry, match="fix it"):
        retry_once(ctx, "x_retry_used", "fix it")
    assert retry_once(ctx, "x_retry_used", "fix it") is None
    last = _wording_ctx("")
    last.retry = 3
    assert retry_once(last, "x_retry_used", "fix it") is None
    assert not getattr(last.deps, "x_retry_used", False)


def test_this_turns_tool_results_leave_out_an_earlier_turns():
    from pydantic_ai.messages import ModelRequest, ModelResponse, ToolReturnPart, UserPromptPart

    from app.services.answer_sources import tool_text_leaves

    def status(text):
        return ModelResponse(parts=[ToolReturnPart(tool_name="get_workflow_status", tool_call_id=text, content=text)])

    ctx = _wording_ctx("", [
        ModelRequest(parts=[UserPromptPart(content="first")]), status("Subawards: $50,000"),
        ModelRequest(parts=[UserPromptPart(content="second")]), status("Travel: $4,000"),
    ])
    assert tool_text_leaves(ctx, "get_workflow_status", this_turn=True) == ["Travel: $4,000"]
    assert len(tool_text_leaves(ctx, "get_workflow_status")) == 2
