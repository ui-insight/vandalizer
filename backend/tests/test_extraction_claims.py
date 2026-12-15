"""Extraction summaries must use the tool's field totals, not invented counts."""
from types import SimpleNamespace

import pytest
from pydantic_ai import ModelRetry
from pydantic_ai.messages import ModelRequest, ModelResponse, ToolReturnPart, UserPromptPart

from app.services.extraction_claims import require_reconciled_extraction_counts


def _result():
    fields = [f"Field {index}" for index in range(58)]
    entity = {field: None for field in fields}
    for index in range(9):
        entity[f"Field {index}"] = f"Value {index}"
    return {"fields": fields, "entities": [entity]}


def _ctx():
    return SimpleNamespace(
        partial_output=False,
        messages=[
            ModelRequest(parts=[UserPromptPart(content="Run the extraction")]),
            ModelResponse(parts=[ToolReturnPart(tool_name="run_extraction", tool_call_id="extract-1", content=_result())]),
        ],
        deps=SimpleNamespace(extraction_count_retry_used=False),
    )


def test_wrong_counts_retry_once_then_sanitize_without_changing_values():
    ctx = _ctx()
    output = "Summary: 9 of 47 fields were populated; 40 fields are not stated."
    with pytest.raises(ModelRetry, match="58 fields: 9 populated and 49 not stated"):
        require_reconciled_extraction_counts(ctx, output)
    corrected = require_reconciled_extraction_counts(ctx, output)
    assert corrected == "Summary: 9 of 58 fields were populated; 49 fields are not stated."


def test_populated_and_empty_counts_are_checked_independently():
    ctx = _ctx()
    ctx.deps.extraction_count_retry_used = True
    output = "10 fields were extracted with verified sources; 40 fields are not stated."
    corrected = require_reconciled_extraction_counts(ctx, output)
    assert corrected == "9 fields were extracted with verified sources; 49 fields are not stated."


def test_correct_counts_are_unchanged():
    ctx = _ctx()
    output = "Summary: 9 of 58 fields were populated; 49 fields are not stated."
    assert require_reconciled_extraction_counts(ctx, output) == output


def test_returned_not_stated_counts_are_reconciled():
    ctx = _ctx()
    ctx.deps.extraction_count_retry_used = True
    output = "9 fields were populated; 46 fields returned as “Not stated” (empty in the draft)."
    cleaned = require_reconciled_extraction_counts(ctx, output)
    assert cleaned == "9 fields were populated; 49 fields are not stated (empty in the draft)."


def test_came_back_empty_counts_are_reconciled():
    ctx = _ctx()
    ctx.deps.extraction_count_retry_used = True
    output = "9 fields were populated; 45 fields came back empty."
    assert require_reconciled_extraction_counts(ctx, output) == "9 fields were populated; 49 fields are not stated."


def test_catalog_verification_is_not_described_as_previous_measured_validation():
    ctx = _ctx()
    output = "9 of 58 fields were populated. The template is verified (previously validated)."
    cleaned = require_reconciled_extraction_counts(ctx, output)
    assert "previously validated" not in cleaned
    assert "The template is marked verified in the catalog" in cleaned


@pytest.mark.parametrize("output,expected", [
    ("Extracted Fields (all 49 fields)", "Extracted Fields (all 58 fields)"),
    ("The extraction found 10 fields with verified sources out of 55 total fields.", "The extraction found 9 fields with verified sources out of 58 total fields."),
    ("9 fields were populated; 45 fields were not stated.", "9 fields were populated; 49 fields are not stated."),
    ("8 fields were successfully extracted; 47 fields are empty.", "9 fields were extracted; 49 fields are not stated."),
])
def test_heading_and_out_of_total_variants_are_reconciled(output, expected):
    ctx = _ctx()
    ctx.deps.extraction_count_retry_used = True
    assert require_reconciled_extraction_counts(ctx, output) == expected


