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
