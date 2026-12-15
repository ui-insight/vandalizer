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


def test_wrong_counts_are_sent_back_once_and_never_rewritten():
    ctx = _ctx()
    output = "Summary: 9 of 47 fields were populated; 40 fields are not stated."
    with pytest.raises(ModelRetry, match="58 fields: 9 populated and 49 not stated"):
        require_reconciled_extraction_counts(ctx, output)
    assert require_reconciled_extraction_counts(ctx, output) == output


def test_populated_and_empty_counts_are_checked_independently():
    ctx = _ctx()
    with pytest.raises(ModelRetry):
        require_reconciled_extraction_counts(ctx, "10 fields were extracted with verified sources; 49 fields are not stated.")
    ctx = _ctx()
    with pytest.raises(ModelRetry):
        require_reconciled_extraction_counts(ctx, "9 fields were extracted with verified sources; 40 fields are not stated.")


def test_correct_counts_are_unchanged():
    ctx = _ctx()
    output = "Summary: 9 of 58 fields were populated; 49 fields are not stated."
    assert require_reconciled_extraction_counts(ctx, output) == output


def test_returned_not_stated_counts_are_checked():
    ctx = _ctx()
    with pytest.raises(ModelRetry):
        require_reconciled_extraction_counts(ctx, "9 fields were populated; 46 fields returned as “Not stated” (empty in the draft).")


def test_came_back_empty_counts_are_checked():
    ctx = _ctx()
    with pytest.raises(ModelRetry):
        require_reconciled_extraction_counts(ctx, "9 fields were populated; 45 fields came back empty.")


def test_catalog_verification_called_a_validation_is_sent_back_not_rewritten():
    ctx = _ctx()
    output = "9 of 58 fields were populated. The template is verified (previously validated)."
    with pytest.raises(ModelRetry, match="marked verified in the catalog"):
        require_reconciled_extraction_counts(ctx, output)
    assert require_reconciled_extraction_counts(ctx, output) == output


@pytest.mark.parametrize("output", [
    "Extracted Fields (all 49 fields)",
    "The extraction found 10 fields with verified sources out of 55 total fields.",
    "9 fields were populated; 45 fields were not stated.",
    "8 fields were successfully extracted; 47 fields are empty.",
])
def test_heading_and_out_of_total_variants_are_checked(output):
    ctx = _ctx()
    with pytest.raises(ModelRetry, match="58 fields: 9 populated and 49 not stated"):
        require_reconciled_extraction_counts(ctx, output)
    assert require_reconciled_extraction_counts(ctx, output) == output


def test_show_every_field_sends_an_incomplete_table_back_and_never_builds_one():
    ctx = _ctx()
    ctx.deps.user_message = "Show every field, including empty fields, with sources."
    output = "9 fields were populated; 49 fields are not stated."
    with pytest.raises(ModelRetry, match="all 58 fields by name"):
        require_reconciled_extraction_counts(ctx, output)
    assert require_reconciled_extraction_counts(ctx, output) == output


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


def test_a_count_for_an_earlier_extraction_of_the_turn_is_not_judged_against_the_last():
    ctx = _ctx()
    other_fields = [f"Other {index}" for index in range(10)]
    other = {"fields": other_fields, "entities": [{field: "x" for field in other_fields}]}
    ctx.messages.append(ModelResponse(parts=[ToolReturnPart(
        tool_name="run_extraction", tool_call_id="extract-2", content=other,
    )]))
    output = "Proposal A: 9 of 58 fields were populated. Proposal B: 10 of 10 fields were populated."
    assert require_reconciled_extraction_counts(ctx, output) == output
    assert ctx.deps.extraction_count_retry_used is False