def test_show_every_field_rebuilds_an_incomplete_table_from_tool_results():
    ctx = _ctx()
    ctx.deps.user_message = "Show every field, including empty fields, with sources."
    output = "9 fields were populated; 49 fields are not stated."
    with pytest.raises(ModelRetry, match="all 58 fields by name"):
        require_reconciled_extraction_counts(ctx, output)
    completed = require_reconciled_extraction_counts(ctx, output)
    for index in range(58):
        assert f"Field {index}" in completed
    assert "**Summary:** 9 fields were populated; 49 fields are not stated" in completed
    assert "Value 8" in completed


def _two_entity_ctx():
    fields = [f"Field {index}" for index in range(10)]
    entities = []
    for _ in range(2):
        entity = {field: None for field in fields}
        for index in range(8):
            entity[f"Field {index}"] = f"Value {index}"
        entities.append(entity)
    ctx = _ctx()
    ctx.messages[1] = ModelResponse(parts=[ToolReturnPart(
        tool_name="run_extraction", tool_call_id="extract-1", content={"fields": fields, "entities": entities},
    )])
    return ctx


@pytest.mark.parametrize("output", [
    "Each document: 8 of 10 fields were populated; 2 fields are not stated.",
    "In total 16 of 20 fields were populated; 4 fields are not stated.",
    "Extracted Fields (all 10 fields)",
])
def test_per_entity_and_total_counts_are_both_correct(output):
    ctx = _two_entity_ctx()
    assert require_reconciled_extraction_counts(ctx, output) == output
    assert ctx.deps.extraction_count_retry_used is False


def test_wrong_multi_entity_count_is_retried_but_never_rewritten_into_an_impossible_one():
    ctx = _two_entity_ctx()
    output = "7 of 10 fields were populated."
    with pytest.raises(ModelRetry, match="10 fields for each of 2 entities"):
        require_reconciled_extraction_counts(ctx, output)
    assert require_reconciled_extraction_counts(ctx, output) == output


def _uneven_entity_ctx():
    fields = [f"Field {index}" for index in range(10)]
    entities = []
    for populated in (8, 3):
        entity = {field: None for field in fields}
        for index in range(populated):
            entity[f"Field {index}"] = f"Value {index}"
        entities.append(entity)
    ctx = _ctx()
    ctx.messages[1] = ModelResponse(parts=[ToolReturnPart(
        tool_name="run_extraction", tool_call_id="extract-1", content={"fields": fields, "entities": entities},
    )])
    return ctx


@pytest.mark.parametrize("output,ok", [
    ("8 fields were populated; 2 fields are not stated.", True),
    ("3 fields were populated; 7 fields are not stated.", True),
    ("11 of 20 fields were populated; 9 fields are not stated.", True),
    ("8 fields were populated; 7 fields are not stated.", False),
    ("Each document: 8 of 10 fields were populated.", False),
])
def test_one_statements_counts_must_fit_one_triple(output, ok):
    ctx = _uneven_entity_ctx()
    if ok:
        assert require_reconciled_extraction_counts(ctx, output) == output
    else:
        with pytest.raises(ModelRetry):
            require_reconciled_extraction_counts(ctx, output)


def test_a_full_count_for_each_document_in_one_sentence_is_not_a_mismatch():
    from app.services.extraction_claims import _mismatches

    fields = [f"F{i}" for i in range(10)]
    result = {"fields": fields, "entities": [
        {f: ("x" if i < 8 else None) for i, f in enumerate(fields)},
        {f: ("x" if i < 3 else None) for i, f in enumerate(fields)},
    ]}
    assert not _mismatches("Proposal A: 8 of 10 fields populated; Proposal B: 3 of 10 fields populated.", result)
    assert not _mismatches("Proposal A has 8 of 10 fields and Proposal B has 3 of 10 fields.", result)
    # A wrong per-document count is still one.
    assert _mismatches("Proposal A: 8 of 10 fields populated; Proposal B: 4 of 10 fields populated.", result)
    # Partial counts split across entities must still fit together.
    assert _mismatches("8 fields were populated; 7 fields are not stated.", result)
